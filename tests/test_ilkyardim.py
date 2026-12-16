# -*- coding: utf-8 -*-
"""
cogs/ilkyardim.py için çevrimdışı (ağsız) birim ve akış testleri.
Sahte bot, kuyruk, DM, konum ve envanter kullanılır; gerçek ağa çıkılmaz.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

import cogs.ilkyardim as iy_mod
from cogs.ilkyardim import (
    AYAR_YETKILI_ROL_ID,
    CANTA,
    DOGRU,
    KANAL_ID,
    AsamaView,
    IlkYardim,
    PanelView,
    karisik,
)
from utils.erlc_komut import KomutKuyrugu
from utils.erlc_router import KOMUTLAR, Ctx


class _SahteKuyruk:
    """Öncelikleri ve gönderilen komutları kaydeden ağsız test kuyruğu."""

    def __init__(self, yanit=(True, None)):
        self.cagrilar = []  # list[(metin, oncelik)]
        self.yanit = yanit

    async def ekle(self, metin: str, oncelik: int = 1):
        self.cagrilar.append((metin, oncelik))
        return self.yanit


def _sahte_etkilesim(user_id: int, roller=None):
    """Buton veya slash komutu testi için sahte discord.Interaction üretir."""
    it = MagicMock()
    it.user = SimpleNamespace(id=user_id, roles=[SimpleNamespace(id=r) for r in (roller or [])])
    it.response = MagicMock()
    it.response.is_done = MagicMock(return_value=False)
    it.response.send_message = AsyncMock()
    it.response.edit_message = AsyncMock()
    it.response.defer = AsyncMock()
    it.followup = MagicMock()
    it.followup.send = AsyncMock()
    return it


def _sahte_ortam(
    monkeypatch,
    tmp_path,
    *,
    konumlar=None,
    envanter_dict=None,
    discord_id=700001,
    dm_forbidden=False,
    kalibrasyon=True,
    mesafe=6.0,
    kuyruk_yanit=(True, None),
):
    """IlkYardim testleri için izole sahte bot, DM, log kanalı ve kuyruk hazırlar."""
    ayar_dosyasi = tmp_path / "erlc_ayar.json"
    monkeypatch.setattr(iy_mod, "ERLC_AYAR_FILE", str(ayar_dosyasi))
    monkeypatch.setattr(iy_mod, "_ayar_yukle", lambda: (mesafe, kalibrasyon))
    monkeypatch.setattr(iy_mod, "roblox_to_discord", lambda rid, rad="": discord_id)

    async def sahte_konumlar(_bot):
        return konumlar

    monkeypatch.setattr(iy_mod, "taze_konumlar", sahte_konumlar)

    ham_env = {
        "users": {
            str(discord_id): {
                "cash": 500,
                "bank": 1000,
                "inventory": dict(envanter_dict) if envanter_dict is not None else {CANTA: 1},
            }
        }
    }
    monkeypatch.setattr(iy_mod, "_get_raw_data", lambda: ham_env)

    sahte_dm_kanal = MagicMock()
    sahte_dm_kanal.send = AsyncMock()

    sahte_dm_mesaj = MagicMock()
    sahte_dm_mesaj.channel = sahte_dm_kanal
    sahte_dm_mesaj.delete = AsyncMock()
    sahte_dm_mesaj.edit = AsyncMock()

    sahte_kullanici = MagicMock()
    if dm_forbidden:
        sahte_resp = SimpleNamespace(status=403, reason="Forbidden")
        sahte_kullanici.send = AsyncMock(side_effect=discord.Forbidden(sahte_resp, "DM kapali"))
    else:
        sahte_kullanici.send = AsyncMock(return_value=sahte_dm_mesaj)

    sahte_log_kanal = MagicMock()
    sahte_log_kanal.send = AsyncMock()

    kuyruk = _SahteKuyruk(yanit=kuyruk_yanit)

    bot = MagicMock()
    bot.erlc_kuyruk = kuyruk
    bot.get_user = MagicMock(return_value=sahte_kullanici)
    bot.fetch_user = AsyncMock(return_value=sahte_kullanici)
    bot.get_channel = MagicMock(side_effect=lambda cid: sahte_log_kanal if cid == KANAL_ID else None)
    bot.fetch_channel = AsyncMock(return_value=sahte_log_kanal)

    cog = IlkYardim(bot)
    bot.get_cog = MagicMock(side_effect=lambda ad: cog if ad == "IlkYardim" else None)

    return cog, bot, kuyruk, sahte_kullanici, sahte_dm_mesaj, sahte_dm_kanal, sahte_log_kanal, ham_env


def _ctx(bot, ad="DoktorAli", rid=1001):
    return Ctx(bot=bot, roblox_ad=ad, roblox_id=rid, args=[], ham=";ilkyardim")


def test_router_kayit_ve_100_denemede_karisik_dogru_siraya_esit_degil():
    # Tüm takma adlar router'a kayıtlı olmalı
    for isim in ("ilkyardim", "iy", "yardim", "ilk-yardim", "ilk_yardim"):
        assert isim in KOMUTLAR

    # Her tür için 100 denemede karıştırılan sıra asla doğru sıraya eşit olmamalı
    for tur, dogru_liste in DOGRU.items():
        dogru_anahtarlar = [a[0] for a in dogru_liste]
        for _ in range(100):
            sonuc = karisik(tur)
            assert [a[0] for a in sonuc] != dogru_anahtarlar
            assert set(a[0] for a in sonuc) == set(dogru_anahtarlar)


def test_kontroller_kayitsiz_canta_kendine_mesafe_dm_kapali_ve_kalibrasyon(monkeypatch, tmp_path):
    async def _run():
        # 1) Kayıtsız oyuncu
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(monkeypatch, tmp_path, discord_id=None, konumlar={})
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("Kayitli degilsin." in m for m, _ in kuyruk.cagrilar)
        assert kullanici.send.call_count == 0

        # 1b) Konum None ve oyuncu listede yok
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(monkeypatch, tmp_path, konumlar=None)
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("Konum alinamadi, tekrar dene." in m for m, _ in kuyruk.cagrilar)

        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar={"Baska": {"roblox_id": "2002", "x": 1.0, "z": 1.0}}
        )
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("Sunucuda gorunmuyorsun." in m for m, _ in kuyruk.cagrilar)

        # 2) Çanta (İlk Yardım Kiti) yok
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 3.0, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, envanter_dict={}
        )
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("Ilk yardim kitin yok." in m for m, _ in kuyruk.cagrilar)
        assert kullanici.send.call_count == 0

        # 3) Kendine yapma engeli (sunucuda sadece kendisi var)
        sadece_kendi = {"DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0}}
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(monkeypatch, tmp_path, konumlar=sadece_kendi)
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("Yakinda kimse yok." in m for m, _ in kuyruk.cagrilar)
        assert kullanici.send.call_count == 0

        # 4) 6 birim dışında + kalibrasyon açık -> ASCII ve <=100 karakter mesafe :pm
        uzun_ad = "YirmiKarakterlikAd01"  # 20 karakter (Roblox azami kullanıcı adı)
        uzak_konumlar = {
            uzun_ad: {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 14.2, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=uzak_konumlar, kalibrasyon=True, mesafe=6.0
        )
        await cog.baslat(_ctx(bot, ad=uzun_ad, rid=1001))
        await asyncio.sleep(0)
        assert len(kuyruk.cagrilar) == 1
        kal_pm, _ = kuyruk.cagrilar[0]
        assert kal_pm == f":pm {uzun_ad} En yakin oyuncu 14.2 birim uzakta (sinir 6)."
        assert kal_pm.isascii()
        assert len(kal_pm) <= 100

        # 5) 6 birim dışında + kalibrasyon kapalı -> "Yakinda kimse yok."
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=uzak_konumlar, kalibrasyon=False, mesafe=6.0
        )
        await cog.baslat(_ctx(bot, ad=uzun_ad, rid=1001))
        await asyncio.sleep(0)
        assert any("Yakinda kimse yok." in m for m, _ in kuyruk.cagrilar)

        # 6) DM kapalı (discord.Forbidden) -> :pm gider ve aktif oturum temizlenir
        cog, bot, kuyruk, kullanici, *_ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, dm_forbidden=True
        )
        await cog.baslat(_ctx(bot))
        await asyncio.sleep(0)
        assert any("DM'lerin kapali, ac ve tekrar dene." in m for m, _ in kuyruk.cagrilar)
        assert 1001 not in cog.aktif_oturumlar

    asyncio.run(_run())


def test_dogru_sira_heal_oncelik_0_log_embed_ve_canta_tuketilmez(monkeypatch, tmp_path):
    async def _run():
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 10.0, "z": 20.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 13.0, "z": 24.0},  # mesafe = 5.0 <= 6
        }
        cog, bot, kuyruk, kullanici, dm_mesaj, _dm_kanal, log_kanal, ham_env = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, envanter_dict={CANTA: 1}
        )
        try:
            await cog.baslat(_ctx(bot))
            assert 1001 in cog.aktif_oturumlar
            assert kullanici.send.call_count == 1

            # DM panelinde doğru sıralama ipucu YAZMAMALI
            panel_embed = kullanici.send.call_args.kwargs["embed"]
            assert "Yarayı temiz bez ile sar" not in (panel_embed.description or "")
            assert "Kırık olan kısmı sabitle" not in (panel_embed.description or "")

            panel_view: PanelView = kullanici.send.call_args.kwargs["view"]
            assert isinstance(panel_view, PanelView)
            assert panel_view.timeout is None

            # Aynı oyuncu için ikinci oturum açılamaz
            await cog.baslat(_ctx(bot))
            await asyncio.sleep(0)
            assert any("Zaten bir ilk yardim islemin var." in m for m, _ in kuyruk.cagrilar)
            assert kullanici.send.call_count == 1

            # Başkası tür butonuna basınca hiçbir şey değişmez
            tur_btn = next(c for c in panel_view.children if getattr(c, "tur", None) == "acik_yara")
            baska_tur_it = _sahte_etkilesim(888888)
            await tur_btn.callback(baska_tur_it)
            assert baska_tur_it.response.send_message.call_count == 1
            assert panel_view.oturum.tur is None

            # Tür seç: "acik_yara"
            it_tur = _sahte_etkilesim(700001)
            await tur_btn.callback(it_tur)
            assert it_tur.response.edit_message.call_count == 1

            asama_view: AsamaView = it_tur.response.edit_message.call_args.kwargs["view"]
            assert isinstance(asama_view, AsamaView)
            assert asama_view.timeout is None

            # Başkası butona basınca hiçbir şey değişmez
            baska_it = _sahte_etkilesim(999999)
            ilk_buton = asama_view.children[0]
            await ilk_buton.callback(baska_it)
            assert baska_it.response.send_message.call_count == 1
            assert baska_it.response.send_message.call_args.kwargs["ephemeral"] is True
            assert asama_view.oturum.adim == 0
            assert not asama_view.oturum.bitti

            # 3 aşamayı doğru sırayla tıkla: kontrol -> sar -> stabilize
            for anahtar, _ in DOGRU["acik_yara"]:
                btn = next(c for c in asama_view.children if c.anahtar == anahtar)
                it_adim = _sahte_etkilesim(700001)
                await btn.callback(it_adim)
                assert it_adim.response.edit_message.call_count == 1

            # :heal öncelik 0 ile kuyruğa girmiş olmalı
            assert (":heal YaraliVeli", 0) in kuyruk.cagrilar
            assert 1001 not in cog.aktif_oturumlar
            assert dm_mesaj.edit.call_count == 1
            # Çanta TÜKETİLMEMİŞ olmalı
            assert ham_env["users"]["700001"]["inventory"][CANTA] == 1

            # Log kanalına etiketsiz embed gönderilmiş olmalı
            assert log_kanal.send.call_count == 1
            log_kw = log_kanal.send.call_args.kwargs
            am = log_kw["allowed_mentions"]
            assert am.everyone is False and am.users is False and am.roles is False
            log_alanlar = {f.name: f.value for f in log_kw["embed"].fields}
            assert "DoktorAli" in log_alanlar["Yardım Eden"]
            assert "YaraliVeli" in log_alanlar["Yardım Edilen"]
            assert log_alanlar["Sonuç"] == "Başarılı"

            # bitir() çift çağrı koruması: ikinci çağrı hiçbir şey yapmamalı
            await cog.bitir(asama_view.oturum, False, "tekrar")
            assert log_kanal.send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_heal_kuyruk_hatasinda_dm_bildirimi_gider(monkeypatch, tmp_path):
    async def _run():
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 2.0, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, dm_mesaj, dm_kanal, log_kanal, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, kuyruk_yanit=(False, "HTTP 422")
        )
        try:
            await cog.baslat(_ctx(bot))
            panel_view = kullanici.send.call_args.kwargs["view"]
            tur_btn = next(c for c in panel_view.children if getattr(c, "tur", None) == "diger")
            it_tur = _sahte_etkilesim(700001)
            await tur_btn.callback(it_tur)
            asama_view = it_tur.response.edit_message.call_args.kwargs["view"]

            for anahtar, _ in DOGRU["diger"]:
                btn = next(c for c in asama_view.children if c.anahtar == anahtar)
                await btn.callback(_sahte_etkilesim(700001))

            assert (":heal YaraliVeli", 0) in kuyruk.cagrilar
            assert dm_kanal.send.call_count == 1
            assert "HTTP 422" in dm_kanal.send.call_args.args[0]
            assert log_kanal.send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_yanlis_sira_panel_silinir_ve_heal_cagrilmaz(monkeypatch, tmp_path):
    async def _run():
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 2.0, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, dm_mesaj, dm_kanal, log_kanal, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar
        )
        try:
            await cog.baslat(_ctx(bot))
            panel_view = kullanici.send.call_args.kwargs["view"]
            tur_btn = next(c for c in panel_view.children if getattr(c, "tur", None) == "kirik")
            it_tur = _sahte_etkilesim(700001)
            await tur_btn.callback(it_tur)

            asama_view = it_tur.response.edit_message.call_args.kwargs["view"]
            # İlk beklenen "kontrol" yerine yanlış buton ("hastane") tıkla
            yanlis_btn = next(c for c in asama_view.children if c.anahtar == "hastane")
            it_yanlis = _sahte_etkilesim(700001)
            await yanlis_btn.callback(it_yanlis)

            assert it_yanlis.response.defer.call_count == 1
            assert dm_mesaj.delete.call_count == 1
            assert dm_kanal.send.call_count == 1
            assert "Yanlış sıra" in dm_kanal.send.call_args.args[0]
            assert not any(m.startswith(":heal ") for m, _ in kuyruk.cagrilar)
            assert 1001 not in cog.aktif_oturumlar
            assert log_kanal.send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_20_saniye_sure_dolunca_panel_silinir_ve_sayac_hata_firlatmaz(monkeypatch, tmp_path):
    async def _run():
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 2.0, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, dm_mesaj, dm_kanal, log_kanal, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar
        )

        gercek_sleep = asyncio.sleep

        async def hizli_sleep(sn):
            # 20 sn aşama sayacını kısalt; 120 sn panel sayacı bu testte tetiklenmesin
            if sn == iy_mod.SURE_SN:
                await gercek_sleep(0.01)
            else:
                await gercek_sleep(5.0)

        monkeypatch.setattr(iy_mod.asyncio, "sleep", hizli_sleep)

        try:
            await cog.baslat(_ctx(bot))
            panel_view = kullanici.send.call_args.kwargs["view"]
            tur_btn = next(c for c in panel_view.children if getattr(c, "tur", None) == "diger")
            it_tur = _sahte_etkilesim(700001)
            await tur_btn.callback(it_tur)

            oturum = cog.aktif_oturumlar[1001]
            sayac_gorevi = oturum.sayac
            assert sayac_gorevi is not None

            # Sayaç görevi kendi kendini iptal etmeden ve hata fırlatmadan tamamlanmalı
            await sayac_gorevi
            assert not sayac_gorevi.cancelled()
            assert sayac_gorevi.exception() is None
            assert oturum.bitti is True
            assert dm_mesaj.delete.call_count == 1
            assert dm_kanal.send.call_count == 1
            assert "Süre doldu" in dm_kanal.send.call_args.args[0]
            assert not any(m.startswith(":heal ") for m, _ in kuyruk.cagrilar)
            assert 1001 not in cog.aktif_oturumlar
            assert log_kanal.send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_hedef_basaridan_once_sunucudan_cikarsa_heal_gonderilmez(monkeypatch, tmp_path):
    async def _run():
        konumlar = {
            "DoktorAli": {"roblox_id": "1001", "x": 0.0, "z": 0.0},
            "YaraliVeli": {"roblox_id": "2002", "x": 2.0, "z": 0.0},
        }
        cog, bot, kuyruk, kullanici, dm_mesaj, dm_kanal, log_kanal, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar
        )
        try:
            await cog.baslat(_ctx(bot))
            panel_view = kullanici.send.call_args.kwargs["view"]
            tur_btn = next(c for c in panel_view.children if getattr(c, "tur", None) == "diger")
            it_tur = _sahte_etkilesim(700001)
            await tur_btn.callback(it_tur)
            asama_view = it_tur.response.edit_message.call_args.kwargs["view"]

            # Yaralı oyuncu 3. adımdan önce sunucudan ayrılıyor
            konumlar.pop("YaraliVeli")

            for anahtar, _ in DOGRU["diger"]:
                btn = next(c for c in asama_view.children if c.anahtar == anahtar)
                await btn.callback(_sahte_etkilesim(700001))

            assert not any(m.startswith(":heal ") for m, _ in kuyruk.cagrilar)
            assert dm_mesaj.delete.call_count == 1
            assert dm_kanal.send.call_count == 1
            assert "sunucudan ayrıldı" in dm_kanal.send.call_args.args[0]
            assert log_kanal.send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_erlc_ayar_yetki_ve_aralik_dogrulamasi(monkeypatch, tmp_path):
    async def _run():
        ayar_dosyasi = tmp_path / "erlc_ayar.json"
        monkeypatch.setattr(iy_mod, "ERLC_AYAR_FILE", str(ayar_dosyasi))
        cog = IlkYardim(MagicMock())

        # 1) Yetkisiz kullanıcı reddedilir
        it_yetkisiz = _sahte_etkilesim(555, roller=[111111])
        await cog.erlc_ayar.callback(cog, it_yetkisiz, 12)
        assert cog.mesafe == 6.0
        assert not ayar_dosyasi.exists()
        assert it_yetkisiz.response.send_message.call_args.kwargs["ephemeral"] is True

        # 2) Değer aralığı dışı (0, 101, -3) reddedilir
        for gecersiz in (0, 101, -3):
            it_aralik = _sahte_etkilesim(888, roller=[AYAR_YETKILI_ROL_ID])
            await cog.erlc_ayar.callback(cog, it_aralik, gecersiz)
            assert cog.mesafe == 6.0
            assert not ayar_dosyasi.exists()
            assert "1 ile 100" in it_aralik.response.send_message.call_args.args[0]

        # 3) Yetkili kullanıcı + geçerli değer (15) atomik kaydedilir
        it_yetkili = _sahte_etkilesim(888, roller=[AYAR_YETKILI_ROL_ID])
        await cog.erlc_ayar.callback(cog, it_yetkili, 15)
        assert cog.mesafe == 15.0
        assert ayar_dosyasi.exists()
        yeni_mesafe, yeni_kal = iy_mod._ayar_yukle()
        assert yeni_mesafe == 15.0
        assert yeni_kal is True

    asyncio.run(_run())
