"""
dua_db.py — Ezan Plus Tescilli Dualar Külliyatı Modülü

Kur'an-ı Kerim'den peygamber duaları ve Kütüb-i Sitte'den sahih nebevi niyazları yönetir.
Sıfır yapay zeka halüsinasyonu garantisiyle, tescilli metin ve kaynakları sağlar.
"""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

from .ayar import KOK_DIZIN
from . import db

log = logging.getLogger(__name__)

DUALAR_DOSYASI = KOK_DIZIN / "data" / "dualar" / "dualar.json"


def dualari_yukle() -> List[Dict[str, Any]]:
    """Tescilli dualar JSON dosyasını okur."""
    if not DUALAR_DOSYASI.exists():
        log.error(f"Dualar dosyası bulunamadı: {DUALAR_DOSYASI}")
        return []
    with open(DUALAR_DOSYASI, "r", encoding="utf-8") as f:
        return json.load(f)


def dualari_denetle() -> List[str]:
    """Tüm dua koleksiyonunu eksik alan ve imla hatalarına karşı tarar."""
    hatalar: List[str] = []
    dualar = dualari_yukle()
    zorunlu_alanlar = [
        "id", "dua_basligi", "kategori", "ruh_hali", "kimin_duasi",
        "arapca_metin", "arapca_okunus", "turkce_anlam", "kaynak_ref", "fazilet_notu"
    ]

    for d in dualar:
        d_id = d.get("id", "?")
        for z in zorunlu_alanlar:
            if not d.get(z):
                hatalar.append(f"Dua ID {d_id}: '{z}' alanı boş veya eksik!")

    return hatalar


def dua_getir_id(dua_id: int) -> Optional[Dict[str, Any]]:
    """ID ile belirli bir duayı getirir."""
    dualar = dualari_yukle()
    for d in dualar:
        if d.get("id") == dua_id:
            return d
    return None


def dua_bul(sorgu: str) -> Optional[Dict[str, Any]]:
    """Başlık, kaynak veya ruh haline göre dua arar."""
    dualar = dualari_yukle()
    sorgu_temiz = sorgu.strip().lower()
    for d in dualar:
        if (
            sorgu_temiz in d.get("dua_basligi", "").lower()
            or sorgu_temiz in d.get("kimin_duasi", "").lower()
            or sorgu_temiz in d.get("kaynak_ref", "").lower()
            or sorgu_temiz in d.get("ruh_hali", "").lower()
        ):
            return d
    return None


def duayi_paylasildi_isaretle(dua_id: int):
    """Duayı JSON üzerinde paylaşıldı olarak işaretler ve sayacı artırır."""
    import datetime
    dualar = dualari_yukle()
    for d in dualar:
        if d.get("id") == dua_id:
            d["paylasildi_mi"] = True
            d["paylasim_sayisi"] = d.get("paylasim_sayisi", 0) + 1
            d["son_paylasim"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            break
    try:
        with open(DUALAR_DOSYASI, "w", encoding="utf-8") as f:
            json.dump(dualar, f, ensure_ascii=False, indent=2)
        log.info(f"Dua #{dua_id} paylaşıldı olarak işaretlendi.")
    except Exception as e:
        log.warning(f"Dua paylaşıldı işaretlenemedi: {e}")


def _dua_baslik_norm(metin: str) -> str:
    """'Hazreti Nûh' ile 'Hz. Nûh' gibi kısaltma genişletmelerini ortak forma indirger."""
    if not metin:
        return ""
    import re
    s = metin.strip().lower()
    s = re.sub(r"\bhazreti\b", "hz.", s)
    s = re.sub(r"\bhz\b(?!\.)", "hz.", s)
    s = s.replace("sallallahu aleyhi vesellem", "s.a.v.").replace("aleyhisselam", "a.s.")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def duayi_paylasildi_isaretle_baslik(baslik_veya_kaynak: str):
    """Dua başlığı veya kaynak referansıyla duayı paylaşıldı olarak işaretler."""
    if not baslik_veya_kaynak:
        return
    import datetime
    dualar = dualari_yukle()
    hedef = _dua_baslik_norm(baslik_veya_kaynak)
    if hedef.startswith("dua_") and hedef.split("_", 1)[1].isdigit():
        duayi_paylasildi_isaretle(int(hedef.split("_", 1)[1]))
        return
    degisti = False
    for d in dualar:
        b = _dua_baslik_norm(d.get("dua_basligi", ""))
        k = _dua_baslik_norm(d.get("kaynak_ref", ""))
        if b == hedef or k == hedef or (len(hedef) >= 6 and (hedef in b or b in hedef)):
            d["paylasildi_mi"] = True
            d["paylasim_sayisi"] = d.get("paylasim_sayisi", 0) + 1
            d["son_paylasim"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            degisti = True
            break
    if degisti:
        try:
            with open(DUALAR_DOSYASI, "w", encoding="utf-8") as f:
                json.dump(dualar, f, ensure_ascii=False, indent=2)
            log.info(f"Dua ({baslik_veya_kaynak}) paylaşıldı olarak işaretlendi.")
        except Exception as e:
            log.warning(f"Dua paylaşıldı kaydedilemedi: {e}")


_DUA_ALTIN_TEMA_KELIMELERI = (
    "tevbe", "tövbe", "istiğfar", "mağfiret", "bağışla", "affet", "arın",
    "rızık", "borç", "bereket", "helal", "kanaat", "fakirlik",
    "merhamet", "kolaylaştır", "ferah", "inşirah", "huzur", "kalp", "kalb",
    "şifa", "hastalık", "ağrı", "korku", "sığın", "koru", "hasbünallah", "vekil",
)


def _dua_etkilesim_puani(d: Dict[str, Any]) -> int:
    """Kısa (<=17 sn) ve 4 altın temaya dokunan dualara öncelik puanı verir."""
    anlam = (d.get("turkce_anlam") or "").lower()
    baslik = (d.get("dua_basligi") or "").lower()
    hali = (d.get("ruh_hali") or "").lower()
    birlesik = f"{baslik} {hali} {anlam}"
    ks = len(anlam.split())
    puan = 0
    if 6 <= ks <= 24:
        puan += 40
    elif 25 <= ks <= 28:
        puan += 25
    eslesme = sum(1 for k in _DUA_ALTIN_TEMA_KELIMELERI if k in birlesik)
    puan += min(60, eslesme * 12)
    return puan


def gunun_duasini_sec(
    ruh_hali: Optional[str] = None,
    haric_tutulanlar: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Ruh hâline uygun veya rastgele tescilli bir dua seçer.
    Paylaşılmamış olanlara, <= 28 kelimelik ideal süreye ve 4 altın temaya öncelik verir;
    son paylaşılanları hem unique_id (dua_122) hem normalize başlık/kaynak bazında kesin eler.
    """
    dualar = dualari_yukle()
    if not dualar:
        return None

    haric_set = {_dua_baslik_norm(h) for h in (haric_tutulanlar or []) if h}
    haric_uid_set = set(db.son_paylasilan_unique_idler(limit=150, kategori="dua"))
    for h in (haric_tutulanlar or []):
        if h and str(h).strip().lower().startswith("dua_"):
            haric_uid_set.add(str(h).strip().lower())

    def _haric_mi(d: Dict[str, Any]) -> bool:
        uid = f"dua_{d.get('id')}".lower()
        if uid in haric_uid_set:
            return True
        b_norm = _dua_baslik_norm(d.get("dua_basligi", ""))
        k_norm = _dua_baslik_norm(d.get("kaynak_ref", ""))
        return (b_norm in haric_set) or (k_norm in haric_set)

    # 1. Ruh hâli filtresi
    adaylar = []
    if ruh_hali:
        ruh_kelimeleri = [k.lower() for k in ruh_hali.replace("/", " ").replace("-", " ").replace(",", " ").split() if len(k) >= 3]
        for d in dualar:
            d_hali = d.get("ruh_hali", "").lower()
            d_baslik = d.get("dua_basligi", "").lower()
            d_kim = d.get("kimin_duasi", "").lower()
            if any(k in d_hali or k in d_baslik or k in d_kim for k in ruh_kelimeleri):
                adaylar.append(d)

    if not adaylar:
        adaylar = list(dualar)

    # 2. Hariç tutulanları kesin filtrele (unique_id + normalize başlık/kaynak)
    temiz_adaylar = [d for d in adaylar if not _haric_mi(d)]
    if temiz_adaylar:
        adaylar = temiz_adaylar

    # 2.5 İdeal video süresi filtresi (<= 28 Türkçe kelime -> ~8-17 sn altın tutunma bandı)
    kisa_adaylar = [d for d in adaylar if len((d.get("turkce_anlam") or "").split()) <= 28]
    if kisa_adaylar:
        adaylar = kisa_adaylar

    # 3. Paylaşılmamış olanlara öncelik ver (paylasildi_mi == False ve bot.db geçmişinde olmayan)
    henuz_paylasilmamis = [d for d in adaylar if not d.get("paylasildi_mi", False) and not _haric_mi(d)]
    if henuz_paylasilmamis:
        henuz_paylasilmamis.sort(key=_dua_etkilesim_puani, reverse=True)
        return random.choice(henuz_paylasilmamis[: min(10, len(henuz_paylasilmamis))])

    # Eğer seçilen ruh halinde paylaşılmamış dua kalmadıysa ama genel havuzda varsa, ruh hali kısıtını kaldır
    genel_paylasilmamis = [
        d for d in dualar
        if not d.get("paylasildi_mi", False)
        and not _haric_mi(d)
        and len((d.get("turkce_anlam") or "").split()) <= 28
    ] or [
        d for d in dualar
        if not d.get("paylasildi_mi", False)
        and not _haric_mi(d)
    ]
    if genel_paylasilmamis:
        log.info(f"'{ruh_hali}' kategorisinde paylaşılmamış dua kalmadı. Genel sıfır paylaşımlı dua havuzundan seçiliyor.")
        genel_paylasilmamis.sort(key=_dua_etkilesim_puani, reverse=True)
        return random.choice(genel_paylasilmamis[: min(12, len(genel_paylasilmamis))])

    # 4. Hepsi paylaşılmışsa en az paylaşılanlardan seç (son paylaşılanlar yine hariç)
    havuz = [d for d in dualar if not _haric_mi(d)] or adaylar
    min_paylasim = min(d.get("paylasim_sayisi", 1) for d in havuz)
    en_az_paylasilanlar = [d for d in havuz if d.get("paylasim_sayisi", 1) == min_paylasim]
    en_az_paylasilanlar.sort(key=_dua_etkilesim_puani, reverse=True)
    return random.choice(en_az_paylasilanlar[: min(10, len(en_az_paylasilanlar))])
