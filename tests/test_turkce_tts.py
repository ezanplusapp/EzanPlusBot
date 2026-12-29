"""
tests/test_turkce_tts.py — Gemini 3.8 Flash TTS, ElevenLabs (Geri Dönülebilir) ve Fish Audio Testleri
"""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.uretim import ses as ses_getir


class TestTurkceTTS(unittest.TestCase):

    def test_elevenlabs_chars_to_words_donusumu(self):
        characters = list("İki nimet vardır.")
        starts = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6]
        ends = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7]

        words = ses_getir._elevenlabs_chars_to_words(characters, starts, ends)
        self.assertEqual(len(words), 3)
        self.assertEqual(words[0]["text"], "İki")
        self.assertEqual(words[0]["start"], 0.0)
        self.assertEqual(words[0]["end"], 0.3)
        self.assertEqual(words[1]["text"], "nimet")
        self.assertEqual(words[2]["text"], "vardır.")

    def test_gemini_ses_sec_kategori_haritasi(self):
        hadis_sec = ses_getir.gemini_ses_sec("hadis")
        self.assertEqual(hadis_sec["ses"], "Algenib")
        self.assertGreaterEqual(hadis_sec["hiz"], 1.05)

        dua_sec = ses_getir.gemini_ses_sec("dua")
        self.assertEqual(dua_sec["ses"], "tr-tr-storyteller-1")
        self.assertLessEqual(dua_sec["hiz"], 1.0)

        diger_sec = ses_getir.gemini_ses_sec("bilinmeyen")
        self.assertEqual(diger_sec["ses"], "tr-tr-storyteller-1")

    def test_gemini_metin_blokla_cok_turlu_ve_kesme_kaynastirma(self):
        bloklar = ses_getir._gemini_metin_blokla(
            "Allah'ım: Kalplerimizi sabit kıl. Bize Kur'an'ın nurunu ver.",
            acilis_stil="opening style",
            devam_stil="cont style",
        )
        self.assertEqual(len(bloklar), 2)
        self.assertIn("Allahım... <short pause>", bloklar[0]["text"])
        self.assertEqual(bloklar[0]["annotations"][0]["type"], "speech_metadata")
        self.assertEqual(bloklar[0]["annotations"][0]["style"], "opening style")
        self.assertTrue(bloklar[1]["text"].startswith("<short pause>"))
        self.assertIn("Kur'anın", bloklar[1]["text"])
        self.assertEqual(bloklar[1]["annotations"][0]["style"], "cont style")

    @patch("src.uretim.ses.subprocess.run")
    @patch("src.uretim.ses.get_env")
    @patch("requests.post")
    def test_gemini_varsayilan_yonlendirme_ve_kelime_zamanlari(self, mock_post, mock_get_env, mock_subproc):
        mock_get_env.side_effect = lambda k, v="": {
            "GEMINI_API_KEY": "fake_gemini_key",
            "ELEVENLABS_API_KEY": "fake_el_key",
            "FISH_AUDIO_API_KEY": "fake_fish_key",
        }.get(k, v)

        dummy_wav = b"RIFF" + b"\x00" * 2048
        tts_resp = MagicMock()
        tts_resp.status_code = 200
        tts_resp.json.return_value = {
            "steps": [{
                "type": "model_output",
                "content": [{"type": "audio", "data": base64.b64encode(dummy_wav).decode("ascii")}],
            }]
        }

        trans_resp = MagicMock()
        trans_resp.status_code = 200
        trans_resp.json.return_value = {
            "steps": [{
                "type": "model_output",
                "content": [{
                    "text": "Merhamet etmeyene merhamet olunmaz.",
                    "annotations": [
                        {"type": "word_info", "text": "Merhamet", "start_offset": "0.080s", "end_offset": "0.620s"},
                        {"type": "word_info", "text": "etmeyene", "start_offset": "0.620s", "end_offset": "1.200s"},
                    ],
                }],
            }]
        }
        mock_post.side_effect = [tts_resp, trans_resp]

        def fake_ffmpeg(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"FAKE_MP3_GEMINI" * 100)
            return MagicMock(returncode=0)

        mock_subproc.side_effect = fake_ffmpeg

        with tempfile.TemporaryDirectory() as tmp_dir:
            cikti = Path(tmp_dir) / "hadis_gemini.mp3"
            yol = ses_getir.turkce_tts_uret(
                metin="Merhamet etmeyene merhamet olunmaz.",
                cikti_yolu=cikti,
                kategori="hadis",
                zaman_damgasi_al=True,
                overwrite=True,
            )
            self.assertTrue(yol.exists())
            # İlk istek Gemini 3.8 Flash TTS ve Algenib olmalı (ElevenLabs hiç çağrılmamalı!)
            tts_call_payload = mock_post.call_args_list[0].kwargs["json"]
            self.assertEqual(tts_call_payload["model"], "gemini-3.8-flash-tts")
            self.assertEqual(tts_call_payload["generation_config"]["speech_config"][0]["voice"], "Algenib")
            # FFmpeg atempo >= 1.05 (Algenib hızlandırılmış)
            ff_cmd = mock_subproc.call_args[0][0]
            self.assertIn("atempo=1.08", ff_cmd)
            # Kelime zaman damgaları JSON olarak yazılmış olmalı
            zamanlar = ses_getir.turkce_kelime_zamanlari_getir(yol)
            self.assertEqual(len(zamanlar), 2)
            self.assertEqual(zamanlar[0]["text"], "Merhamet")
            self.assertEqual(zamanlar[0]["start"], 0.08)

    @patch("src.uretim.ses.subprocess.run")
    @patch("src.uretim.ses.get_env")
    @patch("requests.post")
    def test_gemini_429_hatasinda_lite_yedegine_duser(self, mock_post, mock_get_env, mock_subproc):
        mock_get_env.side_effect = lambda k, v="": {"GEMINI_API_KEY": "fake_gemini_key"}.get(k, v)

        resp_429 = MagicMock(status_code=429, text="Rate limit exceeded")
        dummy_wav = b"RIFF" + b"\x00" * 2048
        resp_lite = MagicMock(status_code=200)
        resp_lite.json.return_value = {
            "steps": [{
                "type": "model_output",
                "content": [{"type": "audio", "data": base64.b64encode(dummy_wav).decode("ascii")}],
            }]
        }
        mock_post.side_effect = [resp_429, resp_lite]
        mock_subproc.side_effect = lambda cmd, **kw: Path(cmd[-1]).write_bytes(b"LITE_MP3" * 200)

        with tempfile.TemporaryDirectory() as tmp_dir:
            cikti = Path(tmp_dir) / "dua_lite.mp3"
            yol = ses_getir.turkce_tts_uret(
                metin="Allah'ım bize huzur ver.",
                cikti_yolu=cikti,
                kategori="dua",
                zaman_damgasi_al=False,
                overwrite=True,
            )
            self.assertTrue(yol.exists())
            self.assertEqual(mock_post.call_count, 2)
            self.assertEqual(mock_post.call_args_list[0].kwargs["json"]["model"], "gemini-3.8-flash-tts")
            self.assertEqual(mock_post.call_args_list[1].kwargs["json"]["model"], "gemini-3.8-flash-lite-tts")
            self.assertEqual(
                mock_post.call_args_list[1].kwargs["json"]["generation_config"]["speech_config"][0]["voice"],
                "tr-tr-storyteller-1",
            )

    @patch("src.uretim.ses.get_env")
    @patch("requests.post")
    def test_gemini_401_yetki_hatasinda_hemen_durur(self, mock_post, mock_get_env):
        mock_get_env.side_effect = lambda k, v="": {"GEMINI_API_KEY": "bad_key"}.get(k, v)
        mock_post.return_value = MagicMock(status_code=401, text="Invalid API key")

        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(RuntimeError):
                ses_getir.turkce_tts_uret(
                    metin="Test",
                    cikti_yolu=Path(tmp_dir) / "fail.mp3",
                    zaman_damgasi_al=False,
                    overwrite=True,
                )
            # 401'de lite yedeğine düşmeden 1 çağrıda durmalı
            self.assertEqual(mock_post.call_count, 1)

    @patch("src.uretim.ses.get_env")
    @patch("requests.post")
    def test_elevenlabs_birincil_motor_basarili(self, mock_post, mock_get_env):
        mock_get_env.side_effect = lambda k, v="": {
            "ELEVENLABS_API_KEY": "fake_el_key",
            "ELEVENLABS_VOICE_ID": "J17lijyP1BHYcM7ld0Rg",
            "FISH_AUDIO_API_KEY": "fake_fish_key",
            "FISH_AUDIO_VOICE_ID": "a6d624c6b8de45d2b89eb0da9a691872",
        }.get(k, v)

        dummy_audio = b"FAKE_MP3_CONTENT" * 100
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "audio_base64": base64.b64encode(dummy_audio).decode("utf-8"),
            "alignment": {
                "characters": list("Selam"),
                "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4],
                "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5],
            },
        }
        mock_post.return_value = mock_resp

        with tempfile.TemporaryDirectory() as tmp_dir:
            cikti = Path(tmp_dir) / "test_ses.mp3"
            yol = ses_getir.turkce_tts_uret(
                metin="Selam",
                cikti_yolu=cikti,
                motor="elevenlabs",
                elevenlabs_aktif=True,
                overwrite=True,
            )
            self.assertTrue(yol.exists())
            self.assertEqual(yol.read_bytes(), dummy_audio)
            json_p = yol.with_suffix(".json")
            self.assertTrue(json_p.exists())
            zamanlar = json.loads(json_p.read_text(encoding="utf-8"))
            self.assertEqual(len(zamanlar), 1)
            self.assertEqual(zamanlar[0]["text"], "Selam")

    @patch("src.uretim.ses.get_env")
    @patch("requests.post")
    def test_elevenlabs_hata_verirse_fish_audio_fallback_calisir(self, mock_post, mock_get_env):
        mock_get_env.side_effect = lambda k, v="": {
            "ELEVENLABS_API_KEY": "fake_el_key",
            "ELEVENLABS_VOICE_ID": "J17lijyP1BHYcM7ld0Rg",
            "FISH_AUDIO_API_KEY": "fake_fish_key",
            "FISH_AUDIO_VOICE_ID": "a6d624c6b8de45d2b89eb0da9a691872",
        }.get(k, v)

        el_resp = MagicMock(status_code=402, text="Quota exceeded")
        fish_dummy_audio = b"FISH_AUDIO_MP3_CONTENT" * 100
        fish_resp = MagicMock(status_code=200, content=fish_dummy_audio)
        mock_post.side_effect = [el_resp, fish_resp]

        with tempfile.TemporaryDirectory() as tmp_dir:
            cikti = Path(tmp_dir) / "test_fallback.mp3"
            yol = ses_getir.turkce_tts_uret(
                metin="Sabrediniz",
                cikti_yolu=cikti,
                motor="elevenlabs",
                elevenlabs_aktif=True,
                zaman_damgasi_al=False,
                overwrite=True,
            )
            self.assertTrue(yol.exists())
            self.assertEqual(yol.read_bytes(), fish_dummy_audio)

    def test_kalici_disk_onbellegi(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            cikti = Path(tmp_dir) / "test_cache.mp3"
            cikti.write_bytes(b"EXISTING_VALID_MP3_CONTENT" * 100)
            with patch("requests.post") as mock_post:
                yol = ses_getir.turkce_tts_uret(
                    metin="Herhangi bir metin",
                    cikti_yolu=cikti,
                    overwrite=False,
                )
                mock_post.assert_not_called()
                self.assertEqual(yol, cikti)


if __name__ == "__main__":
    unittest.main()
