# -*- coding: utf-8 -*-
"""
ER:LC oyun içi ";" komutlarını dinleyip utils/erlc_router.py üzerinden dağıtan cog.
cogs/atm_soygunu.py içindeki imzası doğrulanmış Event Webhook alıcısının yayınladığı
'erlc_custom_command' olayını dinler; yeni HTTP sunucusu veya sorgu döngüsü açmaz.
"""

import logging
import time
from typing import Dict, Optional

import aiohttp
from discord.ext import commands

from cogs.registration import _veri as kayit_verisi_al, kayit_al
from utils.erlc_komut import KomutKuyrugu, erlc_komut_gonder
from utils.erlc_router import dispatch, webhook_debug_logla

log = logging.getLogger("erlc.komutlar")


class ErlcKomutlar(commands.Cog):
    """ER:LC özel ';' komut dinleyicisi ve paylaşılan komut kuyruğu yöneticisi."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.ad_onbellek: Dict[int, str] = {}   # roblox_id -> roblox adı
        self._session: Optional[aiohttp.ClientSession] = None
        # /erlc-teshis komutu için webhook sayaçları
        self.son_webhook_ts: Optional[float] = None
        self.webhook_sayisi: int = 0
        self.son_komut: Optional[str] = None

    async def cog_load(self):
        # Tüm cog'ların paylaşacağı TEK giden komut kuyruğu
        if not hasattr(self.bot, "erlc_kuyruk"):
            self.bot.erlc_kuyruk = KomutKuyrugu(erlc_komut_gonder)
            self.bot.erlc_kuyruk.baslat()

    async def cog_unload(self):
        # Açık HTTP oturumu varsa temiz kapat
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def _session_al(self) -> aiohttp.ClientSession:
        """Roblox kullanıcı adı sorguları için yeniden kullanılabilir oturum döndürür."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    @commands.Cog.listener("on_erlc_custom_command")
    async def webhook_komutu(self, origin, cmd_clean, cmd_arg, timestamp, data):
        """İmzası doğrulanmış ER:LC CustomCommand olayını router'a iletir."""
        try:
            self.webhook_sayisi += 1
            self.son_webhook_ts = time.time()
            if cmd_clean:
                self.son_komut = str(cmd_clean).strip()
            webhook_debug_logla(data)
            if not str(origin).isdigit() or not cmd_clean:
                return
            rid = int(origin)
            ad = await self.ad_coz(rid)
            if not ad:
                log.warning("Roblox adı çözülemedi: %s", rid)
                return
            ham = f";{cmd_clean} {cmd_arg or ''}".strip()
            await dispatch(self.bot, ad, rid, ham, zaman=timestamp)
        except Exception:
            log.exception("erlc_custom_command işlenemedi")

    async def ad_coz(self, rid: int) -> Optional[str]:
        """
        Event Webhook paketinde sadece Roblox ID (origin) bulunur, kullanıcı adı yoktur.
        Sırayla şu 4 kaynaktan Roblox kullanıcı adını çözer:
          1) Kendi bellek önbelleğimiz (self.ad_onbellek)
          2) LiveRadar.aktif_oyuncular (yapı: {roblox_ad: {"roblox_id": str, ...}})
          3) Kayıt sistemi (data/kayit_data.json bellek önbelleği: roblox_index -> kullanicilar[dc_id]["roblox_ad"])
          4) Roblox API (https://users.roblox.com/v1/users/{rid}, 3 sn zaman aşımı)
        Hiçbiri çözemezse None döndürür.
        """
        # 1) Kendi önbelleğimiz
        onbellek_ad = self.ad_onbellek.get(rid)
        if onbellek_ad:
            return onbellek_ad

        rid_str = str(rid)

        # 2) LiveRadar'ın aktif oyuncu verisi (cogs/live_radar.py:364-376)
        radar = self.bot.get_cog("LiveRadar")
        if radar is not None:
            aktif = getattr(radar, "aktif_oyuncular", None) or {}
            for oyuncu_adi, bilgi in aktif.items():
                if isinstance(bilgi, dict) and str(bilgi.get("roblox_id") or "") == rid_str:
                    ad = str(oyuncu_adi).strip()
                    if ad:
                        self.ad_onbellek[rid] = ad
                        return ad

        # 3) Kayıt sistemi: roblox_index -> kullanicilar[discord_id]["roblox_ad"]
        try:
            veri = kayit_verisi_al()
            dc_id_str = (veri.get("roblox_index") or {}).get(rid_str)
            if dc_id_str and str(dc_id_str).isdigit():
                kayit = kayit_al(int(dc_id_str))
                if isinstance(kayit, dict):
                    ad = str(kayit.get("roblox_ad") or "").strip()
                    if ad:
                        self.ad_onbellek[rid] = ad
                        return ad
        except Exception:
            log.exception("Kayıt sisteminden Roblox adı okunamadı (rid=%s)", rid)

        # 4) Roblox resmi kullanıcı API'si (3 sn zaman aşımı, status != 200 ise None)
        try:
            session = await self._session_al()
            timeout = aiohttp.ClientTimeout(total=3)
            async with session.get(f"https://users.roblox.com/v1/users/{rid}", timeout=timeout) as resp:
                if resp.status != 200:
                    return None
                yanit = await resp.json()
                ad = str(yanit.get("name") or "").strip()
                if ad:
                    self.ad_onbellek[rid] = ad
                    return ad
        except Exception:
            log.exception("Roblox API isim sorgusu başarısız (rid=%s)", rid)

        return None


async def setup(bot: commands.Bot):
    await bot.add_cog(ErlcKomutlar(bot))
