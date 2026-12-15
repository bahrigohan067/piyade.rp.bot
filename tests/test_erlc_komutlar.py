# -*- coding: utf-8 -*-
"""
cogs/erlc_komutlar.py ve utils/erlc_konum.py için çevrimdışı birim testleri.
Sahte bot kullanılır; ağa gerçek istek atılmaz.
"""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import cogs.erlc_komutlar as erlc_komutlar_mod
from cogs.erlc_komutlar import ErlcKomutlar
from utils.erlc_konum import taze_konumlar


class _SahteYanit:
    """aiohttp GET yanıtı taklidi."""

    def __init__(self, status: int, payload: dict):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def json(self):
        return self._payload


class _SahteOturum:
    """aiohttp.ClientSession taklidi."""

    def __init__(self, status: int, payload: dict):
        self.status = status
        self.payload = payload
        self.closed = False
        self.cagrilan_url = None

    def get(self, url: str, timeout=None):
        self.cagrilan_url = url
        return _SahteYanit(self.status, self.payload)

    async def close(self):
        self.closed = True


def test_dinleyici_atmsoy_olayini_routera_iletir(monkeypatch):
    async def _run():
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=None)
        cog = ErlcKomutlar(bot)
        cog.ad_onbellek[3847447402] = "Bacon_Exe1341"

        sahte_dispatch = AsyncMock()
        monkeypatch.setattr(erlc_komutlar_mod, "dispatch", sahte_dispatch)

        paket = {"event": "CustomCommand", "origin": "3847447402", "data": {"command": "atmsoy", "argument": ""}}
        await cog.webhook_komutu("3847447402", "atmsoy", "", 1792423782, paket)

        assert sahte_dispatch.call_count == 1
        args, kwargs = sahte_dispatch.call_args
        assert args == (bot, "Bacon_Exe1341", 3847447402, ";atmsoy")
        assert kwargs == {"zaman": 1792423782}

    asyncio.run(_run())


def test_gecersiz_origin_veya_bos_komut_hicbir_sey_yapmaz(monkeypatch):
    async def _run():
        bot = MagicMock()
        cog = ErlcKomutlar(bot)
        cog.ad_coz = AsyncMock(return_value="Ali")
        sahte_dispatch = AsyncMock()
        monkeypatch.setattr(erlc_komutlar_mod, "dispatch", sahte_dispatch)

        # origin sayısal değil
        await cog.webhook_komutu("global", "ping", "", 1000, {})
        await cog.webhook_komutu("", "ping", "", 1001, {})
        await cog.webhook_komutu("abc123", "ping", "", 1002, {})
        # komut boş
        await cog.webhook_komutu("12345", "", "", 1003, {})

        assert cog.ad_coz.call_count == 0
        assert sahte_dispatch.call_count == 0

    asyncio.run(_run())


def test_ad_coz_sirasi_onbellek_radar_kayit_api_ve_none(monkeypatch):
    async def _run():
        # 1) Önbellek öncelikli
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=None)
        cog = ErlcKomutlar(bot)
        cog.ad_onbellek[10] = "OnbellekAdi"
        assert await cog.ad_coz(10) == "OnbellekAdi"

        # 2) LiveRadar aktif_oyuncular
        sahte_radar = SimpleNamespace(
            aktif_oyuncular={"RadarOyuncu": {"roblox_id": "20", "x": 1.0, "z": 2.0}}
        )
        bot.get_cog = MagicMock(return_value=sahte_radar)
        assert await cog.ad_coz(20) == "RadarOyuncu"
        assert cog.ad_onbellek[20] == "RadarOyuncu"

        # 3) Kayıt sistemi (roblox_index -> kullanicilar[dc_id]["roblox_ad"])
        bot.get_cog = MagicMock(return_value=SimpleNamespace(aktif_oyuncular={}))
        sahte_kayit_verisi = {
            "roblox_index": {"30": "999888"},
            "kullanicilar": {"999888": {"roblox_id": "30", "roblox_ad": "KayitliOyuncu"}},
        }
        monkeypatch.setattr(erlc_komutlar_mod, "kayit_verisi_al", lambda: sahte_kayit_verisi)
        monkeypatch.setattr(
            erlc_komutlar_mod,
            "kayit_al",
            lambda uid: sahte_kayit_verisi["kullanicilar"].get(str(uid)),
        )
        assert await cog.ad_coz(30) == "KayitliOyuncu"
        assert cog.ad_onbellek[30] == "KayitliOyuncu"

        # 4) Roblox API (200 OK -> önbelleğe yazar)
        sahte_oturum_ok = _SahteOturum(200, {"id": 40, "name": "ApiOyuncu"})
        cog._session = sahte_oturum_ok
        assert await cog.ad_coz(40) == "ApiOyuncu"
        assert sahte_oturum_ok.cagrilan_url == "https://users.roblox.com/v1/users/40"
        assert cog.ad_onbellek[40] == "ApiOyuncu"

        # 5) Hiçbiri çözemezse (API 404 -> None)
        cog._session = _SahteOturum(404, {})
        assert await cog.ad_coz(50) is None
        assert 50 not in cog.ad_onbellek

    asyncio.run(_run())


def test_dinleyici_exception_loga_yazilir_bot_cokmez(monkeypatch, caplog):
    async def _run():
        bot = MagicMock()
        cog = ErlcKomutlar(bot)
        cog.ad_coz = AsyncMock(side_effect=RuntimeError("beklenmeyen dinleyici hatası"))

        with caplog.at_level(logging.ERROR, logger="erlc.komutlar"):
            await cog.webhook_komutu("123456", "ping", "", 1700000000, {})

        assert any("erlc_custom_command işlenemedi" in rec.getMessage() for rec in caplog.records)

    asyncio.run(_run())


def test_taze_konumlar_yardimcisi():
    async def _run():
        # LiveRadar yoksa None
        bot_yok = MagicMock()
        bot_yok.get_cog = MagicMock(return_value=None)
        assert await taze_konumlar(bot_yok) is None

        # LiveRadar varsa dönüşü iletir
        beklenen = {"Ali": {"roblox_id": "1", "x": 10.0, "z": 20.0}}
        radar_ok = SimpleNamespace(get_taze_oyuncu_konumlari=AsyncMock(return_value=beklenen))
        bot_ok = MagicMock()
        bot_ok.get_cog = MagicMock(return_value=radar_ok)
        assert await taze_konumlar(bot_ok) == beklenen

        # LiveRadar hata fırlatırsa çökmez, None döner
        radar_hata = SimpleNamespace(get_taze_oyuncu_konumlari=AsyncMock(side_effect=RuntimeError("api down")))
        bot_hata = MagicMock()
        bot_hata.get_cog = MagicMock(return_value=radar_hata)
        assert await taze_konumlar(bot_hata) is None

    asyncio.run(_run())
