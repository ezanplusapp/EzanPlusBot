import datetime
import unittest
from unittest.mock import MagicMock, patch

from src.hadis_db import _hadis_etkilesim_puani, _hadis_sosyal_medya_uygun_mu
from src.kuran_db import _ayet_etkilesim_puani, _ayet_sosyal_medya_uygun_mu
from src.platformlar import threads, youtube
from src.uretim import ai
from src.uretim.multipage import build_v20_base_layout
from src.uretim.ses import dua_fonetik_ve_es_hazirla, turkce_kisaltmalari_genislet


class TestBuyumeVeRenderIyilestirmeleri(unittest.TestCase):
    def test_dua_fonetik_rabbim_noktalama_ve_egik_cizgi(self):
        ham = "Rabbim! Şeytanların kışkırtmalarından/vesveselerinden sana sığınırım. Onların yanımda bulunmalarından da sana sığınırım Rabbim."
        sonuc = turkce_kisaltmalari_genislet(dua_fonetik_ve_es_hazirla(ham))
        self.assertNotIn("Rabbim, .", sonuc)
        self.assertTrue(sonuc.endswith("Rabbim."))
        self.assertIn("kışkırtmalarından ve vesveselerinden", sonuc)

        # Devamında kelime olan nida ise virgül almalı
        ham2 = "Ey Rabbim beni bağışla."
        sonuc2 = dua_fonetik_ve_es_hazirla(ham2)
        self.assertIn("Ey Rabbim, beni", sonuc2)

    def test_v20_uzun_kelime_ve_tefekkur_tasma_korumasi(self):
        # Eğik çizgili önbellekli ham token gelse dahi 1080px genişlik dışına taşmamalı
        layout = build_v20_base_layout(
            kategori="dua",
            format_tipi="9:16",
            custom_meal="Rabbim! Şeytanların kışkırtmalarından/vesveselerinden sana sığınırım.",
            custom_tef=(
                "Bu dua, hayatımızın her anında ve sevdiklerimizin ahiret yolculuğunda "
                "Allah'ın rahmetine sığınmanın en nebevi ifadesidir. Hem dirimiz hem ölüümüz için "
                "dilediğimiz bu istikamet, imanla yaşayıp imanla ölmenin en güzel temennisidir."
            ),
        )
        for w in layout["flattened_words"]:
            self.assertGreaterEqual(w["x"], 40)
            self.assertLessEqual(w["x"] + w["w"], 1040)

    def test_youtube_kanca_basligi_ve_ses_dili(self):
        ayet_kayit = {
            "kategori": "ayet",
            "baslik": "Rahmân Sûresi • 76. Âyet",
            "caption": "Dünyanın geçici yükleri altında ezildiğinde ruhun nereye sığınmak ister?\n\n📖 Rahmân 76",
            "turkce_metin": "Yeşil yastıklara yaslanırlar.",
        }
        yt_ayet = youtube.youtube_baslik_olustur(ayet_kayit)
        self.assertIn("Rahmân 76", yt_ayet)
        self.assertIn("Dünyanın geçici yükleri", yt_ayet)
        self.assertLessEqual(len(yt_ayet) + len(" #Shorts"), 100)

        hadis_kayit = {
            "kategori": "hadis",
            "baslik": "Müslim, Fiten 126. Ayrıca bk. Ahmed İbni Hanbel, Müsned, IV, 19-21",
            "caption": "Dünyanın gürültüsü içinde kalbini korumaya çalışanlara selam olsun.\n\nHadis...",
            "turkce_metin": "Fitne anında ibadet bana hicret gibidir.",
        }
        yt_hadis = youtube.youtube_baslik_olustur(hadis_kayit)
        self.assertNotIn("Ahmed İbni Hanbel", yt_hadis)
        self.assertIn("Hadis-i Şerif", yt_hadis)

    def test_icerik_kurasyon_suzgecleri(self):
        self.assertFalse(_hadis_sosyal_medya_uygun_mu({"hadis_metni": "Yahudi ve hıristiyanlara öncelikle siz selâm vermeyin."}))
        self.assertFalse(_hadis_sosyal_medya_uygun_mu({"hadis_metni": "Allâhumme innî eûzü bike mine’l-barasi ve’l-cüzâmi"}))
        iyi_hadis = {"hadis_metni": "İnsanlara merhamet etmeyene Allah da merhamet etmez.", "kelime_sayisi": 12}
        self.assertTrue(_hadis_sosyal_medya_uygun_mu(iyi_hadis))
        self.assertGreaterEqual(_hadis_etkilesim_puani(iyi_hadis), 50)

        self.assertFalse(_ayet_sosyal_medya_uygun_mu({"meal_elmalili": "Dediler ki: Ey Mûsâ!"}))
        iyi_ayet = {"meal_elmalili": "Kalpler ancak Allah'ı anmakla huzur bulur.", "kelime_sayisi": 8}
        self.assertTrue(_ayet_sosyal_medya_uygun_mu(iyi_ayet))
        self.assertGreaterEqual(_ayet_etkilesim_puani(iyi_ayet), 45)

    def test_cuma_ozel_modu(self):
        cuma_dt = datetime.datetime(2026, 11, 27, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=3)))
        sonuc = ai.cuma_ozel_bilgisi(cuma_dt)
        self.assertIsNotNone(sonuc)
        self.assertEqual(sonuc[0], "Mübarek Cuma Günü")

        carsamba_dt = datetime.datetime(2026, 11, 25, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=3)))
        self.assertIsNone(ai.cuma_ozel_bilgisi(carsamba_dt))

    def test_threads_auth_url(self):
        with patch("src.platformlar.threads.get_env", return_value="123456789"):
            url = threads.auth_url_uret()
            self.assertIn("threads.net/oauth/authorize", url)
            self.assertIn("client_id=123456789", url)

    def test_dua_hz_hazreti_norm_ve_unique_id_kilidi(self):
        from src import dua_db
        self.assertEqual(
            dua_db._dua_baslik_norm("Hayırlı ve Bereketli Bir Menzil Talebi (Hazreti Nûh)"),
            dua_db._dua_baslik_norm("Hayırlı ve Bereketli Bir Menzil Talebi (Hz. Nûh)"),
        )
        with patch("src.dua_db.db.son_paylasilan_unique_idler", return_value=["dua_122", "dua_125"]):
            for _ in range(25):
                secilen = dua_db.gunun_duasini_sec(
                    haric_tutulanlar=["Hayırlı ve Bereketli Bir Menzil Talebi (Hazreti Nûh)"]
                )
                self.assertIsNotNone(secilen)
                self.assertNotIn(secilen["id"], (122, 125))
                self.assertLessEqual(len(secilen["turkce_anlam"].split()), 28)

    def test_cuma_caption_tek_newline_ilk_satira_tasmaz(self):
        tek_nl_caption = (
            "Gece başını yastığa koyduğunda kalbini ferahlatan o Nebevî niyaz...\n"
            "Allah'ım! Senden hidayet ve iffet isterim.\n"
            "#ezanplus #dua #huzur #şifa #tefekkür"
        )
        cuma_dt = datetime.datetime(2026, 12, 4, 12, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=3)))
        with patch("src.uretim.ai.cuma_ozel_bilgisi", return_value=ai.cuma_ozel_bilgisi(cuma_dt)):
            zengin_cap, etiketler = ai._cuma_caption_zenginlestir(tek_nl_caption, ["ezanplus", "dua"])
        satirlar = [s.strip() for s in zengin_cap.splitlines() if s.strip()]
        self.assertTrue(satirlar[0].startswith("Gece başını yastığa"))
        self.assertNotIn("Cumamız mübarek", satirlar[0])
        self.assertIn("Cumamız mübarek", zengin_cap)
        self.assertTrue(satirlar[-1].startswith("#"))
        self.assertIn("hayırlıcumalar", etiketler)

    def test_17sn_tavan_ve_ceza_cenaze_filtresi(self):
        uzun_hadis = {"hadis_metni": " ".join(["merhamet"] * 32), "kelime_sayisi": 32}
        cenaze_hadis = {"hadis_metni": "Ölüyü yıkadığınız zaman...", "kaynak_ref": "Buhârî, Cenâiz 85", "kelime_sayisi": 14}
        tehdit_hadis = {"hadis_metni": "Kim böyle yaparsa cennetin kokusunu bile duyamaz.", "kelime_sayisi": 10}
        self.assertFalse(_hadis_sosyal_medya_uygun_mu(uzun_hadis))
        self.assertFalse(_hadis_sosyal_medya_uygun_mu(cenaze_hadis))
        self.assertFalse(_hadis_sosyal_medya_uygun_mu(tehdit_hadis))

        self.assertFalse(_ayet_sosyal_medya_uygun_mu({"meal_elmalili": "(Onlar) orada ebedî kalırlar."}))
        self.assertFalse(_ayet_sosyal_medya_uygun_mu({"meal_elmalili": "Bunun üzerine biz de onları suda boğduk."}))
        self.assertFalse(_ayet_sosyal_medya_uygun_mu({"meal_elmalili": "Ey kitap ehli! Niçin hakkı batılla karıştırıyorsunuz?"}))
        self.assertFalse(_ayet_sosyal_medya_uygun_mu({"meal_elmalili": "Onlar için elem verici büyük bir azab vardır."}))

    def test_youtube_publish_at_private_isinma(self):
        from pathlib import Path
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
            mock_yt_client = MagicMock()
            mock_insert = MagicMock()
            mock_insert.execute.return_value = {"id": "yt_sched_777"}
            mock_yt_client.videos.return_value.insert.return_value = mock_insert

            with patch.object(youtube, "yetki_al", return_value=MagicMock()), \
                 patch.object(youtube, "build", return_value=mock_yt_client), \
                 patch.object(youtube, "MediaFileUpload", return_value=MagicMock()):
                res = youtube.youtube_shorts_yukle(
                    video_yolu=Path(tmp.name),
                    baslik="Gözlerini yeni bir sabaha açtığında | İnşirah 5",
                    aciklama="Açıklama #ezanplus",
                    kategori="ayet",
                    planli_yayin_dakika=90,
                )

            self.assertEqual(res["video_id"], "yt_sched_777")
            self.assertIn("publish_at", res)
            cagri_govde = mock_yt_client.videos.return_value.insert.call_args[1]["body"]
            self.assertEqual(cagri_govde["status"]["privacyStatus"], "private")
            self.assertRegex(cagri_govde["status"]["publishAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_kelime_sadece_story_ve_tiktok_duraklatildi(self):
        from pathlib import Path
        from src import db
        from src.platformlar import meta, r2, tiktok
        from src.telegram import bot as telegram_bot, yonetici

        g45 = str(Path(__file__).resolve().parent / "test_g45.png")
        g916 = str(Path(__file__).resolve().parent / "test_g916.png")
        pid = db.paylasim_ekle(
            kategori="kelime",
            format_tipi="post_4_5",
            turkce_metin="Sekînet kalbe inen huzurdur.",
            baslik="Kur'an Sözlüğü • Sekînet",
            kaynak="Fetih Sûresi • 4. Âyet",
            durum="onaylandi",
            gorsel_yollari=[g45, g916],
        )
        try:
            with patch.object(meta, "instagram_gorsel_paylas") as m_ig_feed, \
                 patch.object(meta, "instagram_story_paylas", return_value={"id": "story_only_1"}) as m_story, \
                 patch.object(meta, "facebook_post_paylas") as m_fb, \
                 patch.object(threads, "threads_zincir_paylas") as m_th, \
                 patch.object(tiktok, "tiktok_foto_yukle") as m_tt, \
                 patch.object(r2, "r2_hazir_mi", return_value=False):
                sonuclar = yonetici.yayinla_hepsi(pid, oncesinde_onayla=False, kanallar=None)

            m_story.assert_called_once_with(g916, is_video=False)
            m_ig_feed.assert_not_called()
            m_fb.assert_not_called()
            m_th.assert_not_called()
            m_tt.assert_not_called()
            self.assertEqual(sonuclar.get("instagram_story"), "story_only_1")

            rapor = telegram_bot.yayin_raporu_metni_kur(db.paylasim_getir(pid), sonuclar)
            self.assertIn("KUR'AN SÖZLÜĞÜ YAYINLANDI", rapor)
            self.assertNotIn("KISMİ BAŞARI", rapor)
        finally:
            with db.baglanti_al() as con:
                con.execute("DELETE FROM paylasimlar WHERE id = ?", (pid,))


if __name__ == "__main__":
    unittest.main()
