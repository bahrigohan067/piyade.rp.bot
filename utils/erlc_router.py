# -*- coding: utf-8 -*-
"""
ER:LC oyun içi ";" komut kayıt, ayrıştırma ve dağıtım yönlendiricisi (router).
"""

import asyncio
import logging
import math
import os
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from utils.erlc_komut import KomutKuyrugu, varsayilan_kuyruk

log = logging.getLogger("erlc.router")

TR = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")

# Tekrar gelen webhook paketlerini 60 saniye boyunca süzmek için önbellek
# Anahtar: (roblox_id, ham_metin, zaman_anahtar) -> görülme monotonic zamanı
_GORULEN_PAKETLER: Dict[Tuple[int, str, int], float] = {}
TEKRAR_SURESI = 60.0

# Oyuncu başına komut bekleme süresi takibi
# Anahtar: (roblox_id, komut_adi) -> son çalıştırılma monotonic zamanı
_SON_KULLANIM: Dict[Tuple[int, str], float] = {}

# DEBUG_WEBHOOK=1 açıkken yalnızca ilk 5 paketin alan adları ve metni loglanır
_DEBUG_PAKET_SAYACI = 0
_DEBUG_PAKET_LIMITI = 5


def ascii_ad(s: str) -> str:
    # ";ilkyardım" ve ";ilkyardim" aynı komut olsun
    return (s or "").translate(TR).lower().replace("\u0307", "")


@dataclass
class Ctx:
    bot: object
    roblox_ad: str
    roblox_id: int
    args: List[str]
    ham: str            # webhook mesajının ham metni


@dataclass
class Komut:
    ad: str
    isleyici: Callable[[Ctx], Awaitable[None]]
    bekleme: int = 10   # saniye, oyuncu başına


KOMUTLAR: Dict[str, Komut] = {}


def komut(ad: str, *takma: str, bekleme: int = 10):
    """Bir async fonksiyonu ER:LC ";" komutu olarak KOMUTLAR tablosuna kaydeder."""
    def sarmal(fn):
        k = Komut(ascii_ad(ad), fn, bekleme)
        for isim in (ad, *takma):
            KOMUTLAR[ascii_ad(isim)] = k
        return fn
    return sarmal


def ayristir(metin: str, onek: str = ";") -> Optional[tuple]:
    """Önekle başlayan komut metnini (ascii_komut_adi, [argumanlar]) ikilisine ayırır."""
    metin = (metin or "").strip()
    if not metin.startswith(onek):
        return None
    p = metin[len(onek):].split()
    return (ascii_ad(p[0]), p[1:]) if p else None


def mesafe(x1: float, z1: float, x2: float, z2: float) -> float:
    """İki (X, Z) konumu arasındaki 2 boyutlu Öklid mesafesini hesaplar."""
    return math.hypot(float(x1) - float(x2), float(z1) - float(z2))


def _alan_adlari_ozet(veri: Any) -> Any:
    """Gelen webhook paketinin değerlerini gizleyerek yalnızca alan adlarını çıkarır."""
    if isinstance(veri, dict):
        return {k: _alan_adlari_ozet(v) for k, v in veri.items()}
    if isinstance(veri, list):
        return [_alan_adlari_ozet(veri[0])] if veri else []
    return type(veri).__name__


def _metin_ozet(veri: Any) -> Dict[str, str]:
    """Paket içindeki olası komut/mesaj metni alanlarını (imza hariç) toplar."""
    bulunan: Dict[str, str] = {}
    metin_alanlari = ("command", "argument", "content", "message")
    if isinstance(veri, dict):
        for k, v in veri.items():
            kl = str(k).lower()
            if kl in metin_alanlari and isinstance(v, str):
                bulunan[str(k)] = v[:150]
            elif isinstance(v, dict):
                alt = _metin_ozet(v)
                for ak, av in alt.items():
                    bulunan[f"{k}.{ak}"] = av
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                alt = _metin_ozet(v[0])
                for ak, av in alt.items():
                    bulunan[f"{k}[0].{ak}"] = av
    return bulunan


def webhook_debug_logla(paket: Any) -> bool:
    """
    DEBUG_WEBHOOK=1 ortam değişkeni açıkken gelen ilk 5 webhook paketinin
    yalnızca alan adlarını ve metin kısmını (imza başlıkları hariç) log'a yazar.
    """
    global _DEBUG_PAKET_SAYACI
    if os.environ.get("DEBUG_WEBHOOK") != "1":
        return False
    if _DEBUG_PAKET_SAYACI >= _DEBUG_PAKET_LIMITI:
        return False
    _DEBUG_PAKET_SAYACI += 1
    log.info(
        "[DEBUG_WEBHOOK %d/%d] Alanlar=%s | Metin=%s",
        _DEBUG_PAKET_SAYACI,
        _DEBUG_PAKET_LIMITI,
        _alan_adlari_ozet(paket),
        _metin_ozet(paket),
    )
    return True


def _kuyruk_sec(bot: object, kuyruk: Optional[KomutKuyrugu] = None) -> KomutKuyrugu:
    """Çağrıda verilen, bot üzerinde tanımlı veya varsayılan komut kuyruğunu seçer."""
    if kuyruk is not None:
        return kuyruk
    bot_kuyrugu = getattr(bot, "erlc_kuyruk", None)
    if bot_kuyrugu is not None:
        return bot_kuyrugu
    return varsayilan_kuyruk()


def _eski_kayitlari_temizle(simdi: float):
    """60 saniyeden eski tekrar kayıtlarını bellekten temizler."""
    silinecek = [k for k, ts in _GORULEN_PAKETLER.items() if simdi - ts >= TEKRAR_SURESI]
    for k in silinecek:
        _GORULEN_PAKETLER.pop(k, None)


async def dispatch(
    bot: object,
    roblox_ad: str,
    roblox_id: int,
    ham_metin: str,
    *,
    zaman: Optional[float] = None,
    kuyruk: Optional[KomutKuyrugu] = None,
) -> Optional[asyncio.Task]:
    """
    Gelen ";" komutunu ayrıştırır, tekrar ve bekleme süresi denetiminden geçirir
    ve ilgili işleyiciyi ayrı bir asyncio görevinde try/except korumasıyla çalıştırır.
    """
    cozuldu = ayristir(ham_metin)
    if cozuldu is None:
        return None

    komut_adi, args = cozuldu
    kayit = KOMUTLAR.get(komut_adi)
    if kayit is None:
        return None

    rid = int(roblox_id)
    ham_temiz = (ham_metin or "").strip()
    simdi = time.monotonic()

    # 1) 60 saniyelik tekrar (duplicate) webhook paketi kontrolü
    _eski_kayitlari_temizle(simdi)
    zaman_anahtar = int(zaman) if zaman is not None else int(time.time())
    paket_anahtari = (rid, ham_temiz, zaman_anahtar)
    if paket_anahtari in _GORULEN_PAKETLER:
        log.debug("Tekrarlayan webhook paketi yok sayıldı: %s", paket_anahtari)
        return None
    _GORULEN_PAKETLER[paket_anahtari] = simdi

    aktif_kuyruk = _kuyruk_sec(bot, kuyruk)

    # 2) Oyuncu başına bekleme süresi kontrolü
    bekleme_anahtari = (rid, kayit.ad)
    son_zaman = _SON_KULLANIM.get(bekleme_anahtari)
    if son_zaman is not None and (simdi - son_zaman) < kayit.bekleme:
        if roblox_ad:
            asyncio.create_task(aktif_kuyruk.ekle(f":pm {roblox_ad} Biraz bekle.", oncelik=1))
        return None
    _SON_KULLANIM[bekleme_anahtari] = simdi

    # 3) İşleyiciyi ayrı task içinde try/except korumasıyla çalıştır
    ctx = Ctx(
        bot=bot,
        roblox_ad=roblox_ad,
        roblox_id=rid,
        args=args,
        ham=ham_temiz,
    )

    async def _calistir():
        try:
            await kayit.isleyici(ctx)
        except Exception:
            log.exception(
                "ER:LC komut işleyicisinde hata (komut=%s, roblox_id=%s)",
                kayit.ad,
                rid,
            )
            if roblox_ad:
                try:
                    await aktif_kuyruk.ekle(
                        f":pm {roblox_ad} Komut sırasında hata oluştu.",
                        oncelik=1,
                    )
                except Exception:
                    log.exception("Hata bildirimi :pm kuyruğa eklenemedi")

    return asyncio.create_task(_calistir())


def durum_sifirla():
    """Test izolasyonu için tekrar önbelleğini, bekleme kayıtlarını ve debug sayacını temizler."""
    global _DEBUG_PAKET_SAYACI
    _GORULEN_PAKETLER.clear()
    _SON_KULLANIM.clear()
    _DEBUG_PAKET_SAYACI = 0


# ── ÖRNEK KOMUT (Parça 6'da silinecek) ──
@komut("ping")
async def _ping_komutu(ctx: Ctx):
    """Basit test komutu: oyuncuya :pm ile pong yanıtı gönderir."""
    if not ctx.roblox_ad:
        return
    aktif_kuyruk = _kuyruk_sec(ctx.bot)
    asyncio.create_task(aktif_kuyruk.ekle(f":pm {ctx.roblox_ad} pong", oncelik=1))
