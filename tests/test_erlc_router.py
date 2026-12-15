# -*- coding: utf-8 -*-
"""
utils/erlc_router.py ve utils/erlc_komut.py için çevrimdışı birim testleri.
Ağa gerçek istek atılmaz; sahte gönderici kullanılır.
"""

import asyncio
import logging
from types import SimpleNamespace

import pytest

import utils.erlc_komut as komut_mod
import utils.erlc_router as router_mod
from utils.erlc_komut import KomutKuyrugu, pm_metnini_kisalt
from utils.erlc_router import KOMUTLAR, Ctx, ascii_ad, ayristir, dispatch, durum_sifirla, komut, mesafe, webhook_debug_logla


def _sahte_kuyruk(gonderilenler: list):
    """Ağa çıkmadan gönderilen komutları listeye kaydeden hızlı kuyruk oluşturur."""
    async def sahte_gonderici(metin: str):
        gonderilenler.append(metin)
        return (True, None)

    k = KomutKuyrugu(sahte_gonderici)
    k.ARALIK = 0.0
    k.baslat()
    return k


def test_ascii_ad():
    assert ascii_ad("İlkyardım") == "ilkyardim"
    assert ascii_ad("İLKYARDIM") == "ilkyardim"
    assert ascii_ad("ŞğÜöÇı") == "sguoci"


def test_ayristir():
    assert ayristir(";ilkyardım ali") == ("ilkyardim", ["ali"])
    assert ayristir("  ;GASP  veli  123 ") == ("gasp", ["veli", "123"])
    assert ayristir("merhaba") is None
    assert ayristir(";") is None
    assert ayristir("   ") is None


def test_ayni_paket_iki_kez_bir_kez_calisir():
    async def _run():
        durum_sifirla()
        eski = dict(KOMUTLAR)
        try:
            cagrilar = []

            @komut("tekrartest", bekleme=10)
            async def _isleyici(ctx: Ctx):
                cagrilar.append((ctx.roblox_ad, ctx.roblox_id, ctx.args))

            gonderilen = []
            k = _sahte_kuyruk(gonderilen)
            bot = SimpleNamespace(erlc_kuyruk=k)

            try:
                t1 = await dispatch(bot, "Ali", 101, ";tekrartest a", zaman=1700000000)
                t2 = await dispatch(bot, "Ali", 101, ";tekrartest a", zaman=1700000000)
                assert t1 is not None
                assert t2 is None
                await t1
                await asyncio.sleep(0.02)
                assert len(cagrilar) == 1
                # Tekrar paketi olduğu için "Biraz bekle." pm'i gitmemeli
                assert gonderilen == []
            finally:
                k.durdur()
        finally:
            KOMUTLAR.clear()
            KOMUTLAR.update(eski)

    asyncio.run(_run())


def test_isleyici_hatasi_botu_cokertmez_ve_pm_atar(caplog):
    async def _run():
        durum_sifirla()
        eski = dict(KOMUTLAR)
        try:
            @komut("hatatest", bekleme=10)
            async def _patlayan(ctx: Ctx):
                raise RuntimeError("deneme hatası")

            gonderilen = []
            k = _sahte_kuyruk(gonderilen)
            bot = SimpleNamespace(erlc_kuyruk=k)

            try:
                with caplog.at_level(logging.ERROR, logger="erlc.router"):
                    gorev = await dispatch(bot, "Mehmet", 202, ";hatatest", zaman=1700000010)
                    assert gorev is not None
                    await gorev
                    await asyncio.sleep(0.02)
                assert any(":pm Mehmet Komut sırasında hata oluştu." == m for m in gonderilen)
                assert any("deneme hatası" in rec.getMessage() or rec.exc_info for rec in caplog.records)
            finally:
                k.durdur()
        finally:
            KOMUTLAR.clear()
            KOMUTLAR.update(eski)

    asyncio.run(_run())


def test_bekleme_suresi_icindeki_ikinci_cagri_reddedilir():
    async def _run():
        durum_sifirla()
        eski = dict(KOMUTLAR)
        try:
            sayac = []

            @komut("beklemetest", bekleme=10)
            async def _isleyici(ctx: Ctx):
                sayac.append(ctx.ham)

            gonderilen = []
            k = _sahte_kuyruk(gonderilen)
            bot = SimpleNamespace(erlc_kuyruk=k)

            try:
                t1 = await dispatch(bot, "Ayse", 303, ";beklemetest", zaman=1700000100)
                assert t1 is not None
                await t1
                # Farklı zaman (yeni paket) ama 10 sn bekleme süresi dolmadı
                t2 = await dispatch(bot, "Ayse", 303, ";beklemetest", zaman=1700000103)
                assert t2 is None
                await asyncio.sleep(0.02)
                assert len(sayac) == 1
                assert ":pm Ayse Biraz bekle." in gonderilen
            finally:
                k.durdur()
        finally:
            KOMUTLAR.clear()
            KOMUTLAR.update(eski)

    asyncio.run(_run())


def test_kuyruk_oncelik_aralik_ve_dolu(monkeypatch):
    async def _run():
        # Zamanı ve sleep'i hızlandırmak için sahte saat
        sahte_saat = [100.0]
        gonderim_kayitlari = []
        gercek_sleep = asyncio.sleep

        def sahte_monotonic():
            return sahte_saat[0]

        async def sahte_sleep(sn: float):
            sahte_saat[0] += sn
            await gercek_sleep(0)

        monkeypatch.setattr(komut_mod.time, "monotonic", sahte_monotonic)
        monkeypatch.setattr(komut_mod.asyncio, "sleep", sahte_sleep)

        async def sahte_gonderici(metin: str):
            gonderim_kayitlari.append((metin, sahte_saat[0]))
            return (True, None)

        k = KomutKuyrugu(sahte_gonderici)
        # Önce pm (öncelik 1), sonra heal (öncelik 0) ekle; işçi başlayınca heal önce gitmeli
        f_pm = asyncio.create_task(k.ekle(":pm Ali merhaba", oncelik=1))
        f_heal = asyncio.create_task(k.ekle(":heal Ali", oncelik=0))
        await gercek_sleep(0)  # İkisi de kuyruğa girsin

        k.baslat()
        try:
            r_heal = await f_heal
            r_pm = await f_pm
            assert r_heal == (True, None)
            assert r_pm == (True, None)

            assert len(gonderim_kayitlari) == 2
            # Öncelik 0 (:heal), öncelik 1 (:pm)'den önce gitmeli
            assert gonderim_kayitlari[0][0] == ":heal Ali"
            assert gonderim_kayitlari[1][0] == ":pm Ali merhaba"
            # İki komut arası en az 5.5 saniye olmalı
            assert (gonderim_kayitlari[1][1] - gonderim_kayitlari[0][1]) >= 5.5
        finally:
            k.durdur()

        # Kuyruk dolunca (False, "kuyruk dolu") dönmeli
        k2 = KomutKuyrugu(sahte_gonderici)
        for i in range(KomutKuyrugu.MAKS):
            gelecek = asyncio.get_running_loop().create_future()
            k2.kuyruk.put_nowait((1, i, f":pm u{i} msg", gelecek))
        sonuc = await k2.ekle(":pm fazla mesaj", oncelik=1)
        assert sonuc == (False, "kuyruk dolu")

    asyncio.run(_run())


def test_pm_100_karakter_kisaltma_ve_ping_ve_debug(monkeypatch, caplog):
    # :pm 100 karakterden uzun olamaz
    uzun = ":pm UzunKullanici " + ("a" * 150)
    assert len(pm_metnini_kisalt(uzun)) <= 100
    assert mesafe(0, 0, 3, 4) == 5.0

    # DEBUG_WEBHOOK=1 yalnızca ilk 5 paketi loglar
    durum_sifirla()
    monkeypatch.setenv("DEBUG_WEBHOOK", "1")
    with caplog.at_level(logging.INFO, logger="erlc.router"):
        sonuclar = [
            webhook_debug_logla({"event": "CustomCommand", "origin": "1", "data": {"command": "ping", "argument": ""}})
            for _ in range(7)
        ]
    assert sonuclar == [True, True, True, True, True, False, False]

    # @komut("ping") -> ":pm Ad pong"
    async def _run_ping():
        durum_sifirla()
        gonderilen = []
        k = _sahte_kuyruk(gonderilen)
        bot = SimpleNamespace(erlc_kuyruk=k)
        try:
            t = await dispatch(bot, "Zeynep", 404, ";ping", zaman=1700000200)
            assert t is not None
            await t
            await asyncio.sleep(0.02)
            assert ":pm Zeynep pong" in gonderilen
        finally:
            k.durdur()

    asyncio.run(_run_ping())
