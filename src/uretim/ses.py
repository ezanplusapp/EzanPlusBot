"""
ses_getir.py — Ezan Plus Kur'an Tilaveti ve Ses Yöneticisi
EveryAyah API üzerinden telifsiz, yüksek kaliteli hafız seslerini indirir,
birden fazla ayeti birleştirir ve ses süresini hesaplar.
"""

from __future__ import annotations

import re
import logging
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import requests
import imageio_ffmpeg

from ..ayar import AYARLAR, KOK_DIZIN, get_env

log = logging.getLogger(__name__)

SES_DIZINI = KOK_DIZIN / "assets" / "audio"
SES_DIZINI.mkdir(parents=True, exist_ok=True)

# EveryAyah Hafız Klasörü (Mishary Rashid Alafasy 128kbps)
HAFIZ_URL_TABAN = "https://everyayah.com/data/Alafasy_128kbps"


def ayet_sesi_indir(sure_no: int, ayet_no: int) -> Path:
    """Belirtilen sure ve ayetin MP3 ses dosyasını indirir."""
    # EveryAyah dosya adı formatı: 3 haneli sure + 3 haneli ayet (Örn: 094005.mp3)
    dosya_adi = f"{sure_no:03d}{ayet_no:03d}.mp3"
    hedef_yol = SES_DIZINI / dosya_adi

    if hedef_yol.exists() and hedef_yol.stat().st_size > 1000:
        log.info(f"Ayet sesi zaten mevcut: {hedef_yol}")
        return hedef_yol

    url = f"{HAFIZ_URL_TABAN}/{dosya_adi}"
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
    son_hata = None
    for deneme in range(1, 3):
        try:
            log.info(f"Ayet sesi indiriliyor (Deneme {deneme}/2): {url}")
            res = requests.get(url, headers=headers, timeout=25)
            res.raise_for_status()
            hedef_yol.write_bytes(res.content)
            return hedef_yol
        except Exception as e:
            son_hata = e
            log.warning(f"Ayet sesi indirme hatası (Deneme {deneme}/2): {e}")
            if deneme < 2:
                import time
                time.sleep(2)

    raise RuntimeError(f"Ayet sesi indirilemedi ({url}): {son_hata}")


def ses_sure_hesapla(ses_yolu: Path) -> float:
    """FFmpeg kullanarak ses dosyasının tam süresini (saniye) döner."""
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [exe, "-i", str(ses_yolu)]
    res = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    # Duration: 00:00:04.56 çıktısını ara
    import re
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
    if not m:
        log.warning(f"Süre okunamadı: {ses_yolu}, varsayılan 5.0 sn veriliyor.")
        return 5.0

    saat, dakika, saniye = m.groups()
    toplam_sn = (int(saat) * 3600) + (int(dakika) * 60) + float(saniye)
    return toplam_sn


def ayet_seslerini_birlestir(sure_no: int, ayet_listesi: List[int], cikti_adi: Optional[str] = None) -> Path:
    """
    Birden fazla ayetin ses dosyasını sırayla indirir ve tek bir MP3 dosyasında birleştirir.
    """
    indirilen_yollar: List[Path] = []
    for ayet_no in ayet_listesi:
        yol = ayet_sesi_indir(sure_no, ayet_no)
        indirilen_yollar.append(yol)

    if len(indirilen_yollar) == 1:
        return indirilen_yollar[0]

    if not cikti_adi:
        ayet_str = "_".join(str(a) for a in ayet_listesi)
        cikti_adi = f"birlestirilmis_{sure_no}_{ayet_str}.mp3"

    cikti_yolu = SES_DIZINI / cikti_adi
    exe = imageio_ffmpeg.get_ffmpeg_exe()

    # FFmpeg concat demuxer için liste dosyası oluştur
    liste_yolu = SES_DIZINI / "concat_listesi.txt"
    with open(liste_yolu, "w", encoding="utf-8") as f:
        for p in indirilen_yollar:
            f.write(f"file '{p.absolute()}'\n")

    cmd = [
        exe, "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(liste_yolu),
        "-c", "copy",
        str(cikti_yolu),
    ]

    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    if liste_yolu.exists():
        liste_yolu.unlink()

    return cikti_yolu


_ZAMAN_CACHE: Dict[int, dict] = {}


def ayet_kelime_zamanlari_getir(sure_no: int, ayet_no: int) -> List[Tuple[int, float, float]]:
    """
    Şeyh Mişari Râşid el-Afâsî için yerel repodaki (data/zamanlar/sure_{sure_no}.json)
    tescilli kelime başlangıç/bitiş zaman damgalarını döner.
    114 sûrenin tamamı yerel repoda saklandığı için harici API bağımlılığı ve gecikmesi yoktur.
    Dönen her eleman: (kelime_indeksi_0_tabanli, baslangic_sn, bitis_sn)
    """
    if sure_no in _ZAMAN_CACHE:
        data = _ZAMAN_CACHE[sure_no]
    else:
        zaman_klasoru = KOK_DIZIN / "data" / "zamanlar"
        cache_dosyasi = zaman_klasoru / f"sure_{sure_no}.json"
        data = None
        if cache_dosyasi.exists():
            try:
                import json
                data = json.loads(cache_dosyasi.read_text(encoding="utf-8"))
                _ZAMAN_CACHE[sure_no] = data
            except Exception as e:
                log.warning(f"Zaman önbelleği okunamadı: {e}")

        if not data:
            url = f"https://api.qurancdn.com/api/qdc/audio/reciters/7/audio_files?chapter={sure_no}&segments=true"
            headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
            try:
                res = requests.get(url, headers=headers, timeout=15)
                if res.status_code == 200:
                    data = res.json()
                    import json
                    cache_dosyasi.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    _ZAMAN_CACHE[sure_no] = data
                    log.info(f"QuranCDN zaman damgaları indirildi ve önbelleğe alındı (Sûre: {sure_no})")
                else:
                    log.warning(f"QuranCDN zaman damgaları yanıt kodu: {res.status_code}")
            except Exception as e:
                log.warning(f"QuranCDN zaman damgaları alınamadı ({url}): {e}")
                return []

    if not data:
        return []

    af = data.get("audio_files", [{}])[0]
    verse_key = f"{sure_no}:{ayet_no}"
    for vt in af.get("verse_timings", []):
        if vt.get("verse_key") == verse_key:
            raw_segments = vt.get("segments", [])
            segments = [list(s) for s in raw_segments if isinstance(s, (list, tuple)) and len(s) >= 2]
            if not segments:
                return []

            # Trailing end marker: Eğer son segment 2 elemanlıysa ve önceki segmentin bitişinde/sonrasındaysa elenir
            if len(segments) > 1 and len(segments[-1]) == 2:
                if len(segments[-2]) >= 3 and segments[-1][1] >= segments[-2][2] - 10:
                    segments = segments[:-1]

            if not segments:
                return []

            # EveryAyah bağımsız ayet ses dosyası daima ilk kelimenin telaffuzuyla başlar (segments[0][1]).
            ayah_start = segments[0][1]
            ayah_end = vt.get("timestamp_to", ayah_start)
            zamanlar = []
            frontier = 0
            for i, seg in enumerate(segments):
                raw_idx = int(seg[0]) - 1  # 1-based -> 0-based
                s_sec = max(0.0, (seg[1] - ayah_start) / 1000.0)
                if len(seg) >= 3:
                    e_sec = max(s_sec + 0.05, (seg[2] - ayah_start) / 1000.0)
                else:
                    e_sec = max(s_sec + 0.05, (ayah_end - ayah_start) / 1000.0)

                w_idx = raw_idx
                # Future spike kontrolü: raw_idx beklenmedik şekilde zıplamış ve sonra geri düşüyorsa
                if w_idx > frontier + 1 and i + 1 < len(segments):
                    drops_later = any(int(segments[k][0]) - 1 < w_idx for k in range(i + 1, min(len(segments), i + 8)))
                    if drops_later:
                        next_val = int(segments[i + 1][0]) - 1
                        if next_val <= frontier + 1:
                            w_idx = max(0, frontier)
                        else:
                            w_idx = frontier + 1
                elif w_idx < frontier - 4 and i + 1 < len(segments):
                    # Aşırı geri zıplama (örn. durak hatası)
                    next_vals = [int(segments[k][0]) - 1 for k in range(i + 1, min(len(segments), i + 4))]
                    if any(nv >= frontier - 3 for nv in next_vals):
                        w_idx = max(0, frontier)

                frontier = max(frontier, w_idx)
                zamanlar.append((w_idx, round(s_sec, 3), round(e_sec, 3)))
            return zamanlar

    return []


# =========================================================
#  Türkçe Hadis ve Dua Stüdyo Seslendirme Motoru
#  Birincil: Gemini 3.8 Flash TTS (Hadis: Algenib, Dua: tr-tr-storyteller-1)
#            + gemini-transcribe-1 kelime zaman damgaları
#  Pasif/Geri Dönülebilir: ElevenLabs (elevenlabs_aktif: false)
#  Son Yedek (Fallback): Fish Audio S2.1 (Mazlum Kiper)
# =========================================================

GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_GEMINI_TTS_YEDEK_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_GEMINI_TRANSCRIBE_MODEL = "gemini-transcribe-1"
DEFAULT_GEMINI_VOICE_ID = "tr-tr-storyteller-1"
DEFAULT_GEMINI_STYLE = (
    "Warm, calm, deeply respectful Istanbul Turkish spiritual narration. "
    "Natural steady pace, clear articulation, without audible sighs or heavy inhales."
)
DEFAULT_ELEVENLABS_VOICE_ID = "J17lijyP1BHYcM7ld0Rg"  # Adam (Pasif — tek satırla geri dönülebilir)
DEFAULT_FISH_VOICE_ID = "a6d624c6b8de45d2b89eb0da9a691872"  # Mazlum Kiper (Yedek)


def _ses_config_al(ses_ayar: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """config.yaml içindeki `ses` bloğunu doğrudan döner."""
    if isinstance(ses_ayar, dict):
        return ses_ayar
    cfg = AYARLAR.get("ses")
    return cfg if isinstance(cfg, dict) else {}


def gemini_ses_sec(
    kategori: str = "hadis",
    ses_ayar: Optional[Dict[str, object]] = None,
) -> Dict[str, object]:
    """
    Kategoriye göre (hadis -> Algenib 1.08x, dua -> tr-tr-storyteller-1 0.96x)
    Gemini 3.8 TTS ses, hız ve yönetmen stili bilgilerini döner.
    """
    ses_cfg = _ses_config_al(ses_ayar)
    g_cfg = ses_cfg.get("gemini_tts")
    g_cfg = g_cfg if isinstance(g_cfg, dict) else {}

    varsayilan_ses = str(g_cfg.get("varsayilan_ses") or DEFAULT_GEMINI_VOICE_ID)
    varsayilan_stil = str(g_cfg.get("varsayilan_stil") or DEFAULT_GEMINI_STYLE)
    varsayilan_hiz = float(g_cfg.get("hiz") or 0.96)

    harita = g_cfg.get("ses_haritasi")
    harita = harita if isinstance(harita, dict) else {}
    kat_key = (kategori or "hadis").lower().strip()
    kat_ayar = harita.get(kat_key)

    if isinstance(kat_ayar, str):
        return {
            "ses": kat_ayar,
            "hiz": varsayilan_hiz,
            "acilis_stil": varsayilan_stil,
            "devam_stil": varsayilan_stil,
        }
    if isinstance(kat_ayar, dict):
        return {
            "ses": str(kat_ayar.get("ses") or varsayilan_ses),
            "hiz": float(kat_ayar.get("hiz") or varsayilan_hiz),
            "acilis_stil": str(kat_ayar.get("acilis_stil") or varsayilan_stil),
            "devam_stil": str(kat_ayar.get("devam_stil") or kat_ayar.get("acilis_stil") or varsayilan_stil),
        }
    return {
        "ses": varsayilan_ses,
        "hiz": varsayilan_hiz,
        "acilis_stil": varsayilan_stil,
        "devam_stil": varsayilan_stil,
    }


def aktif_spiker_adi(kategori: str = "hadis", ses_ayar: Optional[Dict[str, object]] = None) -> str:
    """Log ve Telegram durum bildirimleri için aktif spiker adını döner."""
    ses_cfg = _ses_config_al(ses_ayar)
    motor = str(ses_cfg.get("motor") or "gemini").lower().strip()
    elevenlabs_aktif = bool(ses_cfg.get("elevenlabs_aktif", False))
    if motor == "gemini" and get_env("GEMINI_API_KEY"):
        sec = gemini_ses_sec(kategori, ses_ayar=ses_cfg)
        return f"Gemini 3.8 ({sec['ses']})"
    if elevenlabs_aktif and get_env("ELEVENLABS_API_KEY"):
        return "Adam (ElevenLabs)"
    return "Mazlum Kiper"


def _gemini_okunus_kaynastir(metin: str) -> str:
    """
    Gemini 3.8 TTS için Türkçe kesme eklerini kaynaştırır (örn. "Allah'ım" -> "Allahım",
    "Rabb'im" -> "Rabbim", "Aksoy'un" -> "Aksoyun") ve iki noktayı doğal durakla zenginleştirir.
    "Kur'an" kelimesindeki ayın duruşunu korur.
    """
    if not metin:
        return ""
    # Kur'an'ı koru (harf yer tutucu sayesinde Kur'an'ın -> Kur'anın kaynaşması da çalışır)
    m = re.sub(r"\bKur['’]an", "KURANAYIN", metin)
    # Türkçe kesme işaretli ekleri kaynaştır
    m = re.sub(r"([A-Za-zÇĞİÖŞÜçğıöşüâîûÂÎÛ]{2,})['’]([a-zçğıöşüâîû]+)", r"\1\2", m)
    m = m.replace("KURANAYIN", "Kur'an")
    # İki nokta üst üste -> doğal durak
    m = re.sub(r":\s+", "... <short pause> ", m)
    return re.sub(r"\s+", " ", m).strip()


def _gemini_metin_blokla(metin: str, acilis_stil: str, devam_stil: str) -> List[Dict[str, object]]:
    """
    Metni Gemini 3.8 TTS Interactions şemasına uygun 1 veya 2 yapısal content bloğuna böler.
    Yönetmen notlarını metin içine değil, speech_metadata.style alanına yerleştirir.
    """
    hazir = _gemini_okunus_kaynastir(metin)
    cumleler = [c.strip() for c in re.split(r"(?<!\.)[.!?](?!\.)\s+", hazir) if c.strip()]
    # Gerçek cümle sonu noktalama işaretini koruyarak ilk cümleden böl
    m_ilk = re.search(r"(?<!\.)[.!?](?!\.)\s+", hazir)
    if m_ilk:
        ilk = hazir[: m_ilk.end()].strip()
        kalan = hazir[m_ilk.end() :].strip()
        if ilk and kalan:
            return [
                {
                    "type": "text",
                    "text": ilk,
                    "annotations": [{"type": "speech_metadata", "style": acilis_stil}],
                },
                {
                    "type": "text",
                    "text": f"<short pause> {kalan}",
                    "annotations": [{"type": "speech_metadata", "style": devam_stil}],
                },
            ]
    return [
        {
            "type": "text",
            "text": hazir,
            "annotations": [{"type": "speech_metadata", "style": acilis_stil}],
        }
    ]


def _parse_offset_sec(offset_val: object) -> float:
    """'0.760s' veya float/int saniye değerini float saniyeye çevirir."""
    if isinstance(offset_val, (int, float)):
        return float(offset_val)
    s = str(offset_val or "0").strip().rstrip("sS")
    try:
        return float(s)
    except ValueError:
        return 0.0


def gemini_kelime_zamanlari_cikar(
    mp3_yolu: Path,
    api_key: str,
    transcribe_model: str = DEFAULT_GEMINI_TRANSCRIBE_MODEL,
) -> List[Dict[str, object]]:
    """
    Üretilen MP3 dosyasından `gemini-transcribe-1` (v1beta) ile kelime bazlı milisaniye
    zaman damgalarını çıkarır. Dönen format: [{'text': 'kelime', 'start': 0.08, 'end': 0.76}, ...]
    """
    import base64

    if not api_key or not mp3_yolu.exists():
        return []
    mp3_b64 = base64.b64encode(mp3_yolu.read_bytes()).decode("ascii")
    payload = {
        "model": transcribe_model,
        "input": [{"type": "audio", "data": mp3_b64, "mime_type": "audio/mp3"}],
        "generation_config": {
            "transcription_config": {
                "mode": {"type": "verbatim", "timestamp_granularities": ["word"]},
                "language_codes": ["tr-TR"],
            }
        },
    }
    try:
        resp = requests.post(
            GEMINI_INTERACTIONS_URL,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=60,
        )
        if resp.status_code != 200:
            log.warning("Gemini Transcribe kelime zaman damgası hatası (%s): %s", resp.status_code, resp.text[:250])
            return []
        data = resp.json()
        words: List[Dict[str, object]] = []
        for step in data.get("steps", []):
            if step.get("type") not in (None, "model_output"):
                continue
            for content in step.get("content", []):
                for ann in content.get("annotations", []):
                    if ann.get("type") == "word_info":
                        w_txt = str(ann.get("text") or "").strip()
                        if not w_txt:
                            continue
                        s_sec = _parse_offset_sec(ann.get("start_offset"))
                        e_sec = max(s_sec + 0.05, _parse_offset_sec(ann.get("end_offset")))
                        words.append({
                            "text": w_txt,
                            "start": round(s_sec, 3),
                            "end": round(e_sec, 3),
                        })
        return words
    except Exception as e:
        log.warning("Gemini Transcribe zaman damgası çıkarılamadı: %s", e)
        return []


def gemini_tts_seslendir(
    metin: str,
    cikti_yolu: Path,
    kategori: str = "hadis",
    ses_id: Optional[str] = None,
    hiz: Optional[float] = None,
    zaman_damgasi_al: bool = True,
    ses_ayar: Optional[Dict[str, object]] = None,
) -> Path:
    """
    Gemini 3.8 Flash TTS (`v1beta/interactions`) ile Türkçe metni seslendirir,
    FFmpeg ile hız (atempo) ve 128k MP3 dönüşümünü uygular.
    `429` veya geçici sunucu/ağ hatasında `gemini-3.8-flash-lite-tts` yedeğine düşer;
    `401/403` yetki hatasında hemen durur.
    """
    import base64
    import json

    api_key = get_env("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY tanımlı değil!")

    ses_cfg = _ses_config_al(ses_ayar)
    g_cfg = ses_cfg.get("gemini_tts")
    g_cfg = g_cfg if isinstance(g_cfg, dict) else {}

    ana_model = str(g_cfg.get("model") or DEFAULT_GEMINI_TTS_MODEL)
    yedek_model = str(g_cfg.get("yedek_model") or DEFAULT_GEMINI_TTS_YEDEK_MODEL)
    transcribe_model = str(g_cfg.get("transcribe_model") or DEFAULT_GEMINI_TRANSCRIBE_MODEL)

    sec = gemini_ses_sec(kategori, ses_ayar=ses_cfg)
    aktif_ses = ses_id or str(sec["ses"])
    aktif_hiz = float(hiz if hiz is not None else sec["hiz"])
    bloklar = _gemini_metin_blokla(metin, str(sec["acilis_stil"]), str(sec["devam_stil"]))

    modeller = [ana_model]
    if yedek_model and yedek_model != ana_model:
        modeller.append(yedek_model)

    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    son_hata = ""
    audio_b64 = ""

    for mdl in modeller:
        payload = {
            "model": mdl,
            "input": [{"type": "user_input", "content": bloklar}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": aktif_ses}]},
        }
        try:
            log.info("🎙️ Gemini TTS çağrılıyor [%s | %s | hiz=%.2f]: %s...", mdl, aktif_ses, aktif_hiz, metin[:45])
            resp = requests.post(GEMINI_INTERACTIONS_URL, headers=headers, json=payload, timeout=90)
            if resp.status_code == 200:
                res_data = resp.json()
                for step in res_data.get("steps", []):
                    if step.get("type") == "model_output":
                        for item in step.get("content", []):
                            if item.get("type") == "audio" and item.get("data"):
                                audio_b64 = item["data"]
                                break
                    if audio_b64:
                        break
                if audio_b64:
                    break
                son_hata = f"{mdl}: Yanıtta ses verisi (audio.data) bulunamadı"
                log.warning(son_hata)
            elif resp.status_code in (401, 403):
                raise RuntimeError(f"Gemini TTS yetki hatası ({resp.status_code}): {resp.text[:300]}")
            else:
                son_hata = f"{mdl} HTTP {resp.status_code}: {resp.text[:250]}"
                log.warning("Gemini TTS hatası (%s), yedek model deneniyor...", son_hata)
        except RuntimeError:
            raise
        except Exception as e:
            son_hata = f"{mdl} ağ hatası: {e}"
            log.warning("Gemini TTS bağlantı hatası (%s), yedek model deneniyor...", son_hata)

    if not audio_b64:
        raise RuntimeError(f"Gemini TTS ses üretemedi: {son_hata}")

    raw_wav = base64.b64decode(audio_b64)
    if len(raw_wav) <= 1000:
        raise RuntimeError("Gemini TTS geçersiz/boş ses verisi döndürdü.")

    cikti_yolu = Path(cikti_yolu)
    cikti_yolu.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = cikti_yolu.with_suffix(".tmp.wav")
    try:
        tmp_wav.write_bytes(raw_wav)
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        atempo_val = max(0.5, min(2.0, aktif_hiz))
        subprocess.run(
            [
                exe, "-y", "-i", str(tmp_wav),
                "-af", f"atempo={atempo_val:.2f}",
                "-c:a", "libmp3lame", "-b:a", "128k",
                str(cikti_yolu),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    finally:
        if tmp_wav.exists():
            tmp_wav.unlink()

    if zaman_damgasi_al:
        words = gemini_kelime_zamanlari_cikar(cikti_yolu, api_key=api_key, transcribe_model=transcribe_model)
        if words:
            json_yolu = cikti_yolu.with_suffix(".json")
            json_yolu.write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
            log.info("Gemini Transcribe kelime zaman damgaları kaydedildi (%d kelime): %s", len(words), json_yolu)

    log.info("Gemini TTS sesi başarıyla üretildi: %s (%d bayt)", cikti_yolu, cikti_yolu.stat().st_size)
    return cikti_yolu


def _elevenlabs_chars_to_words(characters: list, start_times: list, end_times: list) -> list:
    """
    ElevenLabs karakter bazlı hizalamalarını kelime bazlı zaman damgalarına dönüştürür.
    Dönen format: [{'text': 'kelime', 'start': 0.12, 'end': 0.45}, ...]
    """
    words = []
    cur_chars = []
    w_start = None
    last_end = None
    for ch, s, e in zip(characters, start_times, end_times):
        if ch.isspace():
            if cur_chars:
                w_str = "".join(cur_chars).strip()
                if w_str:
                    words.append({
                        "text": w_str,
                        "start": round(float(w_start), 3),
                        "end": round(float(last_end), 3)
                    })
                cur_chars = []
                w_start = None
        else:
            if w_start is None:
                w_start = s
            cur_chars.append(ch)
            last_end = e
    if cur_chars:
        w_str = "".join(cur_chars).strip()
        if w_str:
            words.append({
                "text": w_str,
                "start": round(float(w_start), 3),
                "end": round(float(last_end), 3)
            })
    return words


def turkce_kisaltmalari_genislet(metin: str) -> str:
    """
    Dini ve edebi metinlerdeki yaygın kısaltmaları (Hz., s.a.v., r.a., a.s., c.c. vb.)
    yapay zeka spikerinin (Fish Audio) "hetz", "sav" gibi yapay veya mekanik sesler
    çıkarmasını önlemek ve metin-ses uyumunu kusursuzlaştırmak için tam Türkçe telaffuzlarına genişletir.
    """
    if not metin:
        return ""
    import re

    # 1. Hazreti Kısaltması (Hz. / Hz / hz. / hz)
    # Hz. Peygamber, Hz. Ali, Hz Âişe, Hz. Ebû Bekir, Hz.Peygamber (boşluksuz)
    metin = re.sub(r'\b[Hh]z\.?\s+', 'Hazreti ', metin)
    metin = re.sub(r'\b[Hh]z\.(?=[A-ZÇĞİÖŞÜÂÎÛ])', 'Hazreti ', metin)
    metin = re.sub(r'\b[Hh]z\.?[\'’](?=[a-zçğıöşüâîû])', "Hazreti'", metin)

    # 2. Salavat-ı Şerife (s.a.v., sav, s.a.s., sas)
    # Ekli durumlar: (s.a.v.)'e -> sallallahu aleyhi vesellem'e
    metin = re.sub(r'\(\s*[sS]\.?[aA]\.?[vVsS]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"sallallahu aleyhi vesellem'\1", metin)
    metin = re.sub(r'\(\s*[sS]\.?[aA]\.?[vVsS]\.?\s*\)', 'sallallahu aleyhi vesellem', metin)
    metin = re.sub(r'\b[sS]\.[aA]\.[vVsS]\.?[\'’]([a-zçğıöşüâîû]+)', r"sallallahu aleyhi vesellem'\1", metin)
    metin = re.sub(r'\b[sS]\.[aA]\.[vVsS]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'sallallahu aleyhi vesellem', metin)
    metin = re.sub(r'\b[sS][aA][vV]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'sallallahu aleyhi vesellem', metin)
    metin = re.sub(r'\b[sS][aA][sS]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'sallallahu aleyhi vesellem', metin)

    # 3. Sahabi Duası (r.a., ra, r.anh, r.anhâ, r.anhüm, r.anhüma)
    # Ekli parantezli durumlar: (r.a.)'dan, (r.a)'den
    metin = re.sub(r'\(\s*[rR]\.?\s*anhümâ\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anhüma'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anhüm\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anhüm'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anhâ\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anhâ'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anha\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anhâ'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anh\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anh'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?[aA]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anh'\1", metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR][aA]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anh'\1", metin, flags=re.IGNORECASE)

    # Eksiz parantezli durumlar
    metin = re.sub(r'\(\s*[rR]\.?\s*anhümâ\s*\)', 'radıyallahu anhüma', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anhüm\s*\)', 'radıyallahu anhüm', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anhâ\s*\)', 'radıyallahu anhâ', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anha\s*\)', 'radıyallahu anhâ', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?\s*anh\s*\)', 'radıyallahu anh', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]\.?[aA]\.?\s*\)', 'radıyallahu anh', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR][aA]\.?\s*\)', 'radıyallahu anh', metin, flags=re.IGNORECASE)

    # Parantezsiz durumlar
    metin = re.sub(r'\b[rR]\.[aA]\.?[\'’]([a-zçğıöşüâîû]+)', r"radıyallahu anh'\1", metin)
    metin = re.sub(r'\b[rR]\.[aA]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'radıyallahu anh', metin)
    metin = re.sub(r'\b[rR][aA]\.(?=\s|[,\.;:!?\'’\"]|$)', 'radıyallahu anh', metin)

    # 4. Peygamber Duası (a.s., as)
    metin = re.sub(r'\(\s*[aA]\.?[sS]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"aleyhisselam'\1", metin)
    metin = re.sub(r'\(\s*[aA][sS]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"aleyhisselam'\1", metin)
    metin = re.sub(r'\(\s*[aA]\.?[sS]\.?\s*\)', 'aleyhisselam', metin)
    metin = re.sub(r'\(\s*[aA][sS]\.?\s*\)', 'aleyhisselam', metin)
    metin = re.sub(r'\b[aA]\.[sS]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'aleyhisselam', metin)
    metin = re.sub(r'\b[aA][sS]\.(?=\s|[,\.;:!?\'’\"]|$)', 'aleyhisselam', metin)

    # 5. Ta'zim ve Hürmet Lafızları (c.c., cc, k.v., k.s., rh.a.)
    metin = re.sub(r'\(\s*[cC]\.?[cC]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"celle celaluhu'\1", metin)
    metin = re.sub(r'\(\s*[cC][cC]\.?\s*\)[\'’]([a-zçğıöşüâîû]+)', r"celle celaluhu'\1", metin)
    metin = re.sub(r'\(\s*[cC]\.?[cC]\.?\s*\)', 'celle celaluhu', metin)
    metin = re.sub(r'\(\s*[cC][cC]\.?\s*\)', 'celle celaluhu', metin)
    metin = re.sub(r'\b[cC]\.[cC]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'celle celaluhu', metin)
    metin = re.sub(r'\b[cC][cC]\.(?=\s|[,\.;:!?\'’\"]|$)', 'celle celaluhu', metin)

    metin = re.sub(r'\(\s*[kK]\.?[vV]\.?\s*\)', 'kerremallahu vecheh', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\b[kK]\.[vV]\.?(?=\s|[,\.;:!?\'’\"]|$)', 'kerremallahu vecheh', metin)
    metin = re.sub(r'\(\s*[kK]\.?[sS]\.?\s*\)', 'kaddesallahu sırrah', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\(\s*[rR]h?\.[aA]\.?\s*\)', 'rahmetullahi aleyh', metin, flags=re.IGNORECASE)

    # 6. Genel Türkçe Kısaltmalar ve Eğik Çizgi (/) Ayrıştırma
    metin = re.sub(r'\bvb\.(?=\s|[,\.;:!?\'’\"]|$)', 've benzeri', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\bvs\.(?=\s|[,\.;:!?\'’\"]|$)', 've saire', metin, flags=re.IGNORECASE)
    metin = re.sub(r'\bbkz\.(?=\s|[,\.;:!?\'’\"]|$)', 'bakınız', metin, flags=re.IGNORECASE)
    # Uzun birleşik eğik çizgili ifadeleri (örn. kışkırtmalarından/vesveselerinden) hem satır sarımı hem doğal seslendirme için ayır
    metin = re.sub(r'([A-Za-zÇĞİÖŞÜçğıöşüâîûÂÎÛ]{3,})\s*/\s*([A-Za-zÇĞİÖŞÜçğıöşüâîûÂÎÛ]{3,})', r'\1 ve \2', metin)
    # Yaygın dizgi/harf tekrar pürüzlerini onar
    metin = re.sub(r'\bölüümüz\b', 'ölümüz', metin, flags=re.IGNORECASE)

    # Fazla boşlukları toparla
    metin = re.sub(r'\s+', ' ', metin).strip()
    return metin


def turkce_fonetik_temizle(metin: str) -> str:
    """
    Hadis ve dualardaki lafızları
    yapay zekanın pürüzsüz ve doğal Türkçe telaffuz etmesi için normalleştirir.
    Kısaltmaları (Hz. -> Hazreti vb.) genişletir.
    Markdown işaretlerini ayıklar. Şapkalı harfler (â, î, û) korunur.
    """
    if not metin:
        return ""
    import re

    # Markdown temizliği (**bold**, *italic*)
    metin = re.sub(r"\*\*([^*]+)\*\*", r"\1", metin)
    metin = re.sub(r"\*([^*]+)\*", r"\1", metin)

    # Kısaltmaları genişlet (Hz., s.a.v., r.a. vb.)
    metin = turkce_kisaltmalari_genislet(metin)

    # Sıkça rastlanan fonetik pürüzleri akıcı Türkçeye eşle
    # Şapkalı harfler (â, î, û) korunur; Fish Audio S2.1 modelinin uzun ünlüleri (örn: takvâ, hidâyet, ahlâk)
    # asil ve vakur şekilde uzatarak okuması sağlanır.
    donusumler = {
        "sallallahu aleyhi ve sellem": "sallallahu aleyhi vesellem",
        "sallallâhu aleyhi ve sellem": "sallallahu aleyhi vesellem",
        "radıyallahu anhumâ": "radıyallahu anhüma",
        "radıyallahu anhümâ": "radıyallahu anhüma",
        "aleyhi's-selâm": "aleyhisselam",
        "aleyhis-selâm": "aleyhisselam",
        "aleyhisselâm": "aleyhisselam",
    }
    for eski, yeni in donusumler.items():
        metin = metin.replace(eski, yeni)

    # Fazla boşlukları toparla
    metin = re.sub(r"\s+", " ", metin).strip()
    return metin


def dua_fonetik_ve_es_hazirla(metin: str) -> str:
    """
    Dua metinlerinde seslendirmenin (Mazlum Kiper) tefekkür derinliğine uygun şekilde
    nefes almasını ("es vermesini") sağlamak için nida ve münacat öbeklerine
    doğal virgül ve durak işaretleri yerleştirir.
    """
    if not metin:
        return ""
    metin = metin.strip()

    # Yaygın nida ve münacat terkiplerinden sonra YALNIZCA devamında kelime geliyorsa virgül ekle
    # (Cümle sonlarında 'Rabbim.' -> 'Rabbim, .' hatasını %100 engeller)
    devaminda_kelime = r'(?=\s+[A-Za-zÇĞİÖŞÜçğıöşüâîûÂÎÛ“"\'])'
    nida_kaliplari = [
        (r'\b(Ey\s+Rabbimiz)' + devaminda_kelime, r'\1,'),
        (r'\b(Ey\s+Rabbim)' + devaminda_kelime, r'\1,'),
        (r'\b(Ey\s+Allah[\'’]ım)' + devaminda_kelime, r'\1,'),
        (r'\b(Allah[\'’]ım)' + devaminda_kelime, r'\1,'),
        (r'\b(Rabbimiz)' + devaminda_kelime, r'\1,'),
        (r'\b(Rabbim)' + devaminda_kelime, r'\1,'),
        (r'\b(Yâ\s+Rabbi|Ya\s+Rabbi)' + devaminda_kelime, r'\1,'),
        (r'\b(Yâ\s+Rab|Ya\s+Rab)' + devaminda_kelime, r'\1,'),
        (r'\b(Ey\s+merhametlilerin\s+en\s+merhametlisi)' + devaminda_kelime, r'\1,'),
        (r'\b(Ey\s+kalpleri\s+çekip\s+çeviren\s+Rabbim)' + devaminda_kelime, r'\1,'),
    ]
    for pattern, repl in nida_kaliplari:
        metin = re.sub(pattern, repl, metin, flags=re.IGNORECASE)

    # Noktalamadan önceki gereksiz boşlukları, ', .' çakışmalarını ve mükerrer virgülleri temizle
    metin = re.sub(r',\s*([.,;:!?])', r'\1', metin)
    metin = re.sub(r'\s+([.,;:!?])', r'\1', metin)
    metin = re.sub(r'\s*,\s*', ', ', metin)
    metin = re.sub(r',+', ',', metin)
    metin = re.sub(r',\s*([.;:!?])', r'\1', metin)
    metin = re.sub(r'\s+', ' ', metin).strip()
    return metin


IMAMLAR_REGEX = r'Buhârî|Müslim|Ebû Dâvûd|Tirmizî|Nesâî|İbni Mâce|İbn Mâce|Muvatta|Ahmed(?:\s+b\.\s+Hanbel)?|Dârimî'


def hadis_metninden_kaynaklari_temizle(metin: str) -> str:
    """
    Hadis metnindeki kitap, râvi veya fıkıh kaynağı atıflarını (Buhârî, Müslim, dipnotlar vb.)
    metinden ayıklar. Mazlum Kiper spiker sesinin ASLA kaynak referansı (Örn: 'Müslim, Birr 129')
    okumamasını, yalnızca hadisin edebi ve nebevî mealini seslendirmesini garanti eder.
    """
    if not metin:
        return ""
    import re
    m = metin.strip()

    # 1. Köşeli ve normal parantez içindeki kaynak atıfları:
    # (Buhârî, Merdâ 6; Müslim, Birr 54) veya [Tevbe sûresi (9), 79]
    m = re.sub(r'\s*\[[^\]]*\]', '', m)
    m = re.sub(r'\s*\(\s*(?:Ayrıca\s+)?(?:bkz?\.?\s*)?(?:' + IMAMLAR_REGEX + r')\b[^\)]*\)', '', m, flags=re.IGNORECASE)

    # 2. Metin sonundaki çıplak kaynak atıfları:
    # Örneğin '. Buhârî, Edeb 2; Müslim, Birr 1.' veya 'Buhârî, Teheccüd 9'
    pat_son = re.compile(
        r'(?:[\s\.,;—\-]+|\b)(?:(?:Ayrıca\s+)?bkz?\.?\s*)?(?:' + IMAMLAR_REGEX + r')\s*[,:]\s*[^.!?\n]+(?:[\.;,]\s*(?:' + IMAMLAR_REGEX + r')\s*[,:]\s*[^.!?\n]+)*(?:[\s\.,;—\-]+(?:Ayrıca\s+)?bkz?\.?.*)?$',
        re.IGNORECASE
    )
    for _ in range(5):
        m2 = pat_son.sub('', m).strip()
        if m2 == m:
            break
        m = m2

    # 3. Metin sonunda kalmış 'Ayrıca bkz?...' kuyrukları
    m = re.sub(r'[\s\.,;—\-]+(?:Ayrıca\s+)?bkz?\.?.*$', '', m, flags=re.IGNORECASE).strip()

    # 4. Tırnak, çizgi ve fazla boşlukları temizle
    return m.strip('“”\"\' —-')


KORUNACAK_OZEL_ISIMLER = {
    "Allah", "Allah’ın", "Allah'ın", "Allah’a", "Allah'a", "Allah’tan", "Allah'tan", 
    "Allah’ı", "Allah'ı", "Allah’la", "Allah'la", "Allahım", "Allah'ım", "Allah’ım",
    "Allahümme", "Allâhümme", "Allāhümme", "Allâhumme", "Allāh", "Celle", "Celaluhu",
    "Cenâb-ı", "Cenâb-ı Hak", "Hak", "Hak Teâlâ", "Teâlâ", "Teâlâ’nın", "Teâlâ'nın", 
    "Teâlâ’ya", "Teâlâ'ya", "Teâlâ’dan", "Teâlâ'dan", "Teâlâ’yı", "Teâlâ'yı",
    "Rabb", "Rabbi", "Rabbim", "Rabbimiz", "Rabbine", "Rabbin",
    "Resûlullah", "Resûlallah", "Resûl-i", "Resûlü", "Peygamber", "Peygamberimiz", "Nebî", "Efendimiz",
    "Muhammed", "Muhammed’e", "Muhammed'e", "Muhammed’in", "Muhammed'in", "Muhammed’i", "Muhammed'i",
    "Ahmet", "Mustafa", "Hazreti", "Hz.",
    "Ebû", "Ebü’l-Abbâs", "Ebü", "Ebü’d-Derdâ", "Ebû Zer", "Ümmü", "Ömer", "Ali", "Osman", 
    "Bekir", "Abdullah", "Hureyre", "Hüreyre", "Âişe", "Aişe", "Enes", "Câbir", "Sa'd", "Sa`d", 
    "Zübeyr", "Muâz", "Hattâb", "Huzeyfe", "Selmân", "Bilâl", "Talha", "Abbâs", "Hasan", "Hüseyin",
    "Fâtıma", "Zeyd", "Abdurrahman", "Üsâme", "Hatice", "Meryem", "Âsiye",
    "Mekke", "Medine", "Kâbe", "Kudüs", "Arafat", "Müzdelife", "Mina", "Uhud", "Bedir",
    "Cebrâil", "Mîkâil", "İsrâfil", "Azrâil",
    "Âdem", "İbrâhim", "İsmâil", "İshâk", "Yâkub", "Yûsuf", "Mûsâ", "Hârûn", "Dâvûd", "Süleymân",
    "Eyyûb", "Yûnus", "İlyâs", "Zekeriyyâ", "Yahyâ", "Îsâ", "Nûh",
    "Kur'an", "Kur’an", "Kur'an-ı", "Kur’an-ı", "Tevrat", "İncil", "Zebur",
    "Buhârî", "Müslim", "Tirmizî", "Nesâî", "Dârimî", "Muvatta", "Riyâzü’s-Sâlihîn"
}

KUCULECEK_ZAMIR_VE_KELIMELER = {
    # 2. Şahıs (Dua ve Hadislerde Allah'a hitaben büyük yazılmış olanlar)
    "Sana": "sana", "Senin": "senin", "Senden": "senden", "Sensin": "sensin", "Sen": "sen", "Sende": "sende",
    "Seninle": "seninle", "Siz": "siz", "Size": "size", "Sizi": "sizi", "Sizin": "sizin", "Sizde": "sizde", "Sizden": "sizden",
    # 3. Şahıs zamirleri
    "O'na": "o'na", "O’na": "o'na", "O'ndan": "o'ndan", "O’ndan": "o'ndan", 
    "O'nun": "o'nun", "O’nun": "o'nun", "O’nundur": "o'nundur", "O'nundur": "o'nundur",
    "Ona": "ona", "Onun": "onun", "Ondan": "ondan", "Onlar": "onlar", "Onları": "onları", "Onlara": "onlara", "Onların": "onların",
    "O": "o", "Kendisi": "kendisi", "Kendisine": "kendisine", "Kendini": "kendini", "Kendine": "kendine", "Kendinden": "kendinden",
    # 1. Şahıs zamirleri
    "Ben": "ben", "Beni": "beni", "Bana": "bana", "Benim": "benim", "Bende": "bende", "Benden": "benden",
    "Biz": "biz", "Bize": "bize", "Bizi": "bizi", "Bizim": "bizim", "Bizde": "bizde", "Bizden": "bizden",
    # İşaret ve miktar sözcükleri
    "Bu": "bu", "Buna": "buna", "Bunu": "bunu", "Bunun": "bunun", "Bunda": "bunda", "Bundan": "bundan",
    "Bunlar": "bunlar", "Bunları": "bunları", "Bunlara": "bunlara", "Bunların": "bunların",
    "Şu": "şu", "Şuna": "şuna", "Şunu": "şunu", "Şunun": "şunun", "Şunlar": "şunlar",
    "Bir": "bir", "Biri": "biri", "Birisi": "birisi", "Birine": "birine", "Birini": "birini", "Birinin": "birinin",
    "Birkaçı": "birkaçı", "Birçok": "birçok", "Birtakım": "birtakım",
    "Her": "her", "Herkes": "herkes", "Herkesin": "herkesin", "Hepsi": "hepsi", "Hepsini": "hepsini", "Hepsine": "hepsine",
    "İki": "iki", "Üç": "üç", "Dört": "dört", "Beş": "beş",
    # Bağlaçlar, edatlar ve zarflar
    "Eğer": "eğer", "Şayet": "şayet", "Fakat": "fakat", "Lakin": "lakin", "Lâkin": "lâkin", "Ama": "ama",
    "Çünkü": "çünkü", "Oysa": "oysa", "Madem": "madem", "Zira": "zira",
    "Daha": "daha", "Sonra": "sonra", "Şimdi": "şimdi", "Artık": "artık", "Önce": "önce",
    "Böylece": "böylece", "Şöylece": "şöylece", "Nasıl": "nasıl", "Neden": "neden", "Niçin": "niçin",
    "Şüphesiz": "şüphesiz", "Muhakkak": "muhakkak", "Elbette": "elbette", "Gerçekten": "gerçekten",
    "Ne": "ne", "Kim": "kim", "Kime": "kime", "Kimi": "kimi", "Kimse": "kimse", "Kimsenin": "kimsenin",
    "Evet": "evet", "Hayır": "hayır", "Peki": "peki", "Yine": "yine", "Yoksa": "yoksa", "Hem": "hem", "İşte": "işte",
    # Diyalog ve fiil kipleri
    "Diye": "diye", "Dedi": "dedi", "Dedim": "dedim", "Dediler": "dediler", "Deyince": "deyince",
    "Sordu": "sordu", "Sordum": "sordum", "Buyurdu": "buyurdu", "Buyurdular": "buyurdular",
    # Yaygın dini kavramlar (cümle içi)
    "Müslüman": "müslüman", "Müslümanın": "müslümanın", "Müslümana": "müslümana",
    "Mümin": "mümin", "Mümine": "mümine", "Müminin": "müminin",
    "Mü’min": "mü’min", "Mü’mine": "mü’mine", "Mü’minin": "mü’minin",
    "İnsan": "insan", "İnsanın": "insanın", "İnsana": "insana",
    "Cennet": "cennet", "Cennete": "cennete", "Cennetin": "cennetin",
    "Cehennem": "cehennem", "Cehenneme": "cehenneme", "Cehennemin": "cehennemin",
}


def turkce_metin_harf_duzelt(metin: str) -> str:
    """
    Hadis ve dua metinlerindeki alakasız cümle içi büyük harfleri edebi ve doğal Türkçeye normalize eder.
    - Cümle başı veya doğrudan alıntı başlangıcı olmayan zamirleri (Sana -> sana, O'na -> o'na, Ben -> ben) küçültür.
    - Metne sızmış bâb/kitap atıflarını (hadis_metninden_kaynaklari_temizle ile) temizler.
    - Kutsal isimleri (Allah, Resûlullah, Cenâb-ı Hak, sahâbî adları, Kâbe vb.) titizlikle muhafaza eder.
    """
    if not metin:
        return ""
    import re

    # 1. Kalıntı kaynakları ayıkla
    metin = hadis_metninden_kaynaklari_temizle(metin)

    # 2. Token bazlı akıllı cümle çözümleme
    tokens = re.split(r'(\s+)', metin)
    yeni_tokens = []
    cumle_basi = True

    for token in tokens:
        if not token or token.isspace():
            yeni_tokens.append(token)
            continue

        m_on = re.match(r'^([“\"\'\(\[—\*\-]+)(.*)$', token)
        if m_on:
            on_ek, kalan = m_on.groups()
        else:
            on_ek, kalan = "", token

        m_arka = re.match(r'^(.*?)([”\"\'\)\]\*\.,;:!?—\-]+)$', kalan)
        if m_arka:
            kelime, arka_ek = m_arka.groups()
        else:
            kelime, arka_ek = kalan, ""

        alıntı_baslangici = any(c in on_ek for c in ["“", '"'])

        if kelime in ("Diye", "Dedi", "Dedim", "Dediler", "Deyince"):
            kelime = KUCULECEK_ZAMIR_VE_KELIMELER[kelime]
        elif not cumle_basi and not alıntı_baslangici and kelime in KUCULECEK_ZAMIR_VE_KELIMELER:
            if kelime not in KORUNACAK_OZEL_ISIMLER:
                kelime = KUCULECEK_ZAMIR_VE_KELIMELER[kelime]

        yeni_tokens.append(f"{on_ek}{kelime}{arka_ek}")

        if any(c in arka_ek for c in [".", "!", "?", "…"]):
            cumle_basi = True
        elif ":" in arka_ek:
            cumle_basi = True
        else:
            cumle_basi = False

    return "".join(yeni_tokens)


def turkce_tts_uret(
    metin: str,
    cikti_yolu: Optional[Path] = None,
    kategori: str = "hadis",
    icerik_id: Optional[str] = None,
    ses_id: Optional[str] = None,
    hiz: Optional[float] = None,
    model: Optional[str] = None,
    ton_promptu: Optional[str] = None,
    zaman_damgasi_al: bool = True,
    overwrite: bool = False,
    motor: Optional[str] = None,
    elevenlabs_aktif: Optional[bool] = None,
    ses_ayar: Optional[Dict[str, object]] = None,
) -> Path:
    """
    Türkçe Hadis veya Dua metnini yüksek kaliteli MP3 sesine ve kelime zaman damgalarına dönüştürür.
    Birincil Motor: Gemini 3.8 Flash TTS (`config.yaml` -> `ses.motor: "gemini"`, Hadis: Algenib,
                    Dua: tr-tr-storyteller-1) + `gemini-transcribe-1` kelime zaman damgaları.
    Geri Dönülebilir Motor: ElevenLabs (`ses.elevenlabs_aktif: true` yapıldığında tek satırla aktif olur).
    Son Yedek / Fallback Motor: Fish Audio S2.1 (Mazlum Kiper sesi).

    Metin hash'ine duyarlı kalıcı disk önbellek mekanizmasıyla mükerrer çağrıları engellerken,
    metin veya ses değiştiğinde %100 güncel ses üretimini garanti eder.
    """
    import base64
    import json
    import hashlib

    # 1. Metni fonetik ve duraklama açısından hazırla
    if kategori == "dua":
        temiz_metin = turkce_fonetik_temizle(dua_fonetik_ve_es_hazirla(metin))
    elif kategori == "hadis":
        temiz_metin = turkce_fonetik_temizle(hadis_metninden_kaynaklari_temizle(metin))
    else:
        temiz_metin = turkce_fonetik_temizle(metin)

    # 2. Motor ve yapılandırma çözümü (config.yaml -> ses)
    ses_cfg = _ses_config_al(ses_ayar)
    aktif_motor = (motor or str(ses_cfg.get("motor") or "gemini")).lower().strip()
    el_aktif = bool(ses_cfg.get("elevenlabs_aktif", False)) if elevenlabs_aktif is None else bool(elevenlabs_aktif)

    gemini_key = get_env("GEMINI_API_KEY")
    elevenlabs_key = get_env("ELEVENLABS_API_KEY") if el_aktif else ""
    fish_key = get_env("FISH_AUDIO_API_KEY")

    gemini_kullanilabilir = (aktif_motor == "gemini") and bool(gemini_key)

    if not gemini_kullanilabilir and not elevenlabs_key and not fish_key:
        raise ValueError(
            "Aktif TTS sağlayıcısı için API anahtarı bulunamadı! "
            "(GEMINI_API_KEY, elevenlabs_aktif=true ise ELEVENLABS_API_KEY veya FISH_AUDIO_API_KEY gerekli)"
        )

    # Aktif ses ID ve hız belirleme (hash anahtarı için)
    if gemini_kullanilabilir:
        g_sec = gemini_ses_sec(kategori, ses_ayar=ses_cfg)
        active_voice_id = ses_id or str(g_sec["ses"])
        efektif_hiz = float(hiz if hiz is not None else g_sec["hiz"])
    elif elevenlabs_key:
        active_voice_id = ses_id or get_env("ELEVENLABS_VOICE_ID", DEFAULT_ELEVENLABS_VOICE_ID)
        efektif_hiz = float(hiz if hiz is not None else 0.9)
    else:
        active_voice_id = ses_id or get_env("FISH_AUDIO_VOICE_ID", DEFAULT_FISH_VOICE_ID)
        efektif_hiz = float(hiz if hiz is not None else 0.9)

    # Çıktı yolunu belirle (Temiz metin, hız ve aktif ses hash'i ile tam eşleşme garantisi)
    metin_hash = hashlib.md5(f"{temiz_metin}_{efektif_hiz}_{active_voice_id}".encode("utf-8")).hexdigest()[:8]

    if cikti_yolu is None:
        hedef_klasor = KOK_DIZIN / "data" / "sesler" / kategori
        hedef_klasor.mkdir(parents=True, exist_ok=True)
        if icerik_id:
            dosya_adi = f"{icerik_id}_{metin_hash}.mp3"
        else:
            dosya_adi = f"{kategori}_{metin_hash}.mp3"
        cikti_yolu = hedef_klasor / dosya_adi
    else:
        cikti_yolu = Path(cikti_yolu)
        cikti_yolu.parent.mkdir(parents=True, exist_ok=True)

    json_yolu = cikti_yolu.with_suffix(".json")

    # 3. Kalıcı Disk Önbellek Kontrolü (0 Duplicate API Call)
    if not overwrite and cikti_yolu.exists() and cikti_yolu.stat().st_size > 1000:
        log.info(f"Türkçe TTS sesi zaten mevcut (Kalıcı Önbellek): {cikti_yolu}")
        return cikti_yolu

    # 3b. Birincil Motor: Gemini 3.8 Flash TTS (yedek: gemini-3.8-flash-lite-tts)
    if gemini_kullanilabilir:
        try:
            return gemini_tts_seslendir(
                metin=temiz_metin,
                cikti_yolu=cikti_yolu,
                kategori=kategori,
                ses_id=ses_id,
                hiz=efektif_hiz,
                zaman_damgasi_al=zaman_damgasi_al,
                ses_ayar=ses_cfg,
            )
        except Exception as e:
            # 401/403 yetki hatasında yedeğe düşmeden dur (yanlış/iptal anahtar)
            if "yetki hatası" in str(e).lower():
                raise
            log.warning(f"🚨 Gemini 3.8 TTS başarısız oldu ({e}). Yedek motora düşülüyor...")

    # 4. Pasif / Geri Dönülebilir Motor: ElevenLabs (yalnızca elevenlabs_aktif=true ise çalışır)
    elevenlabs_basarili = False
    if el_aktif and elevenlabs_key:
        el_voice_id = ses_id or get_env("ELEVENLABS_VOICE_ID", DEFAULT_ELEVENLABS_VOICE_ID)
        el_model = model or "eleven_multilingual_v2"
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{el_voice_id}/with-timestamps"
        headers = {
            "xi-api-key": elevenlabs_key,
            "Content-Type": "application/json"
        }
        payload = {
            "text": temiz_metin,
            "model_id": el_model,
            "voice_settings": {
                "stability": 0.60,
                "similarity_boost": 0.75,
                "style": 0.0,
                "use_speaker_boost": True,
                "speed": efektif_hiz
            },
            "language_code": "tr"
        }

        son_el_hata = None
        for deneme in range(1, 4):
            try:
                log.info(f"🎙️ ElevenLabs TTS çağrılıyor (Deneme {deneme}/3) [{kategori} - Voice: {el_voice_id}]: {temiz_metin[:40]}...")
                resp = requests.post(url, headers=headers, json=payload, timeout=60)
                if resp.status_code == 200:
                    res_data = resp.json()
                    audio_b64 = res_data.get("audio_base64", "")
                    if audio_b64:
                        raw_audio = base64.b64decode(audio_b64)
                        if len(raw_audio) > 1000:
                            cikti_yolu.write_bytes(raw_audio)
                            if zaman_damgasi_al:
                                align = res_data.get("alignment", {})
                                chars = align.get("characters", [])
                                starts = align.get("character_start_times_seconds", [])
                                ends = align.get("character_end_times_seconds", [])
                                all_segments = _elevenlabs_chars_to_words(chars, starts, ends)
                                if all_segments:
                                    json_yolu.write_text(
                                        json.dumps(all_segments, ensure_ascii=False, indent=2),
                                        encoding="utf-8"
                                    )
                                    log.info(f"ElevenLabs kelime zaman damgaları kaydedildi ({len(all_segments)} kelime): {json_yolu}")
                            log.info(f"ElevenLabs sesi başarıyla üretildi: {cikti_yolu} ({len(raw_audio)} bayt)")
                            elevenlabs_basarili = True
                            return cikti_yolu
                else:
                    son_el_hata = f"HTTP {resp.status_code}: {resp.text}"
                    log.warning(f"ElevenLabs API Hatası (Deneme {deneme}/3) [{resp.status_code}]: {resp.text}")
                    # Eğer yetki (401) veya kota aşımı (402) ise tekrar denemek faydasızdır, hemen fallback'e geç
                    if resp.status_code in (401, 402):
                        break
            except Exception as e:
                son_el_hata = str(e)
                log.warning(f"ElevenLabs TTS ağ/bağlantı hatası (Deneme {deneme}/3): {e}")

            if deneme < 3 and not elevenlabs_basarili:
                import time
                time.sleep(2 * deneme)

        if not elevenlabs_basarili:
            log.warning(f"🚨 ElevenLabs 3 denemede de başarılı olamadı ({son_el_hata}). Son çare olarak Fish Audio fallback devreye alınıyor...")

    if elevenlabs_basarili:
        return cikti_yolu

    # 5. Fallback Motor: Fish Audio S2.1
    if not fish_key:
        raise RuntimeError("Birincil TTS motoru başarısız oldu ve FISH_AUDIO_API_KEY bulunamadı!")

    log.info(f"🔄 Fish Audio fallback motoruna geçiliyor ({kategori})...")
    fish_voice_id = ses_id if (ses_id and not elevenlabs_key and not gemini_kullanilabilir) else get_env("FISH_AUDIO_VOICE_ID", DEFAULT_FISH_VOICE_ID)
    fish_model = "s2.1-pro-free"

    # Fish Audio S2.1 Duygu / Ulvi Ton Promptlama
    fish_metin = temiz_metin
    if ton_promptu and ton_promptu.strip():
        tag = ton_promptu.strip()
        if not (tag.startswith("[") and tag.endswith("]")):
            tag = f"[{tag}]"
        fish_metin = f"{tag} {fish_metin}"

    fish_headers = {
        "Authorization": f"Bearer {fish_key}",
        "Content-Type": "application/json",
        "model": fish_model
    }
    fish_payload = {
        "text": fish_metin,
        "reference_id": fish_voice_id,
        "format": "mp3",
        "prosody": {
            "speed": efektif_hiz
        }
    }

    if zaman_damgasi_al:
        try:
            url = "https://api.fish.audio/v1/tts/stream/with-timestamp"
            log.info(f"Fish Audio TTS (Zaman Damgalı Fallback) çağrılıyor: {fish_metin[:40]}...")
            resp = requests.post(url, headers=fish_headers, json=fish_payload, stream=True, timeout=60)
            if resp.status_code == 200:
                full_audio = bytearray()
                chunk_alignments: Dict[int, Tuple[float, list]] = {}
                for line in resp.iter_lines():
                    if not line:
                        continue
                    line_str = line.decode("utf-8")
                    if line_str.startswith("data: "):
                        try:
                            evt = json.loads(line_str[6:])
                            if "audio_base64" in evt and evt["audio_base64"]:
                                full_audio.extend(base64.b64decode(evt["audio_base64"]))
                            seq = evt.get("chunk_seq", 0)
                            offset = float(evt.get("chunk_audio_offset_sec", 0.0) or 0.0)
                            if "alignment" in evt and evt["alignment"] and "segments" in evt["alignment"]:
                                chunk_alignments[seq] = (offset, evt["alignment"]["segments"])
                        except Exception:
                            pass

                if len(full_audio) > 1000:
                    cikti_yolu.write_bytes(full_audio)
                    all_segments = []
                    for seq in sorted(chunk_alignments.keys()):
                        offset, segs = chunk_alignments[seq]
                        for seg in segs:
                            all_segments.append({
                                "text": seg.get("text", ""),
                                "start": round(float(seg.get("start", 0.0)) + offset, 3),
                                "end": round(float(seg.get("end", 0.0)) + offset, 3),
                            })
                    if all_segments:
                        json_yolu.write_text(
                            json.dumps(all_segments, ensure_ascii=False, indent=2),
                            encoding="utf-8"
                        )
                    log.info(f"Fish Audio fallback sesi üretildi: {cikti_yolu} ({len(full_audio)} bayt)")
                    return cikti_yolu
        except Exception as e:
            log.warning(f"Fish Audio zaman damgalı akış hatası: {e}")

    # Fish Audio Standart Fallback
    log.info(f"Fish Audio standart TTS çağrılıyor: {fish_metin[:40]}...")
    resp = requests.post("https://api.fish.audio/v1/tts", headers=fish_headers, json=fish_payload, timeout=60)
    if resp.status_code == 200:
        cikti_yolu.write_bytes(resp.content)
        log.info(f"Fish Audio sesi üretildi: {cikti_yolu} ({len(resp.content)} bayt)")
        return cikti_yolu
    else:
        hata = f"Tüm TTS sağlayıcıları başarısız oldu! Fish Audio ({resp.status_code}): {resp.text}"
        log.error(hata)
        raise RuntimeError(hata)


def turkce_kelime_zamanlari_getir(mp3_veya_json_yolu: Path) -> list:
    """
    Daha önce üretilen Türkçe ses dosyasının kelime bazlı zaman damgalarını döner.
    Dönen liste: [{'text': 'kelime', 'start': 0.40, 'end': 1.28}, ...]
    """
    import json
    p = Path(mp3_veya_json_yolu)
    json_path = p.with_suffix(".json")
    if json_path.exists():
        try:
            return json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning(f"Kelime zaman dosyası okunamadı: {e}")
    return []

