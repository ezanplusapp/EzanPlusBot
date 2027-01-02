"""
hatim_16_9.py — Ezan Plus 16:9 (1920x1080) 30 Cüz Kur'an-ı Kerim Hatim Video Motoru

Onaylanan V3 16:9 Ezan Plus Uygulama Tasarımı (%0 Yeşil):
- Mushaf Kremi (#FCF9F4), Yakut Kırmızısı (#B8252B / #C82D33), Koyu Mürekkep (#182230), Şampanya Altın (#C5953A)
- Kelime kelime senkronize 3 durumlu karaoke (Arapça RTL + Latin okunuş LTR)
- Ekran içi + YouTube açıklama uyumlu 6-7 bölümlü dakika çizelgesi (YouTube Chapters)
- Uzun âyetler için (Bakara 102: 74 kelime, Bakara 282: 128 kelime) akıllı Secavend/nefes bazlı
  çok sayfalı bölme + 0.45 sn sinematik crossfade
- Onaylanan Final Master V2 (1280x720) 30 adımlı seri ilerleme çubuklu YouTube kapak üretici
"""

from __future__ import annotations

import json
import logging
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .. import kuran_db
from ..ayar import KOK_DIZIN
from .kart import (
    FONT_BASLIK,
    FONT_GOVDE,
    FONT_UI,
    arapca_hazirla,
    create_paper_background,
    font_al,
    parse_markdown_bold,
    rozet_ciz,
    wrap_mixed_tokens,
    yuvarlak_kose_ciz,
)
from .video import (
    CIKTI_DIZINI,
    FONT_ARAPCA_BOLD,
    FONT_ARAPCA_NORMAL,
    IKONLAR,
    _meal_parcala,
    _play_store_vektor_ciz,
    akilli_sayfa_araliklari,
    arapca_kelimeleri_ayristir,
    kelime_zamanlarini_hizala,
    latin_okunus_temizle,
    turkce_okunus_hizala,
)

log = logging.getLogger(__name__)

W16, H16 = 1920, 1080
FPS_HATIM = 24  # 52 dk tam cüz için akıcı ve yüksek verimli yayın standardı

# Ezan Plus Resmi Uygulama Renk Sistemi (%0 Yeşil)
APP_BG_TOP = (252, 249, 244)
APP_BG_OUT = (242, 236, 225)
APP_CARD = "#FFFDF9"
APP_BORDER = "#EAE3D5"
APP_CRIMSON = "#B8252B"
APP_CRIMSON_BRIGHT = "#C82D33"
APP_CRIMSON_DEEP = "#8F161C"
APP_CRIMSON_SOFT = "#FCEEEB"
APP_GOLD = "#C5953A"
APP_INK = "#182230"
APP_SLATE = "#57534E"
APP_MUTED = "#94A3B8"

ZAMANLAR_DIZINI = KOK_DIZIN / "data" / "zamanlar"


# ==============================================================================
# YARDIMCI VEKTÖR & GÖLGE ÇİZİCİLER (SIFIR TOFU GARANTİSİ)
# ==============================================================================
def draw_vector_check(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, color: str, width: int = 3):
    r = size * 0.5
    p1 = (cx - r * 0.75, cy + r * 0.05)
    p2 = (cx - r * 0.18, cy + r * 0.62)
    p3 = (cx + r * 0.82, cy - r * 0.55)
    draw.line([p1, p2, p3], fill=color, width=width, joint="curve")


def draw_vector_play(draw: ImageDraw.ImageDraw, cx: float, cy: float, size: float, color: str):
    r = size * 0.5
    pts = [
        (cx - r * 0.55, cy - r * 0.72),
        (cx - r * 0.55, cy + r * 0.72),
        (cx + r * 0.78, cy),
    ]
    draw.polygon(pts, fill=color)


def add_soft_shadow(
    base: Image.Image,
    box: Tuple[int, int, int, int],
    radius: int,
    blur: int = 22,
    offset_y: int = 8,
    color: Tuple[int, int, int, int] = (28, 22, 18, 28),
):
    x1, y1, x2, y2 = box
    pad = blur * 3
    sw = max(1, (x2 - x1) + pad * 2)
    sh = max(1, (y2 - y1) + pad * 2)
    sh_im = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ImageDraw.Draw(sh_im).rounded_rectangle([pad, pad, pad + (x2 - x1), pad + (y2 - y1)], radius=radius, fill=color)
    sh_im = sh_im.filter(ImageFilter.GaussianBlur(blur))
    base.paste(sh_im, (x1 - pad, y1 - pad + offset_y), sh_im)


def _nida_birlestir(raw_tr: List[str], ar_words: List[str]) -> List[str]:
    """
    Medine Uthmani hattında tek kelime yazılan nidâ (يَـٰٓأَيُّهَا، يَـٰبَنِىٓ، يَـٰمُوسَىٰ، يَـٰٓـَٔادَمُ)
    lafızları tr.transliteration'da 'yâ' + sonraki kelime olarak ikiye bölünür.
    1:1 Arapça-Latin karaoke kaymasını önlemek için bu çiftleri tek slotta birleştirir.
    """
    flat_cnt = sum(len([p for p in t.split("-") if p]) for t in raw_tr)
    if flat_cnt <= len(ar_words):
        return raw_tr
    excess = flat_cnt - len(ar_words)
    out: List[str] = []
    i = 0
    while i < len(raw_tr):
        cur = raw_tr[i]
        if excess > 0 and cur.lower() in ("yâ", "veyâ", "feyâ") and i + 1 < len(raw_tr):
            nxt = raw_tr[i + 1]
            if "-" in nxt:
                first_part, rest = nxt.split("-", 1)
                out.append(f"{cur} {first_part}")
                if rest:
                    out.append(rest)
            else:
                out.append(f"{cur} {nxt}")
            excess -= 1
            i += 2
            continue
        out.append(cur)
        i += 1
    return out


def hatim_okunus_guzellestir(tr_kelimeler: List[str]) -> List[str]:
    """tr.transliteration içindeki vasl başlangıçlarını halkın rahat okuyacağı 1:1 forma kavuşturur."""
    out: List[str] = []
    for w in tr_kelimeler:
        s = w.strip().rstrip(".")
        if s.lower().startswith("llâh"):
            s = "allâh" + s[4:]
        elif len(s) >= 3 and s[0] == "l" and s[1] not in "aeiouâîû":
            s = f"el-{s[1:]}"
        elif len(s) >= 4 and s[0] == s[1] and s[0] in "tsdrznsşl":
            s = f"e{s[0]}-{s[1:]}"
        elif s.startswith("vel") and len(s) >= 5 and s[3] not in "aeiouâîû-":
            s = f"vel-{s[3:]}"
        elif s.startswith("lil") and len(s) >= 6 and s[3] not in "aeiouâîû-":
            s = f"lil-{s[3:]}"
        elif s == "veiz":
            s = "ve iz"
        elif s.startswith("ve") and len(s) >= 5 and s[2:] in ("iz", "mâ", "lâ", "in", "ismâ'îl", "ismâ'île", "ishâka", "ya'kûbe", "'îsâ"):
            s = f"ve {s[2:]}"
        out.append(s)
    return out


def _fmt_mmss(sec: float) -> str:
    sec_i = max(0, int(round(sec)))
    return f"{sec_i // 60:02d}:{sec_i % 60:02d}"


# ==============================================================================
# CÜZ ZAMANLAMA & BÖLÜM (YOUTUBE CHAPTERS) HESAPLAYICI
# ==============================================================================
_SURE_ZAMAN_CACHE: Dict[int, Dict[str, Any]] = {}


def _sure_zaman_yukle(sure_no: int) -> Dict[str, Any]:
    if sure_no in _SURE_ZAMAN_CACHE:
        return _SURE_ZAMAN_CACHE[sure_no]
    p = ZAMANLAR_DIZINI / f"sure_{sure_no}.json"
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    af = raw["audio_files"][0] if "audio_files" in raw else raw.get("audio_file", {})
    vt_map = {v["verse_key"]: v for v in af.get("verse_timings", [])}
    veri = {"audio_url": af.get("audio_url", ""), "verses": vt_map}
    _SURE_ZAMAN_CACHE[sure_no] = veri
    return veri


def _mp3_sure_ms_getir(sure_no: int) -> Optional[float]:
    """Yerel önbellekteki sûre MP3 dosyasının gerçek süresini milisaniye cinsinden döner."""
    p = HATIM_SES_CACHE / f"sure_{sure_no}.mp3"
    if not p.exists():
        return None
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    r = subprocess.run([ff, "-i", str(p)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
    if not m:
        return None
    return (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) * 1000.0


def cuz_zaman_cizelgesi_kur(cuz_no: int) -> Tuple[List[Dict[str, Any]], float]:
    """
    Verilen cüzün tüm âyetlerini (1..30) yerel sure_*.json milisaniye damgalarıyla birleştirir.
    QuranCDN kaynaklı bozuk timestamp_to / ardışık âyet boşluklarını (örn. 14:17, 60:11-12)
    ve sûre sonu MP3 taşmalarını (örn. 14:52) otomatik onararak kesintisiz 0.0 ms senkron sağlar.
    """
    ayetler = kuran_db.cuz_ayetleri_getir(cuz_no)
    if not ayetler:
        raise ValueError(f"Cüz {cuz_no} için âyet bulunamadı.")

    # Her âyetin ham zaman bilgisini çek ve aynı sûre içindeki bozuk sınırları onar
    ham_kayitlar: List[Dict[str, Any]] = []
    mp3_dur_cache: Dict[int, Optional[float]] = {}
    for a in ayetler:
        s_no, a_no = int(a["sure_no"]), int(a["ayet_no"])
        sz = _sure_zaman_yukle(s_no)
        v_info = sz.get("verses", {}).get(f"{s_no}:{a_no}", {})
        t_from_ms = float(v_info.get("timestamp_from", 0.0))
        t_to_ms = float(v_info.get("timestamp_to", t_from_ms + 5000.0))
        valid_segs = [sg for sg in v_info.get("segments", []) if len(sg) >= 3]
        ham_kayitlar.append({
            "ayet": a,
            "s_no": s_no,
            "a_no": a_no,
            "t_from_ms": t_from_ms,
            "t_to_ms": t_to_ms,
            "valid_segs": valid_segs,
        })

    # Aynı sûre içi ardışık âyet sınırlarını kesintisiz kilitli hâle getir (0.0 ms boşluk/çakışma!)
    for i, item in enumerate(ham_kayitlar):
        s_no = item["s_no"]
        if i > 0 and ham_kayitlar[i - 1]["s_no"] == s_no:
            # Önceki âyetin bitişinden kopukluk veya geri taşma varsa sürekli akışa hizala
            prev_to = ham_kayitlar[i - 1]["t_to_ms"]
            if item["t_from_ms"] < prev_to:
                item["t_from_ms"] = prev_to
        if i + 1 < len(ham_kayitlar) and ham_kayitlar[i + 1]["s_no"] == s_no:
            nxt_from = ham_kayitlar[i + 1]["t_from_ms"]
            if nxt_from > item["t_from_ms"] + 250.0:
                item["t_to_ms"] = nxt_from
        else:
            # Sûrenin cüzdeki son âyeti: yerel MP3 önbelleği varsa gerçek dosya sonunu aşma
            if s_no not in mp3_dur_cache:
                mp3_dur_cache[s_no] = _mp3_sure_ms_getir(s_no)
            real_ms = mp3_dur_cache[s_no]
            if real_ms is not None and item["t_to_ms"] > real_ms:
                item["t_to_ms"] = max(item["t_from_ms"] + 500.0, real_ms)

    cizelge: List[Dict[str, Any]] = []
    cum_s = 0.0
    for idx, item in enumerate(ham_kayitlar, start=1):
        a = item["ayet"]
        t_from_ms = item["t_from_ms"]
        t_to_ms = item["t_to_ms"]
        valid_segs = item["valid_segs"]
        dur_s = max(0.5, (t_to_ms - t_from_ms) / 1000.0)

        rel_segs: List[Tuple[int, float, float]] = []
        base_ms = float(valid_segs[0][1]) if valid_segs else t_from_ms
        lead_offset_s = max(0.0, (base_ms - t_from_ms) / 1000.0)
        for sg in valid_segs:
            w_i = int(sg[0])
            s_s = max(0.0, min(dur_s - 0.05, (float(sg[1]) - t_from_ms) / 1000.0))
            e_s = max(s_s + 0.05, min(dur_s, (float(sg[2]) - t_from_ms) / 1000.0))
            rel_segs.append((w_i, round(s_s, 3), round(e_s, 3)))

        cizelge.append({
            **a,
            "cuz_sira": idx,
            "cuz_toplam": len(ayetler),
            "global_start": round(cum_s, 3),
            "global_end": round(cum_s + dur_s, 3),
            "duration": round(dur_s, 3),
            "audio_start_ms": t_from_ms,
            "audio_end_ms": t_to_ms,
            "lead_offset_s": round(lead_offset_s, 3),
            "raw_segments": rel_segs,
        })
        cum_s += dur_s

    return cizelge, round(cum_s, 3)


def cuz_bolumlerini_hesapla(cuz_no: int, cizelge: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """
    Herhangi bir cüz (1..30) için hem alt ekrana hem YouTube açıklamasına (Chapters) 1:1 uyan
    6-7 dengeli bölüm üretir. 1. Cüz için özel konulu Hizb bölümleri kullanılır; diğer cüzlerde
    sûre/süre dengesine göre otomatik 6-7 bölüm oluşturulur.
    """
    if cizelge is None:
        cizelge, _ = cuz_zaman_cizelgesi_kur(cuz_no)
    if not cizelge:
        return []

    toplam_sn = cizelge[-1]["global_end"]

    if cuz_no == 1:
        # 1. Cüz küratörlü 7 bölüm (gerçek milisaniye sınırlarıyla dinamik eşleştirilir)
        spec = [
            ((1, 1), (1, 7), "Fâtiha 1–7", "Fâtiha Sûresi"),
            ((2, 1), (2, 25), "Bakara 1–25", "Müttakiler & İman (1. Hizb)"),
            ((2, 26), (2, 59), "Bakara 26–59", "Hz. Âdem & İlahi Nimetler"),
            ((2, 60), (2, 74), "Bakara 60–74", "Hz. Mûsâ Kıssası & İbretler"),
            ((2, 75), (2, 103), "Bakara 75–103", "2. Hizb & İmtihan Bilinci"),
            ((2, 104), (2, 123), "Bakara 104–123", "Tevhid & İstikamet"),
            ((2, 124), (2, 141), "Bakara 124–141", "Hz. İbrahim & Kâbe Duası"),
        ]
        lookup = {(int(x["sure_no"]), int(x["ayet_no"])): x for x in cizelge}
        bolumler = []
        for s_key, e_key, kod, tam_ad in spec:
            if s_key in lookup and e_key in lookup:
                bas = lookup[s_key]["global_start"]
                bit = lookup[e_key]["global_end"]
                bolumler.append({
                    "kod": kod,
                    "tam_ad": tam_ad,
                    "bas": bas,
                    "bit": bit,
                    "aralik": f"{_fmt_mmss(bas)}–{_fmt_mmss(bit)}",
                })
        return bolumler

    # Genel 2..30. Cüz otomatik 6-7 bölüm bölücü (37 sûreli 30. Cüz dahil taşma yapmaz!)
    hedef_bolum = 7 if toplam_sn >= 2400 else 6
    hedef_sure = toplam_sn / hedef_bolum
    bolumler = []
    cur_start_idx = 0
    for b_i in range(hedef_bolum):
        if cur_start_idx >= len(cizelge):
            break
        if b_i == hedef_bolum - 1:
            end_idx = len(cizelge) - 1
        else:
            hedef_t = (b_i + 1) * hedef_sure
            end_idx = cur_start_idx
            for j in range(cur_start_idx, len(cizelge) - (hedef_bolum - 1 - b_i)):
                end_idx = j
                if cizelge[j]["global_end"] >= hedef_t:
                    break
        ilk = cizelge[cur_start_idx]
        son = cizelge[end_idx]
        bas = ilk["global_start"]
        bit = son["global_end"]
        if ilk["sure_no"] == son["sure_no"]:
            kod = f"{ilk['sure_adi_tr']} {ilk['ayet_no']}–{son['ayet_no']}"
            tam_ad = f"{ilk['sure_adi_tr']} Sûresi ({ilk['ayet_no']}–{son['ayet_no']})"
        else:
            kod = f"{ilk['sure_adi_tr']}–{son['sure_adi_tr']}"
            tam_ad = f"{ilk['sure_adi_tr']} – {son['sure_adi_tr']} Sûreleri"
        bolumler.append({
            "kod": kod,
            "tam_ad": tam_ad,
            "bas": bas,
            "bit": bit,
            "aralik": f"{_fmt_mmss(bas)}–{_fmt_mmss(bit)}",
        })
        cur_start_idx = end_idx + 1
    return bolumler


def cuz_sure_ozeti(cizelge: List[Dict[str, Any]]) -> str:
    """Cüz içindeki sûre aralığını okunaklı metne çevirir (örn. 'Fâtiha (1–7) • Bakara (1–141)')."""
    gruplar: List[Tuple[str, int, int]] = []
    for a in cizelge:
        s_adi = a["sure_adi_tr"]
        a_no = int(a["ayet_no"])
        if gruplar and gruplar[-1][0] == s_adi:
            gruplar[-1] = (s_adi, gruplar[-1][1], a_no)
        else:
            gruplar.append((s_adi, a_no, a_no))
    if len(gruplar) <= 2:
        return "  •  ".join(f"{s} ({b}–{e})" for s, b, e in gruplar)
    return f"{gruplar[0][0]} – {gruplar[-1][0]} Sûreleri ({len(gruplar)} Sûre)"


_CUZ_MANEVI_OZETLER: Dict[int, str] = {
    1: (
        "1. Cüz; Fâtiha Sûresi ve Bakara Sûresi'nin ilk 141 âyetinden oluşur. Bu bölümde müttakîlerin "
        "özellikleri, Hz. Âdem'in yaratılışı, İsrâiloğulları ve Hz. Mûsâ kıssaları ile Hz. İbrahim ve "
        "Hz. İsmail'in Kâbe'yi inşa ederken ettikleri dua yer alır."
    ),
    2: (
        "2. Cüz; Bakara Sûresi'nin 142 ile 252. âyetleri arasını kapsar. Bu bölümde kıblenin Mescid-i Harâm'a "
        "çevrilmesi, sabır ve şükür bilinci, Ramazan orucu ve hac ibadeti, infak ahlâkı, aile hukuku ile "
        "Tâlût ve Câlût kıssası yer alır."
    ),
    3: (
        "3. Cüz; Bakara Sûresi'nin 253–286. âyetleri ile Âl-i İmrân Sûresi'nin ilk 92 âyetinden oluşur. "
        "Bu bölümde Âyetel Kürsî, infak adabı, borçlanma hükümleri, Âmenerrasûlü duası ile Hz. Meryem, "
        "Hz. Zekeriyyâ ve Hz. Îsâ kıssaları yer alır."
    ),
    4: (
        "4. Cüz; Âl-i İmrân Sûresi'nin 93–200. âyetleri ile Nisâ Sûresi'nin ilk 23 âyetinden oluşur. "
        "Bu bölümde iyilik ve birlik çağrısı, Uhud kıssasından ibretler, tefekkür âyetleri ile "
        "aile, yetim hakkı ve miras hükümleri yer alır."
    ),
    5: (
        "5. Cüz; Nisâ Sûresi'nin 24 ile 147. âyetleri arasını kapsar. Bu bölümde aile ve nikâh ahlâkı, "
        "emaneti ehline verme ve adaletle hükmetme emri, namazın vakitli edası, hicret ve sabır ile "
        "samimi iman üzerine âyetler yer alır."
    ),
    6: (
        "6. Cüz; Nisâ Sûresi'nin 148–176. âyetleri ile Mâide Sûresi'nin ilk 81 âyetinden oluşur. "
        "Bu bölümde ahde vefa, abdest ve teyemmüm hükümleri, iyilik ve takvada yardımlaşma, "
        "Hz. Âdem'in iki oğlunun kıssası ve adaletle şahitlik emri yer alır."
    ),
    7: (
        "7. Cüz; Mâide Sûresi'nin 82–120. âyetleri ile En'âm Sûresi'nin ilk 110 âyetinden oluşur. "
        "Bu bölümde Hz. Îsâ'ya indirilen sofra (Mâide) kıssası, helâl ve haram sınırları, "
        "kâinattaki tevhid delilleri ile Hz. İbrahim'in hakikati arayışı yer alır."
    ),
    8: (
        "8. Cüz; En'âm Sûresi'nin 111–165. âyetleri ile A'râf Sûresi'nin ilk 87 âyetinden oluşur. "
        "Bu bölümde dosdoğru yolun temel ilkeleri, Hz. Âdem'in yaratılışı ve vesveseye karşı uyarılar ile "
        "Hz. Nûh, Hz. Hûd, Hz. Sâlih, Hz. Lût ve Hz. Şuayb kıssaları yer alır."
    ),
    9: (
        "9. Cüz; A'râf Sûresi'nin 88–206. âyetleri ile Enfâl Sûresi'nin ilk 40 âyetinden oluşur. "
        "Bu bölümde Hz. Mûsâ ile Firavun kıssası, Tûr Dağı'nda mîkât, Elest bezmi (kâlû belâ), "
        "Kur'an okunurken sessizce dinleme emri ile Bedir zaferinin hikmetleri yer alır."
    ),
    10: (
        "10. Cüz; Enfâl Sûresi'nin 41–75. âyetleri ile Tevbe Sûresi'nin ilk 92 âyetinden oluşur. "
        "Bu bölümde sabır ve sebat bilinci, müminlerin kardeşliği, mescitlerin imarı, Sevr Mağarası'nda "
        "tevekkül, zekât ahlâkı ile samimi tövbe üzerine âyetler yer alır."
    ),
    11: (
        "11. Cüz; Tevbe Sûresi'nin 93–129. âyetleri, Yûnus Sûresi'nin tamamı ve Hûd Sûresi'nin ilk "
        "5 âyetinden oluşur. Bu bölümde sadıklarla beraber olma emri, Kur'an'ın gönüllere şifa oluşu, "
        "Hz. Nûh, Hz. Mûsâ ve Hz. Yûnus kıssaları ile tevhid ve tevekkül çağrısı yer alır."
    ),
    12: (
        "12. Cüz; Hûd Sûresi'nin 6–123. âyetleri ile Yûsuf Sûresi'nin ilk 52 âyetinden oluşur. "
        "Bu bölümde Hz. Nûh'un gemisi ve tufan, Hz. Hûd, Hz. Sâlih, Hz. İbrahim ve Hz. Şuayb kıssaları, "
        "istikamet emri ile Hz. Yûsuf kıssasının başlangıcı yer alır."
    ),
    13: (
        "13. Cüz; Yûsuf Sûresi'nin 53–111. âyetleri ile Ra'd ve İbrâhîm sûrelerinin tamamından oluşur. "
        "Bu bölümde Hz. Yûsuf'un sabır ve affediciliği, kalplerin Allah'ı anmakla huzur bulacağı müjdesi, "
        "şükür bilinci ile Hz. İbrahim'in nesli ve Mekke için ettiği dualar yer alır."
    ),
    14: (
        "14. Cüz; Hicr ve Nahl sûrelerinin tamamından oluşur. Bu bölümde Kur'an'ın ilahî muhafaza "
        "altında olduğu müjdesi, tabiatta Allah'ın sayısız nimetleri, arının hikmeti, adalet ve ihsan "
        "emri ile hikmetli davet ilkeleri yer alır."
    ),
    30: (
        "30. Cüz (Amme Cüzü), Nebe Sûresi'nden Nâs Sûresi'ne kadar 37 sûreyi kapsar. Diriliş, "
        "hesap günü, tevhid ve şükür üzerine kısa ve öz sûrelerden oluşur."
    ),
}


def youtube_aciklama_olustur(cuz_no: int, bolumler: List[Dict[str, Any]], cizelge: List[Dict[str, Any]]) -> str:
    """YouTube 16:9 Hatim videosu için sade, samimi, emojisiz ve tıklanabilir Chapters içeren açıklama üretir."""
    sure_ozet = cuz_sure_ozeti(cizelge)
    toplam_dk = max(1, int(round(cizelge[-1]["global_end"] / 60.0)))
    ayet_sayisi = len(cizelge)
    bolum_satirlari = "\n".join(f"{_fmt_mmss(b['bas'])} {b['kod']} - {b['tam_ad']}" for b in bolumler)
    manevi_ozet = _CUZ_MANEVI_OZETLER.get(
        cuz_no,
        f"{cuz_no}. Cüz; {sure_ozet} ({ayet_sayisi} âyet) bölümünden oluşur.",
    )
    sonraki_not = (
        f"Serinin devamı olan {cuz_no + 1}. Cüz'ü kaçırmamak için kanala abone olabilirsiniz."
        if cuz_no < 30
        else "30. Cüz ile hatim serisi tamamlandı. Allah kabul etsin."
    )
    return (
        f"Kur'an-ı Kerim {cuz_no}. Cüz - Kelime Takipli, Okunuşlu ve Elmalılı Hamdi Yazır Mealli ({toplam_dk} dk)\n\n"
        f"{manevi_ozet}\n\n"
        f"Okuma sırasında her kelime Şeyh Mişari Râşid el-Afâsî'nin tilavetiyle eş zamanlı olarak işaretlenir. "
        f"Arapça Medine hattı, Türkçe okunuş ve Elmalılı Hamdi Yazır meali aynı ekranda birlikte ilerler.\n\n"
        f"Cüz Bilgileri:\n"
        f"- Cüz: {cuz_no} / 30 ({ayet_sayisi} Âyet, {toplam_dk} dakika)\n"
        f"- Sûreler: {sure_ozet}\n"
        f"- Kâri: Şeyh Mişari Râşid el-Afâsî (Hafs Rivayeti)\n"
        f"- Meal: Elmalılı Hamdi Yazır\n\n"
        f"Bölümler:\n"
        f"{bolum_satirlari}\n\n"
        f"Kaldığınız âyeti veya notlarınızı yorumlarda paylaşabilirsiniz. {sonraki_not}\n\n"
        f"Ezan Plus uygulamasını ücretsiz indirin:\n"
        f"Web: https://ezanplus.app\n"
        f"App Store: https://apps.apple.com/us/app/ezan-plus-namaz-kuran/id6769426030\n"
        f"Google Play: https://play.google.com/store/apps/details?id=com.ozbornstudio.ezanplus\n\n"
        f"#ezanplus #kuranıkerim #hatim #{cuz_no}cüz #mişariraşid #kuranmeali"
    )


# ==============================================================================
# 16:9 ÇOK SAYFALI MİZANPAJ & SIFIR ÇAKIŞMA MOTORU
# ==============================================================================
def sayfa_sayisi_belirle_16_9(ar_kelimeler: List[str], meal_metin: str) -> int:
    """1920x1080 geniş sahnede uzun âyetleri (örn. Bakara 102, Bakara 282) taşma olmadan sayfalara böler."""
    n = len(ar_kelimeler)
    meal_temiz = re.sub(r"\*\*|[“”\"']", "", meal_metin or "").strip()
    m_len = len(meal_temiz)
    if n <= 16 and m_len <= 235:
        return 1
    p_ar = math.ceil(n / 15)
    p_meal = math.ceil(m_len / 225)
    return max(2, p_ar, p_meal)


def _ar_satirlara_bol_16_9(draw: ImageDraw.ImageDraw, ar_words: List[str], pt_ar: int, max_w: int, scale: int = 1) -> List[List[int]]:
    if not ar_words:
        return []
    font_n = font_al(FONT_ARAPCA_NORMAL, pt_ar)
    font_b = font_al(FONT_ARAPCA_BOLD, pt_ar)
    widths = []
    for w in ar_words:
        gw = arapca_hazirla(w)
        bn = draw.textbbox((0, 0), gw, font=font_n)
        bb = draw.textbbox((0, 0), gw, font=font_b)
        widths.append(max(bn[2] - bn[0], bb[2] - bb[0]))

    n = len(ar_words)
    if n == 1:
        return [[0]]
    gap_min = 24 * scale
    if sum(widths) + (n - 1) * gap_min <= max_w:
        return [list(range(n))]

    # 2 satır dengeli bölme
    best_split = None
    best_diff = 10**9
    for sp in range(1, n):
        w0 = sum(widths[:sp]) + max(0, sp - 1) * gap_min
        w1 = sum(widths[sp:]) + max(0, n - sp - 1) * gap_min
        if w0 <= max_w and w1 <= max_w:
            d = abs(w0 - w1)
            if d < best_diff:
                best_diff = d
                best_split = [list(range(sp)), list(range(sp, n))]
    if best_split:
        return best_split

    # 3 satır greedy
    lines: List[List[int]] = []
    cur: List[int] = []
    cur_w = 0
    for idx, ww in enumerate(widths):
        need = ww + (gap_min if cur else 0)
        if cur_w + need <= max_w:
            cur.append(idx)
            cur_w += need
        else:
            if cur:
                lines.append(cur)
            cur = [idx]
            cur_w = ww
    if cur:
        lines.append(cur)
    return lines


def _statik_cerceve_ciz(cuz_no: int, scale: int = 1) -> Image.Image:
    """Tüm karelerde sabit kalan arka plan, üst kurumsal başlık ve ana Mushaf kart iskeleti (1080p veya Doğal 4K)."""
    s = max(1, int(scale))
    W, H = W16 * s, H16 * s
    im = create_paper_background(W, H, APP_BG_TOP, APP_BG_OUT).convert("RGBA")
    draw = ImageDraw.Draw(im)

    header_cy = 60 * s
    logo_yolu = IKONLAR / "logo.png"
    logo_sz = 54 * s
    left_x = 72 * s
    if logo_yolu.exists():
        add_soft_shadow(im, (left_x, header_cy - logo_sz // 2, left_x + logo_sz, header_cy + logo_sz // 2), radius=15 * s, blur=10 * s, offset_y=4 * s, color=(155, 27, 27, 45))
        logo = Image.open(logo_yolu).convert("RGBA").resize((logo_sz, logo_sz), Image.Resampling.LANCZOS)
        mask = Image.new("L", (logo_sz, logo_sz), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, logo_sz, logo_sz], radius=15 * s, fill=255)
        im.paste(logo, (left_x, header_cy - logo_sz // 2), mask)
        draw = ImageDraw.Draw(im)

    draw.text((left_x + logo_sz + 16 * s, header_cy - 25 * s), "Ezan Plus", font=font_al(FONT_GOVDE, 36 * s, agirlik=700), fill=APP_INK)
    draw.text((left_x + logo_sz + 18 * s, header_cy + 13 * s), "30 GÜNDE KUR'AN-I KERİM HATMİ", font=font_al(FONT_UI, 13 * s, agirlik=800), fill=APP_CRIMSON)

    crown_txt = f"{cuz_no}. CÜZ   •   KELİME TAKİPLİ HATİM SERİSİ"
    f_crown = font_al(FONT_UI, 19 * s, agirlik=800)
    cb = draw.textbbox((0, 0), crown_txt, font=f_crown)
    cw, ch = cb[2] - cb[0], cb[3] - cb[1]
    cpad_x, cpad_y = 30 * s, 12 * s
    cx1 = (W - (cw + 2 * cpad_x)) // 2
    cy1 = header_cy - (ch + 2 * cpad_y) // 2
    cx2, cy2 = cx1 + cw + 2 * cpad_x, cy1 + ch + 2 * cpad_y
    add_soft_shadow(im, (cx1, cy1, cx2, cy2), radius=24 * s, blur=10 * s, offset_y=3 * s, color=(155, 27, 27, 35))
    draw = ImageDraw.Draw(im)
    yuvarlak_kose_ciz(draw, (cx1, cy1, cx2, cy2), radius=24 * s, dolgu=APP_CRIMSON, kenarlik="#D8A95B", kenarlik_kalinlik=2 * s)
    draw.ellipse([cx1 + 14 * s, header_cy - 3 * s, cx1 + 20 * s, header_cy + 3 * s], fill="#F6DEA6")
    draw.ellipse([cx2 - 20 * s, header_cy - 3 * s, cx2 - 14 * s, header_cy + 3 * s], fill="#F6DEA6")
    draw.text((cx1 + cpad_x, cy1 + cpad_y - cb[1]), crown_txt, font=f_crown, fill="#FFFFFF")

    cta_w, cta_h = 368 * s, 48 * s
    cta_x2 = W - 72 * s
    cta_x1 = cta_x2 - cta_w
    cta_y1, cta_y2 = header_cy - cta_h // 2, header_cy + cta_h // 2
    yuvarlak_kose_ciz(draw, (cta_x1, cta_y1, cta_x2, cta_y2), radius=24 * s, dolgu="#FFFFFF", kenarlik=APP_BORDER, kenarlik_kalinlik=2 * s)
    draw.text((cta_x1 + 20 * s, header_cy - 10 * s), "Ezan Plus • Ücretsiz İndirin", font=font_al(FONT_UI, 17 * s, agirlik=700), fill=APP_INK)
    ps_x = cta_x2 - 38 * s
    _play_store_vektor_ciz(draw, ps_x, header_cy - 10 * s, 19 * s)
    ap_path = IKONLAR / "apple.png"
    if ap_path.exists():
        ap = Image.open(ap_path).convert("RGBA").resize((18 * s, 18 * s), Image.Resampling.LANCZOS)
        im.paste(ap, (int(ps_x - 28 * s), header_cy - 10 * s), ap)
        draw = ImageDraw.Draw(im)

    # Ana Mushaf Kartı
    kx1, ky1, kx2, ky2 = 72 * s, 108 * s, W - 72 * s, 930 * s
    add_soft_shadow(im, (kx1, ky1, kx2, ky2), radius=32 * s, blur=22 * s, offset_y=8 * s, color=(28, 22, 18, 28))
    draw = ImageDraw.Draw(im)
    yuvarlak_kose_ciz(draw, (kx1, ky1, kx2, ky2), radius=32 * s, dolgu=APP_CARD, kenarlik=APP_BORDER, kenarlik_kalinlik=2 * s)
    yuvarlak_kose_ciz(draw, (kx1 + 10 * s, ky1 + 10 * s, kx2 - 10 * s, ky2 - 10 * s), radius=24 * s, dolgu=None, kenarlik="#F4EFE6", kenarlik_kalinlik=1 * s)

    kaynak_str = "Mushaf-ı Şerif (Medine Hattı)  •  Meal: Elmalılı Hamdi Yazır  •  Tilavet: Hafs Rivayeti"
    f_kaynak = font_al(FONT_UI, 16 * s, agirlik=600)
    kw = draw.textlength(kaynak_str, font=f_kaynak)
    draw.text(((W - kw) // 2, ky2 - 34 * s), kaynak_str, font=f_kaynak, fill=APP_MUTED)
    return im


class Hatim16x9Sayfa:
    """
    16:9 Hatim videosunda tek bir sayfanın önceden hesaplanmış (zero-jitter, zero-collision)
    mizanpajını, kırmızı karaoke önbelleğini ve QA metriklerini tutar.
    scale=1 -> 1920x1080 Full HD, scale=2 -> 3840x2160 Doğal 4K.
    """

    def __init__(
        self,
        base_cerceve: Image.Image,
        cuz_no: int,
        sure_adi: str,
        ayet_no: int,
        inis_yeri: str,
        cuz_ici_sira: int,
        cuz_toplam_ayet: int,
        p_idx: int,
        sayfa_sayisi: int,
        start_w: int,
        end_w: int,
        page_ar: List[str],
        page_tr: List[str],
        page_meal: str,
        bolumler: List[Dict[str, Any]],
        aktif_bolum_idx: int,
        scale: int = 1,
    ):
        s = max(1, int(scale))
        self.scale = s
        W, H = W16 * s, H16 * s
        self.start_w = start_w
        self.end_w = end_w
        self.page_ar = page_ar
        self.page_tr = page_tr
        self.bolumler = bolumler
        self.aktif_bolum_idx = aktif_bolum_idx

        taban = base_cerceve.copy()
        draw = ImageDraw.Draw(taban)
        kx1, ky1, kx2, ky2 = 72 * s, 108 * s, W - 72 * s, 930 * s
        strip_y = ky1 + 30 * s

        # Sağ: Kâri rozeti & ekolayzır başlangıç sınırı (çakışma önlemek için önce hesaplanır!)
        kari_txt = "Kâri: Mişari Râşid el-Afâsî"
        f_kari = font_al(FONT_UI, 17 * s, agirlik=600)
        kb = draw.textbbox((0, 0), kari_txt, font=f_kari)
        kari_w = (kb[2] - kb[0]) + 30 * s
        kari_x = kx2 - 42 * s - kari_w
        rozet_ciz(draw, kari_x, strip_y - 4 * s, kari_txt, font=f_kari, bg_renk="#F5F1E8", yazi_renk=APP_SLATE, padding_x=15 * s, padding_y=7 * s, radius=11 * s)
        self.eq_x0 = kari_x - 40 * s
        self.eq_base_y = strip_y + 21 * s

        # Sol: Sûre + Âyet (+ çok sayfalıysa (1/5)) + İniş/Sayaç + Aktif Bölüm Rozeti (auto-fit korumalı!)
        sayfa_ek = f"  ({p_idx + 1}/{sayfa_sayisi})" if sayfa_sayisi > 1 else ""
        sure_baslik = f"{sure_adi.upper()} SÛRESİ  •  {ayet_no}. ÂYET{sayfa_ek}"
        f_sure = font_al(FONT_UI, 23 * s, agirlik=800)
        draw.text((kx1 + 42 * s, strip_y), sure_baslik, font=f_sure, fill=APP_CRIMSON)
        cur_hx = int(kx1 + 42 * s + draw.textlength(sure_baslik, font=f_sure) + 16 * s)

        inis_lbl = "MEKKÎ" if "Mekke" in (inis_yeri or "") else "MEDENÎ"
        sayac_txt = f"{inis_lbl}  •  ÂYET {cuz_ici_sira}/{cuz_toplam_ayet}"
        f_sayac = font_al(FONT_UI, 15 * s, agirlik=700)
        sayac_w = int(draw.textlength(sayac_txt, font=f_sayac)) + 26 * s
        rozet_ciz(draw, cur_hx, strip_y - 3 * s, sayac_txt, font=f_sayac, bg_renk="#F5F1E8", yazi_renk="#64748B", padding_x=13 * s, padding_y=7 * s, radius=10 * s)
        cur_hx += sayac_w + 14 * s

        # Aktif Bölüm Rozeti: eq_x0 - 22*s sınırına asla çarpmaz (gerekirse başlığı kırpar)
        aktif_bol = bolumler[min(aktif_bolum_idx, len(bolumler) - 1)]
        f_akt = font_al(FONT_UI, 15 * s, agirlik=800)
        max_akt_w = max(120 * s, (self.eq_x0 - 22 * s) - cur_hx)
        akt_txt = f"BÖLÜM {aktif_bolum_idx + 1}/{len(bolumler)}: {aktif_bol['tam_ad'].upper()} ({aktif_bol['aralik']})"
        if draw.textlength(akt_txt, font=f_akt) + 28 * s > max_akt_w:
            akt_txt = f"BÖLÜM {aktif_bolum_idx + 1}/{len(bolumler)}: {aktif_bol['kod'].upper()} ({aktif_bol['aralik']})"
        while len(akt_txt) > 12 and (draw.textlength(akt_txt, font=f_akt) + 28 * s > max_akt_w):
            akt_txt = akt_txt[:-2] + "…"
        akt_w = int(draw.textlength(akt_txt, font=f_akt)) + 28 * s
        if cur_hx + akt_w <= self.eq_x0 - 16 * s:
            rozet_ciz(draw, cur_hx, strip_y - 3 * s, akt_txt, font=f_akt, bg_renk=APP_CRIMSON_SOFT, yazi_renk=APP_CRIMSON, padding_x=14 * s, padding_y=7 * s, radius=10 * s)
            header_right = cur_hx + akt_w
        else:
            header_right = cur_hx

        div_y = strip_y + 44 * s
        draw.line([(kx1 + 40 * s, div_y), (kx2 - 40 * s, div_y)], fill="#EFE9DD", width=2 * s)

        # Dinamik Tipografi + Garanti Sığdırma Döngüsü (Doğal 4K'da tüm fontlar 2x gerçek vektör raster!)
        MAX_TEXT_W = 1560 * s
        stage_top = div_y + 18 * s
        stage_bot = ky2 - 52 * s
        stage_h = stage_bot - stage_top

        n_w = len(page_ar)
        if n_w <= 4:
            pt_ar = 118 * s
        elif n_w <= 9:
            pt_ar = 104 * s
        elif n_w <= 15:
            pt_ar = 82 * s
        else:
            pt_ar = 70 * s

        meal_clean = (page_meal or "").strip("“”\"' ")
        pt_meal = (48 if (len(meal_clean) < 105 and n_w <= 9) else (44 if len(meal_clean) < 130 else (38 if len(meal_clean) < 220 else 33))) * s

        while True:
            ar_lines = _ar_satirlara_bol_16_9(draw, page_ar, pt_ar, MAX_TEXT_W, scale=s)
            while len(ar_lines) > 2 and pt_ar > 54 * s:
                pt_ar -= 4 * s
                ar_lines = _ar_satirlara_bol_16_9(draw, page_ar, pt_ar, MAX_TEXT_W, scale=s)

            pt_tr = max(24 * s, min(42 * s, int(pt_ar * 0.40)))
            while pt_tr > 22 * s:
                f_tr_test = font_al(FONT_UI, pt_tr, agirlik=800)
                if all(
                    sum(draw.textbbox((0, 0), page_tr[i], font=f_tr_test)[2] - draw.textbbox((0, 0), page_tr[i], font=f_tr_test)[0] for i in l_idx)
                    + max(0, len(l_idx) - 1) * (16 * s) <= MAX_TEXT_W
                    for l_idx in ar_lines
                ):
                    break
                pt_tr -= 2 * s

            f_ar_n = font_al(FONT_ARAPCA_NORMAL, pt_ar)
            f_ar_b = font_al(FONT_ARAPCA_BOLD, pt_ar)
            f_tr_n = font_al(FONT_UI, pt_tr, agirlik=500)
            f_tr_b = font_al(FONT_UI, pt_tr, agirlik=800)
            f_meal_r = font_al(FONT_BASLIK, pt_meal, agirlik=400)
            f_meal_b = font_al(FONT_BASLIK, pt_meal, agirlik=700)
            meal_tokens = parse_markdown_bold(f"“{meal_clean}”")
            meal_lines, meal_sp = wrap_mixed_tokens(meal_tokens, f_meal_r, f_meal_b, MAX_TEXT_W - 80 * s, draw)

            ar_line_metrics = []
            for l_idx_list in ar_lines:
                top_ink = min(draw.textbbox((0, 0), arapca_hazirla(page_ar[i]), font=f_ar_b)[1] for i in l_idx_list)
                bot_ink = max(draw.textbbox((0, 0), arapca_hazirla(page_ar[i]), font=f_ar_b)[3] for i in l_idx_list)
                ar_line_metrics.append((top_ink, bot_ink, bot_ink - top_ink))

            ar_gap = (20 if len(ar_lines) >= 2 else 24) * s
            total_ar_ink_h = sum(m[2] for m in ar_line_metrics) + max(0, len(ar_lines) - 1) * ar_gap
            tr_line_h = int(pt_tr * 1.36)
            total_tr_h = len(ar_lines) * tr_line_h
            gap_ar_to_tr = (26 if len(ar_lines) == 1 else 20) * s
            meal_line_h = int(pt_meal * 1.34)
            meal_block_h = len(meal_lines) * meal_line_h
            band_pad_y = (30 if (len(ar_lines) == 1 and len(meal_lines) <= 2) else 22) * s
            band_fade = 20 * s
            total_band_h = meal_block_h + 2 * band_pad_y + 2 * band_fade
            tilavet_h = total_ar_ink_h + gap_ar_to_tr + total_tr_h
            raw_free = stage_h - (tilavet_h + total_band_h)

            if raw_free >= 64 * s:
                break
            if pt_meal > 28 * s and len(meal_lines) >= 3:
                pt_meal -= 2 * s
            elif pt_ar > 54 * s:
                pt_ar -= 4 * s
            elif pt_meal > 26 * s:
                pt_meal -= 2 * s
            else:
                band_pad_y = max(14 * s, band_pad_y - 4 * s)
                band_fade = max(12 * s, band_fade - 4 * s)
                total_band_h = meal_block_h + 2 * band_pad_y + 2 * band_fade
                raw_free = max(44 * s, stage_h - (tilavet_h + total_band_h))
                break

        self.f_ar_n, self.f_ar_b = f_ar_n, f_ar_b
        self.f_tr_n, self.f_tr_b = f_tr_n, f_tr_b
        self.f_saat = font_al(FONT_UI, 16 * s, agirlik=800)
        self.tr_line_h = tr_line_h

        top_pad = max(14 * s, int(raw_free * 0.34))
        gap_tr_to_band = max(28 * s, int(raw_free * 0.42))
        cur_top_ink_y = stage_top + top_pad
        ar_top_most = cur_top_ink_y

        # Arapça slotlarını ve kırmızı/gri önbellekleri hazırla
        self.ar_slots: List[Dict[str, Any]] = []
        ar_x_min, ar_x_max = W, 0
        for s_i, l_idx_list in enumerate(ar_lines):
            top_ink, bot_ink, ink_h = ar_line_metrics[s_i]
            draw_y = cur_top_ink_y - top_ink
            w_boxes = []
            for local_i in l_idx_list:
                gw = arapca_hazirla(page_ar[local_i])
                bb_b = draw.textbbox((0, 0), gw, font=f_ar_b)
                w_boxes.append((local_i, gw, bb_b[2] - bb_b[0], bb_b[0], bb_b[1], bb_b[3]))

            sum_w = sum(x[2] for x in w_boxes)
            gap = min(50 * s, max(20 * s, (MAX_TEXT_W - sum_w) // max(1, len(w_boxes) - 1))) if len(w_boxes) > 1 else 32 * s
            line_w = sum_w + max(0, len(w_boxes) - 1) * gap
            cur_x = (W + line_w) // 2

            for local_i, gw, ww, x_off, y_t, y_b in w_boxes:
                cur_x -= ww
                ar_x_min = min(ar_x_min, cur_x)
                ar_x_max = max(ar_x_max, cur_x + ww)
                pad_top = max(0, -top_ink + 8 * s)
                cw_a, ch_a = ww + 16 * s, bot_ink + pad_top + 24 * s
                im_g = Image.new("RGBA", (cw_a, ch_a), (0, 0, 0, 0))
                im_r = Image.new("RGBA", (cw_a, ch_a), (0, 0, 0, 0))
                ImageDraw.Draw(im_g).text((-x_off, pad_top), gw, font=f_ar_b, fill=APP_MUTED)
                ImageDraw.Draw(im_r).text((-x_off, pad_top), gw, font=f_ar_b, fill=APP_CRIMSON_BRIGHT)
                self.ar_slots.append({
                    "g_idx": start_w + local_i,
                    "gw": gw,
                    "x": cur_x,
                    "x_off": x_off,
                    "y": draw_y,
                    "paste_y": draw_y - pad_top,
                    "w": ww,
                    "im_g": im_g,
                    "im_r": im_r,
                })
                cur_x -= gap
            cur_top_ink_y += ink_h + ar_gap

        ar_bot_most = cur_top_ink_y - ar_gap

        # Latin okunuş slotları & kırmızı/gri önbellekler
        self.tr_slots: List[Dict[str, Any]] = []
        tr_y_start = ar_bot_most + gap_ar_to_tr
        tr_y = tr_y_start
        tr_x_min, tr_x_max = W, 0
        for l_idx_list in ar_lines:
            t_boxes = []
            for local_i in l_idx_list:
                ws = page_tr[local_i] if local_i < len(page_tr) else ""
                bb_b = draw.textbbox((0, 0), ws, font=f_tr_b)
                t_boxes.append((local_i, ws, bb_b[2] - bb_b[0], bb_b[0]))
            sum_tw = sum(x[2] for x in t_boxes)
            gap_t = min(34 * s, max(14 * s, (MAX_TEXT_W - sum_tw) // max(1, len(t_boxes) - 1))) if len(t_boxes) > 1 else 20 * s
            full_tw = sum_tw + max(0, len(t_boxes) - 1) * gap_t
            cur_tx = (W - full_tw) // 2

            for local_i, ws, ww, x_off in t_boxes:
                tr_x_min = min(tr_x_min, cur_tx)
                tr_x_max = max(tr_x_max, cur_tx + ww)
                cw_t, ch_t = max(4 * s, ww + 12 * s), tr_line_h + 16 * s
                im_tg = Image.new("RGBA", (cw_t, ch_t), (0, 0, 0, 0))
                im_tr = Image.new("RGBA", (cw_t, ch_t), (0, 0, 0, 0))
                ImageDraw.Draw(im_tg).text((-x_off, 0), ws, font=f_tr_b, fill=APP_MUTED)
                ImageDraw.Draw(im_tr).text((-x_off, 0), ws, font=f_tr_b, fill=APP_CRIMSON_BRIGHT)
                self.tr_slots.append({
                    "g_idx": start_w + local_i,
                    "ws": ws,
                    "x": cur_tx,
                    "x_off": x_off,
                    "y": tr_y,
                    "w": ww,
                    "im_g": im_tg,
                    "im_r": im_tr,
                })
                cur_tx += ww + gap_t
            tr_y += tr_line_h

        tr_bot_most = tr_y

        # Altın elmas ayraç
        diamond_y = tr_bot_most + gap_tr_to_band // 2
        draw.line([(W // 2 - 110 * s, diamond_y), (W // 2 - 16 * s, diamond_y)], fill="#E8DFCE", width=2 * s)
        draw.line([(W // 2 + 16 * s, diamond_y), (W // 2 + 110 * s, diamond_y)], fill="#E8DFCE", width=2 * s)
        draw.polygon([(W // 2, diamond_y - 7 * s), (W // 2 + 7 * s, diamond_y), (W // 2, diamond_y + 7 * s), (W // 2 - 7 * s, diamond_y)], fill=APP_GOLD)

        # Kırmızı Keten Meal Bandı
        band_y1 = tr_bot_most + gap_tr_to_band
        band_y2 = band_y1 + total_band_h
        band_w = (kx2 - kx1) - 24 * s
        band_x = kx1 + 12 * s
        red_bg = create_paper_background(band_w, total_band_h, (198, 44, 50), (148, 22, 28)).convert("RGBA")
        mask_arr = np.ones((total_band_h, band_w), dtype=float) * 255.0
        for yi in range(band_fade):
            f = 0.5 * (1.0 - np.cos(np.pi * (yi / band_fade)))
            mask_arr[yi, :] *= f
            mask_arr[total_band_h - 1 - yi, :] *= f
        mask_img = Image.fromarray(np.clip(mask_arr, 0, 255).astype(np.uint8), mode="L")
        taban.paste(red_bg, (band_x, band_y1), mask_img)
        draw = ImageDraw.Draw(taban)

        meal_y = band_y1 + band_fade + band_pad_y
        for satir_tokens, lw in meal_lines:
            mx = (W - lw) // 2
            for tok_txt, is_b, ww in satir_tokens:
                ft = f_meal_b if is_b else f_meal_r
                draw.text((mx, meal_y), tok_txt, font=ft, fill="#FFFFFF" if is_b else "#FFFDF9")
                mx += ww + meal_sp
            meal_y += meal_line_h

        # Alt Bölümlü Dakika Çizelgesinin STATİK çiplerini sayfada 1 kez çiz (kare başına 7x hız artışı!)
        dock_w = kx2 - kx1
        n_bol = max(1, len(self.bolumler))
        seg_gap = 10 * s
        chip_w = (dock_w - (n_bol - 1) * seg_gap) / n_bol
        bar_top_y, bar_h = 950 * s, 8 * s
        chip_y1, chip_y2 = 968 * s, 1044 * s
        f_ch_time = font_al(FONT_UI, 14 * s, agirlik=800)
        self._active_bar_geom = (kx1, kx2, bar_top_y, bar_h, 0.0, 1.0)

        for bi, bol in enumerate(self.bolumler):
            sx1 = int(round(kx1 + bi * (chip_w + seg_gap)))
            sx2 = int(round(sx1 + chip_w))
            time_lbl = bol["aralik"]
            icon_mode = "none"

            if bi < self.aktif_bolum_idx:
                yuvarlak_kose_ciz(draw, (sx1, bar_top_y, sx2, bar_top_y + bar_h), radius=4 * s, dolgu=APP_CRIMSON)
                yuvarlak_kose_ciz(draw, (sx1, chip_y1, sx2, chip_y2), radius=14 * s, dolgu="#EFE9DD", kenarlik="#DFD7C7", kenarlik_kalinlik=1 * s)
                t_col, n_col, icon_mode = APP_CRIMSON, APP_INK, "check"
            elif bi == self.aktif_bolum_idx:
                yuvarlak_kose_ciz(draw, (sx1, bar_top_y, sx2, bar_top_y + bar_h), radius=4 * s, dolgu="#DED7C8")
                self._active_bar_geom = (sx1, sx2, bar_top_y, bar_h, float(bol["bas"]), max(1.0, float(bol["bit"] - bol["bas"])))
                yuvarlak_kose_ciz(draw, (sx1, chip_y1, sx2, chip_y2), radius=14 * s, dolgu=APP_CRIMSON, kenarlik="#E6B969", kenarlik_kalinlik=2 * s)
                t_col, n_col, icon_mode = "#FDE6BA", "#FFFFFF", "play"
            else:
                yuvarlak_kose_ciz(draw, (sx1, bar_top_y, sx2, bar_top_y + bar_h), radius=4 * s, dolgu="#E2DDD2")
                yuvarlak_kose_ciz(draw, (sx1, chip_y1, sx2, chip_y2), radius=14 * s, dolgu="#FFFDF9", kenarlik=APP_BORDER, kenarlik_kalinlik=1 * s)
                t_col, n_col = "#94A3B8", "#64748B"

            mid_cx = (sx1 + sx2) // 2
            tw_lbl = draw.textlength(time_lbl, font=f_ch_time)
            if icon_mode != "none":
                tot_tw = tw_lbl + 16 * s
                tx_start = mid_cx - tot_tw / 2
                if icon_mode == "check":
                    draw_vector_check(draw, tx_start + 5 * s, chip_y1 + 22 * s, 11 * s, t_col, width=2 * s)
                else:
                    draw_vector_play(draw, tx_start + 5 * s, chip_y1 + 22 * s, 11 * s, t_col)
                draw.text((tx_start + 16 * s, chip_y1 + 13 * s), time_lbl, font=f_ch_time, fill=t_col)
            else:
                draw.text((mid_cx - tw_lbl / 2, chip_y1 + 13 * s), time_lbl, font=f_ch_time, fill=t_col)

            pt_cn = 15 * s
            f_ch_name = font_al(FONT_UI, pt_cn, agirlik=700)
            kod_str = bol["kod"]
            while draw.textlength(kod_str, font=f_ch_name) > (chip_w - 18 * s) and pt_cn > 11 * s:
                pt_cn -= s
                f_ch_name = font_al(FONT_UI, pt_cn, agirlik=700)
            while len(kod_str) > 8 and draw.textlength(kod_str, font=f_ch_name) > (chip_w - 14 * s):
                kod_str = kod_str[:-2] + "…"
            draw.text((mid_cx - draw.textlength(kod_str, font=f_ch_name) / 2, chip_y1 + 38 * s), kod_str, font=f_ch_name, fill=n_col)

        # RGB taban önbelleği (kare başına RGBA->RGB dönüşümünü %100 ortadan kaldırır!)
        self.taban_rgb = taban.convert("RGB")
        self._kx2, self._ky2 = kx2, ky2

        # Sabotaj & Stres Testi Metrikleri (1080p birimine normalize edilerek raporlanır)
        self.metrics = {
            "scale": s,
            "pt_ar": pt_ar // s,
            "pt_tr": pt_tr // s,
            "pt_meal": pt_meal // s,
            "ar_lines": len(ar_lines),
            "meal_lines": len(meal_lines),
            "ar_x_min": ar_x_min // s,
            "ar_x_max": ar_x_max // s,
            "tr_x_min": tr_x_min // s,
            "tr_x_max": tr_x_max // s,
            "header_right": header_right // s,
            "eq_left": self.eq_x0 // s,
            "div_y": div_y // s,
            "ar_top": ar_top_most // s,
            "ar_bot": ar_bot_most // s,
            "tr_top": tr_y_start // s,
            "tr_bot": tr_bot_most // s,
            "band_top": band_y1 // s,
            "band_bot": band_y2 // s,
            "footer_y": (ky2 - 38 * s) // s,
            "overflow_x": (ar_x_min < kx1 + 36 * s) or (ar_x_max > kx2 - 36 * s) or (tr_x_min < kx1 + 36 * s) or (tr_x_max > kx2 - 36 * s),
            "header_collision": header_right > self.eq_x0 - 12 * s,
            "vertical_collision": (ar_top_most < div_y + 10 * s) or (ar_bot_most > tr_y_start - 10 * s) or (tr_bot_most > band_y1 - 14 * s) or (band_y2 > ky2 - 42 * s),
        }

    def kare_ciz(self, aktif_sn: float, toplam_sn: float, aktif_idx: int, aktif_progress: float) -> Image.Image:
        """Sayfanın belirtilen andaki 1080p/4K karesini hızlı RGB kompozitlemeyle üretir."""
        s = self.scale
        im = self.taban_rgb.copy()
        draw = ImageDraw.Draw(im)

        # 1. Arapça Karaoke
        for sl in self.ar_slots:
            g_idx = sl["g_idx"]
            if g_idx == aktif_idx and aktif_progress < 1.0:
                im.paste(sl["im_g"], (sl["x"], sl["paste_y"]), sl["im_g"])
                dw = int(sl["w"] * aktif_progress)
                if dw > 0:
                    cx_c = max(0, sl["w"] - dw)
                    cr = sl["im_r"].crop((cx_c, 0, sl["im_r"].width, sl["im_r"].height))
                    im.paste(cr, (sl["x"] + cx_c, sl["paste_y"]), cr)
            elif g_idx < aktif_idx or (g_idx == aktif_idx and aktif_progress >= 1.0):
                draw.text((sl["x"] - sl["x_off"], sl["y"]), sl["gw"], font=self.f_ar_n, fill=APP_INK)
            else:
                draw.text((sl["x"] - sl["x_off"], sl["y"]), sl["gw"], font=self.f_ar_n, fill=APP_MUTED)

        # 2. Latin Okunuş Karaoke
        for sl in self.tr_slots:
            g_idx = sl["g_idx"]
            if g_idx == aktif_idx and aktif_progress < 1.0:
                im.paste(sl["im_g"], (sl["x"], sl["y"]), sl["im_g"])
                dw = int(sl["w"] * aktif_progress)
                if dw > 0:
                    cr = sl["im_r"].crop((0, 0, dw, sl["im_r"].height))
                    im.paste(cr, (sl["x"], sl["y"]), cr)
            elif g_idx < aktif_idx or (g_idx == aktif_idx and aktif_progress >= 1.0):
                draw.text((sl["x"] - sl["x_off"], sl["y"]), sl["ws"], font=self.f_tr_n, fill=APP_INK)
            else:
                draw.text((sl["x"] - sl["x_off"], sl["y"]), sl["ws"], font=self.f_tr_n, fill=APP_MUTED)

        # 3. Canlı Ekolayzır (Yakut & Altın) + Sağ Alt Sayaç
        for b_i in range(5):
            bh = (9 + int(14 * (0.5 + 0.5 * math.sin(aktif_sn * 7.5 + b_i * 1.3)))) * s
            bx = self.eq_x0 + b_i * 6 * s
            renk = APP_CRIMSON_BRIGHT if b_i % 2 == 0 else APP_GOLD
            draw.rounded_rectangle([bx, self.eq_base_y - bh, bx + 3 * s, self.eq_base_y], radius=2 * s, fill=renk)

        saat_str = f"{_fmt_mmss(aktif_sn)} / {_fmt_mmss(toplam_sn)}"
        draw.text((self._kx2 - 36 * s - draw.textlength(saat_str, font=self.f_saat), self._ky2 - 34 * s), saat_str, font=self.f_saat, fill=APP_CRIMSON)

        # 4. Aktif Bölüm İlerleme Çubuğu + Altın İmleç
        sx1, sx2, bar_top_y, bar_h, b_bas, b_dur = self._active_bar_geom
        b_prog = min(1.0, max(0.06, (aktif_sn - b_bas) / b_dur))
        fill_x2 = sx1 + int((sx2 - sx1) * b_prog)
        yuvarlak_kose_ciz(draw, (sx1, bar_top_y, fill_x2, bar_top_y + bar_h), radius=4 * s, dolgu=APP_CRIMSON_BRIGHT)
        draw.ellipse([fill_x2 - 7 * s, bar_top_y - 3 * s, fill_x2 + 7 * s, bar_top_y + bar_h + 3 * s], fill=APP_GOLD, outline="#FFFFFF", width=2 * s)

        return im


def _nefes_tekrari_sayfa_duzelt(
    araliklar: List[Tuple[int, int]],
    zamanlar: List[Tuple[int, float, float]],
) -> List[Tuple[int, int]]:
    """
    Hafızın nefes alıp birkaç kelime geriden tekrar okuduğu blokların ([rep_min..rep_max])
    tam ortasından sayfa bölünmesini engeller; sınırı tekrar bloğunun hemen sonrasına (rep_max + 1)
    kaydırarak tüm tekrarın tek sayfada kesintisiz parlamasını sağlar.
    """
    if len(araliklar) <= 1 or not zamanlar:
        return araliklar

    # Nefes tekrarı aralıklarını tespit et: bir segment önceki max'tan küçük w_idx'e dönüyorsa [w_back..prev_max]
    tekrar_bloklari: List[Tuple[int, int]] = []
    seen_max = -1
    for w_idx, _, _ in zamanlar:
        if w_idx < seen_max:
            tekrar_bloklari.append((w_idx, seen_max))
        else:
            seen_max = max(seen_max, w_idx)
    if not tekrar_bloklari:
        return araliklar

    # Çakışan tekrar bloklarını birleştir
    tekrar_bloklari.sort()
    merged: List[Tuple[int, int]] = [tekrar_bloklari[0]]
    for a, b in tekrar_bloklari[1:]:
        if a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    toplam_n = araliklar[-1][1]
    yeni_kesimler: List[int] = [0]
    for p_i in range(len(araliklar) - 1):
        w_cut = araliklar[p_i][1]
        for rep_min, rep_max in merged:
            if rep_min < w_cut <= rep_max:
                # Öncelik: tekrar bloğunun hemen sonrasına (rep_max + 1) kaydır
                cand_after = rep_max + 1
                cand_before = rep_min
                min_rem = (len(araliklar) - 1 - p_i) * 3
                if cand_after <= toplam_n - min_rem and (cand_after - yeni_kesimler[-1]) <= 18:
                    w_cut = cand_after
                elif cand_before >= yeni_kesimler[-1] + 4:
                    w_cut = cand_before
                break
        w_cut = max(yeni_kesimler[-1] + 2, min(toplam_n - 2, w_cut))
        yeni_kesimler.append(w_cut)
    yeni_kesimler.append(toplam_n)
    return [(yeni_kesimler[i], yeni_kesimler[i + 1]) for i in range(len(yeni_kesimler) - 1)]


def ayet_sayfalarini_kur(
    base_cerceve: Image.Image,
    cuz_no: int,
    ayet_kayit: Dict[str, Any],
    bolumler: List[Dict[str, Any]],
    scale: int = 1,
) -> Tuple[List[Hatim16x9Sayfa], List[Tuple[int, int]], List[Tuple[int, float, float]]]:
    """Tek bir âyetin (kısa veya 128 kelimelik uzun) tüm 16:9 sayfalarını ve kelime zamanlarını hazırlar."""
    ar_str = (ayet_kayit.get("arapca_metin") or "").strip()
    ar_words = arapca_kelimeleri_ayristir(ar_str)
    s_no, a_no = int(ayet_kayit["sure_no"]), int(ayet_kayit["ayet_no"])
    lat_raw = kuran_db.latin_okunus_getir(s_no, a_no)
    raw_tr = _nida_birlestir([latin_okunus_temizle(x) for x in lat_raw.split()], ar_words)
    tr_words = hatim_okunus_guzellestir(turkce_okunus_hizala(raw_tr, ar_words))
    meal_str = (ayet_kayit.get("meal_elmalili") or "").strip()
    dur_s = float(ayet_kayit.get("duration") or 5.0)
    zamanlar = kelime_zamanlarini_hizala(ayet_kayit.get("raw_segments"), len(ar_words), dur_s)

    sayfa_sayisi = sayfa_sayisi_belirle_16_9(ar_words, meal_str)
    araliklar = _nefes_tekrari_sayfa_duzelt(
        akilli_sayfa_araliklari(ar_words, ar_str, zamanlar, sayfa_sayisi),
        zamanlar,
    )
    split_ratios = [w_e / max(1, len(ar_words)) for _, w_e in araliklar[:-1]]
    meal_parcalari = _meal_parcala(meal_str, sayfa_sayisi, split_ratios=split_ratios)

    # Aktif bölüm tespiti
    g_start = float(ayet_kayit.get("global_start", 0.0))
    aktif_b = 0
    for bi, b in enumerate(bolumler):
        if b["bas"] <= g_start + 0.01 <= b["bit"]:
            aktif_b = bi
            break

    sayfalar: List[Hatim16x9Sayfa] = []
    for p_idx, (w_s, w_e) in enumerate(araliklar):
        sayfalar.append(
            Hatim16x9Sayfa(
                base_cerceve=base_cerceve,
                cuz_no=cuz_no,
                sure_adi=ayet_kayit["sure_adi_tr"],
                ayet_no=a_no,
                inis_yeri=ayet_kayit.get("inis_yeri", ""),
                cuz_ici_sira=int(ayet_kayit.get("cuz_sira", 1)),
                cuz_toplam_ayet=int(ayet_kayit.get("cuz_toplam", 1)),
                p_idx=p_idx,
                sayfa_sayisi=sayfa_sayisi,
                start_w=w_s,
                end_w=w_e,
                page_ar=ar_words[w_s:w_e],
                page_tr=tr_words[w_s:w_e],
                page_meal=meal_parcalari[p_idx] if p_idx < len(meal_parcalari) else meal_str,
                bolumler=bolumler,
                aktif_bolum_idx=aktif_b,
                scale=scale,
            )
        )
    return sayfalar, araliklar, zamanlar


# ==============================================================================
# ONAYLANAN FİNAL MASTER V2 YOUTUBE KAPAK ÜRETİCİ (1280x720, TÜM 30 CÜZ İÇİN)
# ==============================================================================
def hatim_kapak_uret(
    cuz_no: int,
    cikti_yolu: Path,
    cizelge: Optional[List[Dict[str, Any]]] = None,
) -> Path:
    """Onaylanan Final Master V2 tasarımını belirtilen cüz (1..30) için 1280x720 üretir."""
    if cizelge is None:
        cizelge, _ = cuz_zaman_cizelgesi_kur(cuz_no)
    sure_ozet = cuz_sure_ozeti(cizelge)
    toplam_dk = max(1, int(round(cizelge[-1]["global_end"] / 60.0)))

    W, H = 2560, 1440
    im = create_paper_background(W, H, (253, 250, 244), (239, 231, 216)).convert("RGBA")

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([1360, 80, 2600, 1360], fill=(184, 37, 43, 28))
    glow = glow.filter(ImageFilter.GaussianBlur(140))
    im.alpha_composite(glow)
    d = ImageDraw.Draw(im)

    # Sol Üst: 01 | ANLAYARAK HATİM SERİSİ (tam ortalı) | Tabanı hizalı dev logo
    f_num = font_al(FONT_GOVDE, 282, agirlik=700)
    num_str = f"{cuz_no:02d}"
    d.text((94, 24), num_str, font=f_num, fill=APP_CRIMSON)
    x_01_right = d.textbbox((94, 24), num_str, font=f_num)[2]

    logo_sz = 294
    logo_x1 = 1174
    mid_cx = (x_01_right + logo_x1) // 2

    f_ser = font_al(FONT_UI, 94, agirlik=800)
    w_anl = d.textlength("ANLAYARAK", font=f_ser)
    w_hat = d.textlength("HATİM SERİSİ", font=f_ser)

    f_cuz_p = font_al(FONT_UI, 40, agirlik=800)
    f_kari_s = font_al(FONT_UI, 26, agirlik=700)
    cuz_pill_w = 244
    kari_s_txt = f"Mişari Râşid  •  {toplam_dk} Dk"
    kari_s_w = int(d.textlength(kari_s_txt, font=f_kari_s))
    top_row_w = cuz_pill_w + 20 + kari_s_w
    top_row_x = int(mid_cx - top_row_w / 2)

    yuvarlak_kose_ciz(d, (top_row_x, 56, top_row_x + cuz_pill_w, 120), radius=20, dolgu=APP_CRIMSON_SOFT, kenarlik="#E6B4AE", kenarlik_kalinlik=3)
    d.text((top_row_x + 26, 65), "/ 30 CÜZ", font=f_cuz_p, fill=APP_CRIMSON)
    d.text((top_row_x + cuz_pill_w + 20, 74), kari_s_txt, font=f_kari_s, fill=APP_SLATE)

    d.text((int(mid_cx - w_anl / 2), 134), "ANLAYARAK", font=f_ser, fill=APP_INK, stroke_width=2, stroke_fill=APP_INK)
    hatim_y = 232
    d.text((int(mid_cx - w_hat / 2), hatim_y), "HATİM SERİSİ", font=f_ser, fill=APP_CRIMSON_BRIGHT, stroke_width=2, stroke_fill=APP_CRIMSON_BRIGHT)
    hatim_bottom_y = d.textbbox((int(mid_cx - w_hat / 2), hatim_y), "HATİM SERİSİ", font=f_ser, stroke_width=2)[3]

    logo_y1 = hatim_bottom_y - logo_sz + 12
    lp = IKONLAR / "logo.png"
    if lp.exists():
        add_soft_shadow(im, (logo_x1, logo_y1, logo_x1 + logo_sz, logo_y1 + logo_sz), radius=int(logo_sz * 0.27), blur=18, offset_y=6, color=(120, 16, 20, 55))
        lg = Image.open(lp).convert("RGBA").resize((logo_sz, logo_sz), Image.Resampling.LANCZOS)
        m = Image.new("L", (logo_sz, logo_sz), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, logo_sz, logo_sz], radius=int(logo_sz * 0.27), fill=255)
        im.paste(lg, (logo_x1, logo_y1), m)
        d = ImageDraw.Draw(im)

    # Merkez Hook
    rx1, ry1, rx2, ry2 = 1528, 96, 2472, 1340
    max_left_x2 = rx1 - 56
    d.text((104, 404), "Kur’an’ı İlk Kez", font=font_al(FONT_GOVDE, 156, agirlik=700), fill=APP_INK)

    h2 = "Böyle Anlayacaksın."
    pt_h2 = 150
    f_hook_2 = font_al(FONT_GOVDE, pt_h2, agirlik=700)
    hb = d.textbbox((0, 0), h2, font=f_hook_2)
    while (94 + (hb[2] - hb[0]) + 68) > max_left_x2 and pt_h2 > 108:
        pt_h2 -= 2
        f_hook_2 = font_al(FONT_GOVDE, pt_h2, agirlik=700)
        hb = d.textbbox((0, 0), h2, font=f_hook_2)
    hw, hh = hb[2] - hb[0], hb[3] - hb[1]
    bx1, by1, bx2, by2 = 94, 598, 94 + hw + 68, 598 + hh + 56
    add_soft_shadow(im, (bx1, by1, bx2, by2), radius=32, blur=24, offset_y=10, color=(155, 27, 27, 72))
    d = ImageDraw.Draw(im)
    yuvarlak_kose_ciz(d, (bx1, by1, bx2, by2), radius=32, dolgu=APP_CRIMSON_BRIGHT)
    d.text((bx1 + 34, by1 + 24 - hb[1]), h2, font=f_hook_2, fill="#FFFFFF")

    # Renkli Detay Kartları
    f_pill = font_al(FONT_UI, 38, agirlik=800)
    pill_specs = [
        ("Tane Tane Okunuşlu", "#FDF3DF", "#E4C482", "#7C4A03", "#B45309"),
        ("3’ü Bir Arada", "#FCEAE7", "#E9A9A1", APP_CRIMSON, APP_CRIMSON_BRIGHT),
        ("Bölüm Dakikalı", "#EEE9DF", "#CFC5B4", APP_INK, APP_CRIMSON),
    ]
    raw_widths = [int(d.textlength(t, font=f_pill)) + 96 for t, *_ in pill_specs]
    total_target_w, pill_gap = 1368, 22
    extra_each = max(0, (total_target_w - sum(raw_widths) - pill_gap * (len(pill_specs) - 1)) // len(pill_specs))
    px, py, ph = 100, 852, 92
    for idx_p, (p_txt, bg_c, bd_c, tx_c, chk_c) in enumerate(pill_specs):
        pw = raw_widths[idx_p] + extra_each if idx_p < len(pill_specs) - 1 else (100 + total_target_w) - px
        p_box = (px, py, px + pw, py + ph)
        add_soft_shadow(im, p_box, radius=26, blur=14, offset_y=5, color=(28, 22, 18, 22))
        d = ImageDraw.Draw(im)
        yuvarlak_kose_ciz(d, p_box, radius=26, dolgu=bg_c, kenarlik=bd_c, kenarlik_kalinlik=3)
        tw = int(d.textlength(p_txt, font=f_pill))
        cx_in = px + (pw - (42 + tw)) // 2
        draw_vector_check(d, cx_in + 12, py + ph // 2, 24, chk_c, width=5)
        d.text((cx_in + 40, py + 23), p_txt, font=f_pill, fill=tx_c)
        px += pw + pill_gap

    # 30 Adımlı Yatay Seri İlerleme Çubuğu (Her cüzde otomatik ilerler!)
    x1_c, y1_c, card_w, card_h = 100, 998, 1368, 250
    add_soft_shadow(im, (x1_c, y1_c, x1_c + card_w, y1_c + card_h), radius=34, blur=24, offset_y=10, color=(28, 22, 18, 26))
    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=34, fill=(255, 253, 249, 250), outline="#E6DEC8", width=2)

    # Sûre başlığı auto-fit
    pt_so = 27
    f_so = font_al(FONT_UI, pt_so, agirlik=800)
    so_upper = sure_ozet.upper()
    while cd.textlength(so_upper, font=f_so) > 760 and pt_so > 19:
        pt_so -= 1
        f_so = font_al(FONT_UI, pt_so, agirlik=800)
    cd.text((42, 34), so_upper, font=f_so, fill=APP_INK)

    hedef_txt = "HEDEF: 30 GÜNDE TAM HATİM"
    fh = font_al(FONT_UI, 24, agirlik=800)
    cd.text((card_w - 42 - cd.textlength(hedef_txt, font=fh), 36), hedef_txt, font=fh, fill=APP_CRIMSON)

    n_steps, bar_left, bar_right, step_gap, base_y2 = 30, 44, card_w - 44, 12, 186
    bar_w = ((bar_right - bar_left) - (n_steps - 1) * step_gap) / n_steps
    for idx in range(n_steps):
        day_no = idx + 1
        sbx1 = int(round(bar_left + idx * (bar_w + step_gap)))
        sbx2 = int(round(sbx1 + bar_w))
        if day_no == cuz_no:
            cd.rounded_rectangle([sbx1 - 2, 102, sbx2 + 2, base_y2 + 2], radius=10, fill=APP_CRIMSON_BRIGHT, outline="#F3C978", width=3)
            fl = font_al(FONT_UI, 20, agirlik=800)
            lbl = f"{day_no}. GÜN"
            lx_lbl = min(bar_right - cd.textlength(lbl, font=fl), max(bar_left, sbx1 + (sbx2 - sbx1) / 2 - cd.textlength(lbl, font=fl) / 2))
            if day_no < 26:
                cd.text((lx_lbl, 198), lbl, font=fl, fill=APP_CRIMSON)
        elif day_no < cuz_no:
            cd.rounded_rectangle([sbx1, 122, sbx2, base_y2], radius=9, fill=APP_CRIMSON)
        elif day_no == 30:
            cd.rounded_rectangle([sbx1, 110, sbx2, base_y2], radius=9, fill="#E8C77B", outline=APP_GOLD, width=2)
        else:
            by1 = 124 if (day_no % 5 == 0) else 136
            cd.rounded_rectangle([sbx1, by1, sbx2, base_y2], radius=8, fill="#DFD5C3" if (day_no % 5 == 0) else "#ECE5D8")
            if day_no in (10, 20) and abs(day_no - cuz_no) >= 3:
                fl_m = font_al(FONT_UI, 19, agirlik=700)
                ml = f"{day_no}. Cüz"
                cd.text((sbx1 + (sbx2 - sbx1) / 2 - cd.textlength(ml, font=fl_m) / 2, 198), ml, font=fl_m, fill="#94A3B8")
    fl_end = font_al(FONT_UI, 20, agirlik=800)
    end_lbl = "30. GÜN • HATİM"
    cd.text((bar_right - cd.textlength(end_lbl, font=fl_end), 198), end_lbl, font=fl_end, fill=APP_CRIMSON if cuz_no == 30 else APP_GOLD)
    im.alpha_composite(card, (x1_c, y1_c))

    # Sağ Canlı Karaoke Önizleme Kartı (Sıfır Taşmalı Cam Kutu)
    add_soft_shadow(im, (rx1, ry1, rx2, ry2), radius=48, blur=36, offset_y=14, color=(28, 22, 18, 34))
    d = ImageDraw.Draw(im)
    yuvarlak_kose_ciz(d, (rx1, ry1, rx2, ry2), radius=48, dolgu="#FFFFFF", kenarlik="#E6DEC8", kenarlik_kalinlik=3)
    yuvarlak_kose_ciz(d, (rx1 + 44, ry1 + 48, rx2 - 44, ry1 + 126), radius=20, dolgu=APP_CRIMSON_SOFT)
    draw_vector_play(d, rx1 + 88, ry1 + 87, 22, APP_CRIMSON)
    d.text((rx1 + 118, ry1 + 67), "KELİME TAKİPLİ CANLI TİLAVET", font=font_al(FONT_UI, 29, agirlik=800), fill=APP_CRIMSON)

    # Sağ kart karaoke (gerçek mürekkep sınırlarıyla tam sarılı cam kutu)
    cx_r, cy_r, scale_r = (rx1 + rx2) // 2, 525, 0.95
    pt_a, pt_t = int(162 * scale_r), int(54 * scale_r)
    f_an, f_ab = font_al(FONT_ARAPCA_NORMAL, pt_a), font_al(FONT_ARAPCA_BOLD, pt_a)
    f_tn, f_tb = font_al(FONT_UI, pt_t, agirlik=600), font_al(FONT_UI, pt_t, agirlik=800)
    words_ar = ["رَبَّنَا", "تَقَبَّلْ", "مِنَّا"]
    boxes = []
    for idx, w in enumerate(words_ar):
        gw = arapca_hazirla(w)
        bb = d.textbbox((0, 0), gw, font=f_ab if idx == 1 else f_an)
        boxes.append((gw, bb[2] - bb[0], bb[0], bb[1], bb[3]))
    gap_r = int(58 * scale_r)
    cur_x = cx_r + (sum(b[1] for b in boxes) + 2 * gap_r) // 2
    mid_top, mid_bot = boxes[1][3], boxes[1][4]
    ay = cy_r - (mid_top + mid_bot) // 2
    for idx, (gw, ww, x_off, y_t, y_b) in enumerate(boxes):
        cur_x -= ww
        if idx == 0:
            d.text((cur_x - x_off, ay), gw, font=f_an, fill=APP_INK)
        elif idx == 2:
            d.text((cur_x - x_off, ay), gw, font=f_an, fill=APP_MUTED)
        else:
            pad_x, pad_y = int(38 * scale_r), int(30 * scale_r)
            gx1, gy1, gx2, gy2 = cur_x - pad_x, ay + y_t - pad_y, cur_x + ww + pad_x, ay + y_b + pad_y
            hl = Image.new("RGBA", (gx2 - gx1, gy2 - gy1), (0, 0, 0, 0))
            ImageDraw.Draw(hl).rounded_rectangle([0, 0, hl.width - 1, hl.height - 1], radius=34, fill=(184, 37, 43, 20), outline=(212, 128, 122, 170), width=3)
            im.alpha_composite(hl, (gx1, gy1))
            c_pad = 24
            cw_a, ch_a = ww + c_pad * 2, (y_b - y_t) + c_pad * 2
            ig = Image.new("RGBA", (cw_a, ch_a), (0, 0, 0, 0))
            ir = Image.new("RGBA", (cw_a, ch_a), (0, 0, 0, 0))
            ImageDraw.Draw(ig).text((c_pad - x_off, c_pad - y_t), gw, font=f_ab, fill=APP_MUTED)
            ImageDraw.Draw(ir).text((c_pad - x_off, c_pad - y_t), gw, font=f_ab, fill=APP_CRIMSON_BRIGHT)
            px_p, py_p = cur_x - c_pad, ay + y_t - c_pad
            im.paste(ig, (px_p, py_p), ig)
            sp_x = c_pad + (ww - int(ww * 0.66))
            im.paste(ir.crop((sp_x, 0, cw_a, ch_a)), (px_p + sp_x, py_p), ir.crop((sp_x, 0, cw_a, ch_a)))
            d = ImageDraw.Draw(im)
            d.line([(px_p + sp_x, gy1 + 14), (px_p + sp_x, gy2 - 14)], fill=APP_CRIMSON_BRIGHT, width=5)
            d.ellipse([px_p + sp_x - 9, gy1 + 6, px_p + sp_x + 9, gy1 + 24], fill=APP_GOLD)
        cur_x -= gap_r

    ty = ay + mid_bot + int(64 * scale_r)
    tr_ws = ["rabbenâ", "tekabbel", "minnâ"]
    tbx = [(tw, d.textbbox((0, 0), tw, font=f_tb if i == 1 else f_tn)[2] - d.textbbox((0, 0), tw, font=f_tb if i == 1 else f_tn)[0], d.textbbox((0, 0), tw, font=f_tb if i == 1 else f_tn)[0]) for i, tw in enumerate(tr_ws)]
    t_gap = int(42 * scale_r)
    tx = cx_r - (sum(x[1] for x in tbx) + 2 * t_gap) // 2
    for idx, (tw, ww, x_off) in enumerate(tbx):
        if idx == 0:
            d.text((tx - x_off, ty), tw, font=f_tn, fill=APP_INK)
        elif idx == 2:
            d.text((tx - x_off, ty), tw, font=f_tn, fill=APP_MUTED)
        else:
            ig = Image.new("RGBA", (ww + 16, int(92 * scale_r)), (0, 0, 0, 0))
            ir = Image.new("RGBA", (ww + 16, int(92 * scale_r)), (0, 0, 0, 0))
            ImageDraw.Draw(ig).text((-x_off, 0), tw, font=f_tb, fill=APP_MUTED)
            ImageDraw.Draw(ir).text((-x_off, 0), tw, font=f_tb, fill=APP_CRIMSON_BRIGHT)
            im.paste(ig, (tx, ty), ig)
            im.paste(ir.crop((0, 0, int(ww * 0.66), ir.height)), (tx, ty), ir.crop((0, 0, int(ww * 0.66), ir.height)))
            d = ImageDraw.Draw(im)
        tx += ww + t_gap

    yuvarlak_kose_ciz(d, (rx1 + 44, 916, rx2 - 44, 1164), radius=34, dolgu=APP_CRIMSON)
    fm = font_al(FONT_BASLIK, 52, agirlik=700)
    m1, m2 = "“Ey Rabbimiz,", "bizden kabul buyur!”"
    d.text((cx_r - d.textlength(m1, font=fm) / 2, 962), m1, font=fm, fill="#FFF8F5")
    d.text((cx_r - d.textlength(m2, font=fm) / 2, 1040), m2, font=fm, fill="#FFFFFF")

    sub_r = "ARAPÇA  •  OKUNUŞ  •  ELMALILI MEALİ"
    fsr = font_al(FONT_UI, 27, agirlik=800)
    d.text((cx_r - d.textlength(sub_r, font=fsr) / 2, 1224), sub_r, font=fsr, fill=APP_SLATE)

    cikti_yolu.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS).save(cikti_yolu, quality=96)
    return cikti_yolu


# ==============================================================================
# TAM CÜZ SES HAZIRLAMA, MP4 CHAPTER METADATA VE HIZLI FFMPEG VİDEO MOTORU
# ==============================================================================
HATIM_SES_CACHE = KOK_DIZIN / "data" / "sesler" / "hatim"


def _sure_sesi_indir(sure_no: int) -> Path:
    """Sûrenin kesintisiz stüdyo MP3 kaydını (Mişari Râşid) yerel önbelleğe indirir."""
    HATIM_SES_CACHE.mkdir(parents=True, exist_ok=True)
    hedef = HATIM_SES_CACHE / f"sure_{sure_no}.mp3"
    if hedef.exists() and hedef.stat().st_size > 10_000:
        return hedef
    sz = _sure_zaman_yukle(sure_no)
    url = sz.get("audio_url") or f"https://download.quranicaudio.com/qdc/mishari_al_afasy/murattal/{sure_no}.mp3"
    import requests

    tmp = hedef.with_suffix(".mp3.part")
    log.info("Hatim sûre sesi indiriliyor: Sûre %d -> %s", sure_no, hedef)
    with requests.get(url, headers={"User-Agent": "EzanPlus/1.0"}, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f_out:
            for chunk in resp.iter_content(chunk_size=262_144):
                if chunk:
                    f_out.write(chunk)
    tmp.replace(hedef)
    return hedef


def cuz_sesini_hazirla(
    cuz_no: int,
    cizelge: List[Dict[str, Any]],
    hedef_m4a: Path,
    max_sure_sn: Optional[float] = None,
) -> Path:
    """
    Cüz içindeki sûre aralıklarını kesintisiz tam-sûre MP3'lerden milisaniye hassasiyetle
    dilimleyip tek bir senkron ses dosyasında (sıfır kümülatif kayma) birleştirir.
    """
    hedef_m4a.parent.mkdir(parents=True, exist_ok=True)
    ff = imageio_ffmpeg.get_ffmpeg_exe()

    # Ardışık sûre bloklarını (sure_no, start_ms, end_ms) olarak grupla
    bloklar: List[Tuple[int, float, float]] = []
    for a in cizelge:
        if max_sure_sn is not None and a["global_start"] >= max_sure_sn:
            break
        s_no = int(a["sure_no"])
        s_ms = float(a["audio_start_ms"])
        e_ms = float(a["audio_end_ms"])
        if max_sure_sn is not None and a["global_end"] > max_sure_sn:
            e_ms = s_ms + max(50.0, (max_sure_sn - a["global_start"]) * 1000.0)
        if bloklar and bloklar[-1][0] == s_no and abs(bloklar[-1][2] - s_ms) < 50.0:
            bloklar[-1] = (s_no, bloklar[-1][1], e_ms)
        else:
            bloklar.append((s_no, s_ms, e_ms))

    cmd = [ff, "-y"]
    filter_parts = []
    for idx, (s_no, s_ms, e_ms) in enumerate(bloklar):
        mp3_path = _sure_sesi_indir(s_no)
        cmd.extend(["-i", str(mp3_path)])
        filter_parts.append(
            f"[{idx}:a]atrim=start={s_ms / 1000.0:.3f}:end={e_ms / 1000.0:.3f},asetpts=PTS-STARTPTS[a{idx}]"
        )
    concat_inputs = "".join(f"[a{i}]" for i in range(len(bloklar)))
    filter_complex = ";".join(filter_parts) + f";{concat_inputs}concat=n={len(bloklar)}:v=0:a=1[aout]"
    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[aout]",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        str(hedef_m4a),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return hedef_m4a


def _ffmetadata_olustur(cuz_no: int, bolumler: List[Dict[str, Any]], meta_yolu: Path, max_sure_sn: Optional[float] = None) -> Path:
    """MP4 içine yerel oynatıcı (QuickTime/VLC/YouTube) chapter işaretçileri gömmek için FFMETADATA üretir."""
    lines = [
        ";FFMETADATA1",
        f"title=Kur'an-ı Kerim {cuz_no}. Cüz - Anlayarak Hatim Serisi",
        "artist=Ezan Plus • Şeyh Mişari Râşid el-Afâsî",
        "",
    ]
    for b in bolumler:
        if max_sure_sn is not None and b["bas"] >= max_sure_sn:
            break
        start_ms = int(round(b["bas"] * 1000))
        end_s = min(b["bit"], max_sure_sn) if max_sure_sn is not None else b["bit"]
        end_ms = max(start_ms + 100, int(round(end_s * 1000)))
        baslik = f"{b['kod']} • {b['tam_ad']}".replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
        lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={end_ms}",
            f"title={baslik}",
            "",
        ])
    meta_yolu.write_text("\n".join(lines), encoding="utf-8")
    return meta_yolu


def _sayfa_gecis_zamanlari(araliklar: List[Tuple[int, int]], zamanlar: List[Tuple[int, float, float]], dur_s: float) -> List[Tuple[float, float]]:
    """Her sayfanın zaman kilitli (snapback/ghosting sıfır) [bas, bit] pencerelerini hesaplar."""
    if len(araliklar) <= 1:
        return [(0.0, dur_s)]
    gecisler: List[Tuple[float, float]] = []
    prev_end = 0.0
    for p_i, (w_s, w_e) in enumerate(araliklar):
        if p_i == len(araliklar) - 1:
            gecisler.append((prev_end, dur_s))
        else:
            # Sonraki sayfanın ilk kelimesinin ilk okunuş anını bul
            next_starts = [s for w_idx, s, _ in zamanlar if w_idx >= w_e]
            cur_ends = [e for w_idx, _, e in zamanlar if w_s <= w_idx < w_e]
            t_cut = next_starts[0] if next_starts else (cur_ends[-1] if cur_ends else dur_s * ((p_i + 1) / len(araliklar)))
            t_cut = max(prev_end + 0.3, min(dur_s - 0.3, t_cut))
            gecisler.append((prev_end, t_cut))
            prev_end = t_cut
    return gecisler


def _aktif_kelime_bul(local_t: float, zamanlar: List[Tuple[int, float, float]]) -> Tuple[int, float]:
    """50 ms yayın avansıyla (t_eval = local_t + 0.05) aktif kelime indeksini ve dolum oranını [0..1] döner."""
    t_eval = local_t + 0.05
    if not zamanlar:
        return 0, 0.0
    if t_eval < zamanlar[0][1]:
        return zamanlar[0][0], 0.0
    last_w = zamanlar[0][0]
    for w_idx, s_s, e_s in zamanlar:
        if s_s <= t_eval <= e_s:
            prog = (t_eval - s_s) / max(0.05, e_s - s_s)
            return w_idx, min(1.0, max(0.0, prog))
        if t_eval > e_s:
            last_w = w_idx
    return last_w, 1.0


def _render_chunk_worker(args: Tuple[Any, ...]) -> str:
    """Paralel 4K/1080p render işçisi: [f_start..f_end) kare aralığını kendi MP4 parçasına yazar."""
    (
        chunk_idx,
        cuz_no,
        cizelge,
        bolumler,
        toplam_sn,
        f_start,
        f_end,
        fps,
        scale,
        use_vt,
        out_chunk_path,
    ) = args

    W, H = W16 * scale, H16 * scale
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    if use_vt:
        bv, maxr = ("14000k", "18000k") if scale >= 2 else ("4500k", "6500k")
        v_codec_args = ["-c:v", "h264_videotoolbox", "-b:v", bv, "-maxrate", maxr, "-g", str(fps * 2), "-allow_sw", "1"]
    else:
        crf = "19" if scale >= 2 else "20"
        v_codec_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-g", str(fps * 2)]

    ff_cmd = [
        ff, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        *v_codec_args,
        "-pix_fmt", "yuv420p",
        "-an",
        str(out_chunk_path),
    ]

    base_cerceve = _statik_cerceve_ciz(cuz_no, scale=scale)
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    aktif_ayet_idx = 0
    t_init = f_start / float(fps)
    while aktif_ayet_idx + 1 < len(cizelge) and t_init >= cizelge[aktif_ayet_idx]["global_end"]:
        aktif_ayet_idx += 1

    cached_ayet_idx = -1
    sayfalar: List[Hatim16x9Sayfa] = []
    araliklar: List[Tuple[int, int]] = []
    zamanlar: List[Tuple[int, float, float]] = []
    gecisler: List[Tuple[float, float]] = []

    try:
        assert proc.stdin is not None
        for f_i in range(f_start, f_end):
            t_glob = f_i / float(fps)
            while aktif_ayet_idx + 1 < len(cizelge) and t_glob >= cizelge[aktif_ayet_idx]["global_end"]:
                aktif_ayet_idx += 1

            rec = cizelge[aktif_ayet_idx]
            if aktif_ayet_idx != cached_ayet_idx:
                sayfalar, araliklar, zamanlar = ayet_sayfalarini_kur(base_cerceve, cuz_no, rec, bolumler, scale=scale)
                gecisler = _sayfa_gecis_zamanlari(araliklar, zamanlar, rec["duration"])
                cached_ayet_idx = aktif_ayet_idx

            local_t = max(0.0, t_glob - rec["global_start"])
            w_idx, w_prog = _aktif_kelime_bul(local_t, zamanlar)

            active_p = 0
            for pi, (ts, te) in enumerate(gecisler):
                if ts <= local_t < te or pi == len(gecisler) - 1:
                    active_p = pi
                    break

            frame = sayfalar[active_p].kare_ciz(t_glob, toplam_sn, w_idx, w_prog)
            if active_p > 0:
                t_page_start = gecisler[active_p][0]
                dt = local_t - t_page_start
                if 0.0 <= dt < 0.45:
                    prev_frame = sayfalar[active_p - 1].kare_ciz(t_glob, toplam_sn, araliklar[active_p - 1][1] - 1, 1.0)
                    frame = Image.blend(prev_frame, frame, dt / 0.45)

            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"Chunk {chunk_idx} FFmpeg hatası (kod {ret}): {stderr_out[-600:]}")
    except Exception:
        proc.kill()
        raise

    return str(out_chunk_path)


def hatim_cuz_videosu_uret(
    cuz_no: int,
    cikti_dizini: Optional[Path] = None,
    fps: int = FPS_HATIM,
    max_sure_sn: Optional[float] = None,
    dosya_oneki: Optional[str] = None,
    cozunurluk: str = "4k",
    workers: int = 3,
) -> Dict[str, Any]:
    """
    Belirtilen cüz (1..30) için Doğal 4K (3840x2160) veya Full HD (1920x1080) 16:9 Hatim MP4
    videosunu (çok çekirdekli paralel render + gömülü MP4 chapter + senkron Mişari Râşid sesi),
    1280x720 YouTube kapağını ve emojisiz YouTube Chapter açıklamasını üretir.
    """
    from concurrent.futures import ProcessPoolExecutor

    scale = 2 if str(cozunurluk).lower().strip() in ("4k", "2160p", "uhd") else 1
    res_tag = "4k" if scale == 2 else "1080p"

    hedef_dir = cikti_dizini or (CIKTI_DIZINI / "hatim_16_9" / f"cuz_{cuz_no:02d}")
    hedef_dir.mkdir(parents=True, exist_ok=True)
    onek = dosya_oneki or (f"cuz_{cuz_no:02d}_onizleme_{res_tag}" if max_sure_sn else f"cuz_{cuz_no:02d}_tam_{res_tag}")

    # 0. Cüzdeki sûre MP3'lerini önce yerel önbelleğe al (gerçek EOF süreleri çizelgeye işlensin)
    for s_no in sorted({int(a["sure_no"]) for a in kuran_db.cuz_ayetleri_getir(cuz_no)}):
        _sure_sesi_indir(s_no)

    cizelge, toplam_sn = cuz_zaman_cizelgesi_kur(cuz_no)
    bolumler = cuz_bolumlerini_hesapla(cuz_no, cizelge)
    render_sure = min(toplam_sn, max_sure_sn) if max_sure_sn is not None else toplam_sn

    # 1. Kapak + YouTube Açıklama (Chapters) + FFMETADATA
    kapak_yolu = hedef_dir / f"{onek}_kapak_1280x720.png"
    hatim_kapak_uret(cuz_no, kapak_yolu, cizelge=cizelge)

    aciklama_metin = youtube_aciklama_olustur(cuz_no, bolumler, cizelge)
    aciklama_yolu = hedef_dir / f"{onek}_youtube_aciklama.txt"
    aciklama_yolu.write_text(aciklama_metin, encoding="utf-8")

    meta_yolu = hedef_dir / f"{onek}_chapters.ffmeta"
    _ffmetadata_olustur(cuz_no, bolumler, meta_yolu, max_sure_sn=render_sure)

    # 2. Senkron Kesintisiz Ses Hazırlığı
    ses_yolu = hedef_dir / f"{onek}_ses.m4a"
    cuz_sesini_hazirla(cuz_no, cizelge, ses_yolu, max_sure_sn=render_sure)

    # 3. Çok Çekirdekli Paralel Video Render + Kayıpsız FFmpeg Birleştirme (Concat)
    video_yolu = hedef_dir / f"{onek}.mp4"
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    enc_out = subprocess.check_output([ff, "-encoders"], text=True, stderr=subprocess.DEVNULL)
    use_vt = "h264_videotoolbox" in enc_out

    toplam_kare = int(math.ceil(render_sure * fps))
    eff_workers = max(1, min(int(workers), 4)) if toplam_kare >= fps * 8 else 1

    chunk_paths: List[Path] = []
    tasks = []
    base_len = toplam_kare // eff_workers
    for wi in range(eff_workers):
        f_s = wi * base_len
        f_e = toplam_kare if wi == eff_workers - 1 else (wi + 1) * base_len
        cp = hedef_dir / f".{onek}_chunk_{wi:02d}.mp4"
        chunk_paths.append(cp)
        tasks.append((wi, cuz_no, cizelge, bolumler, toplam_sn, f_s, f_e, fps, scale, use_vt, str(cp)))

    try:
        if eff_workers == 1:
            _render_chunk_worker(tasks[0])
        else:
            with ProcessPoolExecutor(max_workers=eff_workers) as pool:
                list(pool.map(_render_chunk_worker, tasks))

        concat_txt = hedef_dir / f".{onek}_concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{cp.resolve().as_posix()}'" for cp in chunk_paths) + "\n",
            encoding="utf-8",
        )
        stitch_cmd = [
            ff, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(ses_yolu),
            "-i", str(meta_yolu),
            "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "2",
            "-c", "copy",
            "-movflags", "+faststart",
            "-shortest",
            str(video_yolu),
        ]
        subprocess.run(stitch_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    finally:
        for cp in chunk_paths:
            if cp.exists():
                cp.unlink()
        concat_txt_p = hedef_dir / f".{onek}_concat.txt"
        if concat_txt_p.exists():
            concat_txt_p.unlink()

    # 4. Otomatik MP4 Son Kontrol Kapısı (Post-Render QA Gate)
    qa_info = _mp4_son_kontrol(
        video_yolu=video_yolu,
        hedef_cozunurluk=f"{W16 * scale}x{H16 * scale}",
        hedef_sure_sn=render_sure,
        hedef_bolum_sayisi=len(bolumler) if max_sure_sn is None else 1,
    )

    return {
        "cuz_no": cuz_no,
        "video_yolu": video_yolu,
        "kapak_yolu": kapak_yolu,
        "aciklama_yolu": aciklama_yolu,
        "meta_yolu": meta_yolu,
        "sure_sn": round(render_sure, 2),
        "toplam_cuz_sn": toplam_sn,
        "bolumler": bolumler,
        "cozunurluk": f"{W16 * scale}x{H16 * scale}",
        "workers": eff_workers,
        "encoder": "h264_videotoolbox" if use_vt else "libx264",
        "qa": qa_info,
    }


def _mp4_son_kontrol(
    video_yolu: Path,
    hedef_cozunurluk: str,
    hedef_sure_sn: float,
    hedef_bolum_sayisi: int,
) -> Dict[str, Any]:
    """Oluşan MP4'ü yükleme öncesi çözünürlük, ses akışı, süre ve chapter açısından doğrular."""
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    r = subprocess.run([ff, "-i", str(video_yolu)], capture_output=True, text=True)
    stderr = r.stderr or ""
    hatalar: List[str] = []

    if hedef_cozunurluk not in stderr:
        hatalar.append(f"Beklenen çözünürlük ({hedef_cozunurluk}) bulunamadı")
    if "Audio: aac" not in stderr:
        hatalar.append("AAC ses akışı bulunamadı")
    chapter_sayisi = len(re.findall(r"Chapter #0:\d+:", stderr))
    if chapter_sayisi < hedef_bolum_sayisi:
        hatalar.append(f"Chapter sayısı eksik ({chapter_sayisi} < {hedef_bolum_sayisi})")

    gercek_sure_sn = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if not m_dur:
        hatalar.append("MP4 süresi okunamadı")
    else:
        gercek_sure_sn = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
        if abs(gercek_sure_sn - hedef_sure_sn) > 0.8:
            hatalar.append(f"Süre sapması tespit edildi (gerçek={gercek_sure_sn:.2f}s, hedef={hedef_sure_sn:.2f}s)")

    if hatalar:
        raise RuntimeError("MP4 Son Kontrol (QA) başarısız: " + " | ".join(hatalar))

    return {
        "cozunurluk": hedef_cozunurluk,
        "gercek_sure_sn": round(gercek_sure_sn, 2),
        "sure_farki_ms": round(abs(gercek_sure_sn - hedef_sure_sn) * 1000.0, 1),
        "chapter_sayisi": chapter_sayisi,
        "durum": "GECTI",
    }
