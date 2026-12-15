# -*- coding: utf-8 -*-
"""
ER:LC sunucusuna giden komutlar (:heal, :pm, uyarı) için öncelikli ve hız sınırlı kuyruk.
Mevcut POST mantığı (cogs/rp_oylama.py) ile aynı v2/v1 adreslerini ve Server-Key başlığını kullanır.
"""

import asyncio
import itertools
import logging
import os
import time
from typing import Awaitable, Callable, Optional, Tuple

import aiohttp

from utils.erlc_limits import blok_kaydet, kalan_bekleme

log = logging.getLogger("erlc.komut")

# Türkçe karakterleri Roblox komut satırının bozmayacağı ASCII karşılıklarına çevir
_TR_TEMIZLE = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")

# HTTP 403 (IP izin listesi / anahtar) uyarısı geliştirici log'una yalnızca bir kez yazılır
_uyari_403_yazildi = False

# Modül düzeyinde tekil (singleton) kuyruk örneği
_VARSAYILAN_KUYRUK: Optional["KomutKuyrugu"] = None


def ascii_temizle(metin: str) -> str:
    """Roblox ER:LC komut metnindeki Türkçe karakterleri güvenli ASCII harflere dönüştürür."""
    return (metin or "").translate(_TR_TEMIZLE)


def pm_metnini_kisalt(metin: str, maks_uzunluk: int = 100) -> str:
    """
    :pm komutlarının 100 karakteri aşmamasını sağlar.
    Diğer komutlara (:heal, :m vb.) dokunmaz.
    """
    temiz = (metin or "").strip()
    if temiz.lower().startswith(":pm ") and len(temiz) > maks_uzunluk:
        return temiz[:maks_uzunluk].rstrip()
    return temiz


async def erlc_komut_gonder(metin: str) -> Tuple[bool, Optional[str]]:
    """
    Roblox ER:LC sunucusuna tek bir komut gönderir.
    cogs/rp_oylama.py içindeki mevcut POST mantığıyla birebir aynı adres ve başlığı kullanır:
      - POST {ERLC_BASE_URL}/server/command (varsayılan: https://api.erlc.gg/v2/server/command)
      - 404 gelirse yedek: POST https://api.erlc.gg/v1/server/command
      - Başlıklar: {"Server-Key": ERLC_API_KEY, "Content-Type": "application/json"}
    """
    global _uyari_403_yazildi

    api_key = os.environ.get("ERLC_API_KEY", "").strip("'\" \r\n\t")
    if not api_key:
        return (False, "ERLC_API_KEY ortam değişkeni tanımlı değil")

    # Ortak 429 bloğu aktifse isteği göndermeden bekle veya reddet
    bekle = kalan_bekleme()
    if bekle > 15:
        return (False, f"ER:LC hız sınırı bloğu aktif ({round(bekle, 1)}s kaldı)")
    if bekle > 0:
        await asyncio.sleep(bekle)

    temiz_komut = ascii_temizle(pm_metnini_kisalt(metin))
    base_url = os.environ.get("ERLC_BASE_URL", "https://api.erlc.gg/v2").rstrip("/")
    url_v2 = f"{base_url}/server/command"
    url_v1 = "https://api.erlc.gg/v1/server/command"
    headers = {
        "Server-Key": api_key,
        "Content-Type": "application/json",
    }
    payload = {"command": temiz_komut}

    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url_v2, headers=headers, json=payload) as resp:
                status = resp.status
                resp_text = await resp.text()
                last_headers = resp.headers

            # v2 uç noktası 404 dönerse v1 yedeğini dene
            if status == 404:
                async with session.post(url_v1, headers=headers, json=payload) as resp_v1:
                    status = resp_v1.status
                    resp_text = await resp_v1.text()
                    last_headers = resp_v1.headers

            if status in (200, 204):
                return (True, None)

            if status == 429:
                sure = blok_kaydet(last_headers)
                log.warning("ER:LC komut API hız sınırına takıldı (429, %ss bekleme)", sure)
                return (False, f"HTTP 429 (Retry-After: {sure}s)")

            if status == 403:
                if not _uyari_403_yazildi:
                    _uyari_403_yazildi = True
                    log.warning(
                        "ER:LC komut API 403 döndü: Sunucu IP izni (allowlist) veya Server-Key "
                        "kontrol edilmelidir. (Bu uyarı çalışma başına bir kez yazılır.)"
                    )
                return (False, "HTTP 403: Yetkisiz veya IP izinli değil")

            if status == 422:
                return (False, "HTTP 422: Sunucuda aktif oyuncu yok")

            return (False, f"HTTP {status}: {resp_text[:120]}")
    except Exception as e:
        log.exception("ER:LC komut gönderiminde bağlantı hatası")
        return (False, str(e))


class KomutKuyrugu:
    """
    ER:LC komut gönderimlerini öncelik sırasına göre ve en az ARALIK saniye
    bekleyerek sırayla işleyen kuyruk.
    """

    ARALIK = 5.5      # saniye (ER:LC ~5 sn/komut sınırına güvenli pay)
    MAKS = 50         # kuyrukta bekleyebilecek en fazla komut sayısı

    def __init__(self, gonderici: Callable[[str], Awaitable[Tuple[bool, Optional[str]]]]):
        # gonderici: async def (metin: str) -> tuple[bool, str | None]
        self.gonderici = gonderici
        self.kuyruk: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self.sayac = itertools.count()
        self.son: float = 0.0
        self._ilk_gonderildi: bool = False
        self.son_hata: Optional[str] = None
        self.gorev: Optional[asyncio.Task] = None

    def baslat(self):
        """Arka plan kuyruk işçisini başlatır (zaten çalışıyorsa yenisini açmaz)."""
        if self.gorev is None or self.gorev.done():
            self.gorev = asyncio.create_task(self._calis())

    def durdur(self):
        """Arka plan kuyruk işçisini iptal eder."""
        if self.gorev is not None and not self.gorev.done():
            self.gorev.cancel()

    async def ekle(self, metin: str, oncelik: int = 1) -> Tuple[bool, Optional[str]]:
        """
        Komutu kuyruğa ekler ve sonucunu bekler.
        oncelik: 0 = :heal, 1 = :pm, 2 = uyarı.
        Sonucu beklemek istemeyen çağırıcılar asyncio.create_task(kuyruk.ekle(...)) kullanır.
        """
        if self.kuyruk.qsize() >= self.MAKS:
            return (False, "kuyruk dolu")
        hazir_metin = pm_metnini_kisalt(metin)
        gelecek = asyncio.get_running_loop().create_future()
        await self.kuyruk.put((oncelik, next(self.sayac), hazir_metin, gelecek))
        return await gelecek

    async def _calis(self):
        """Kuyruktan öncelik sırasıyla komut çeker ve ARALIK süresini koruyarak gönderir."""
        while True:
            _, _, metin, gelecek = await self.kuyruk.get()
            try:
                if self._ilk_gonderildi:
                    bekle = self.ARALIK - (time.monotonic() - self.son)
                    if bekle > 0:
                        await asyncio.sleep(bekle)
                try:
                    sonuc = await self.gonderici(metin)
                except Exception as e:
                    log.exception("Komut gönderici beklenmeyen hata verdi")
                    sonuc = (False, str(e))
                self.son = time.monotonic()
                self._ilk_gonderildi = True
                if isinstance(sonuc, tuple) and len(sonuc) >= 2 and not sonuc[0] and sonuc[1]:
                    self.son_hata = str(sonuc[1])
                if not gelecek.done():
                    gelecek.set_result(sonuc)
            finally:
                self.kuyruk.task_done()


def varsayilan_kuyruk() -> KomutKuyrugu:
    """Bot genelinde paylaşılan varsayılan KomutKuyrugu örneğini döndürür ve başlatır."""
    global _VARSAYILAN_KUYRUK
    if _VARSAYILAN_KUYRUK is None:
        _VARSAYILAN_KUYRUK = KomutKuyrugu(erlc_komut_gonder)
    try:
        asyncio.get_running_loop()
        _VARSAYILAN_KUYRUK.baslat()
    except RuntimeError:
        pass
    return _VARSAYILAN_KUYRUK


def uyari_403_goruldu() -> bool:
    """ER:LC komut API'sinden çalışma boyunca 403 görülüp görülmediğini döndürür."""
    return _uyari_403_yazildi


def sifirla_403_uyarisi():
    """Testler için 403 tek-sefer uyarı bayrağını sıfırlar."""
    global _uyari_403_yazildi
    _uyari_403_yazildi = False
