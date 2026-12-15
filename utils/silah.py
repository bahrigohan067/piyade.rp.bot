# -*- coding: utf-8 -*-
"""Silah adı normalizasyonu ve tam eşleşmeli envanter silah denetimi."""

import re
import unicodedata
from typing import Optional


def norm(s) -> str:
    """Silah veya eşya adını ASCII, küçük harf ve tek boşluklu biçime dönüştürür."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def eslesen_envanter_silahi(er_lc_silah: str, envanter: dict, eslesme: dict) -> Optional[str]:
    """Envanterde bu silaha karşılık gelen bir eşya varsa adını döndürür, yoksa None.
    Sadece TAM eşleşme (alt dize yok): 'M4' ile 'M4A1' karışmasın."""
    hedef_norm = norm(er_lc_silah)
    if not hedef_norm:
        return None
    hedefler = {hedef_norm}
    for anahtar, liste in (eslesme or {}).items():
        if norm(anahtar) == hedef_norm and isinstance(liste, list):
            hedefler.update(norm(x) for x in liste if x)
    for ad, adet in (envanter or {}).items():
        if isinstance(adet, int) and not isinstance(adet, bool) and adet > 0 and norm(ad) in hedefler:
            return ad
    return None
