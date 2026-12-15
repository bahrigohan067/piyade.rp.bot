# -*- coding: utf-8 -*-
"""
utils/silah.py, cogs/silah_kontrol.py ve cogs/erlc_teshis.py için çevrimdışı testler.
Gerçek Discord veya ER:LC ağına istek atılmaz; sahte bot, kanal ve envanter kullanılır.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

import cogs.erlc_teshis as teshis_mod
import cogs.silah_kontrol as sk_mod
from cogs.erlc_teshis import ErlcTeshis, _maskele, _veri_kaliciligi_durumu
from cogs.silah_kontrol import (
    AYAR_YETKILI_ROL_ID,
    ESK_LOG_KANAL_ID,
    ESK_YETKILI_ROL_ID,
    SilahKontrol,
)
from utils.erlc_komut import KomutKuyrugu
from utils.silah import eslesen_envanter_silahi, norm


def _sahte_ortam(monkeypatch, *, envanter_dict=None, takim="Civilian", discord_id=555001, mod="canli"):
    """SilahKontrol testleri için ağsız sahte bot, kanal, kuyruk ve envanter hazırlar."""
    gonderilen_pmler = []

    async def sahte_gonderici(metin: str):
        gonderilen_pmler.append(metin)
        return (True, None)

    kuyruk = KomutKuyrugu(sahte_gonderici)
    kuyruk.ARALIK = 0.0
    kuyruk.baslat()

    sahte_kanal = MagicMock()
    sahte_kanal.send = AsyncMock()

    aktif = {}
    if takim is not None:
        aktif["AliRoblox"] = {
            "roblox_id": "1001",
            "x": 100.0,
            "z": 200.0,
            "postal": "210",
            "street": "Main St",
            "team": takim,
        }
    else:
        aktif["AliRoblox"] = {
            "roblox_id": "1001",
            "x": 100.0,
            "z": 200.0,
            "postal": "210",
            "street": "Main St",
        }
    sahte_radar = SimpleNamespace(aktif_oyuncular=aktif)

    bot = MagicMock()
    bot.erlc_kuyruk = kuyruk
    bot.get_cog = MagicMock(side_effect=lambda ad: sahte_radar if ad == "LiveRadar" else None)
    bot.get_channel = MagicMock(side_effect=lambda cid: sahte_kanal if cid == ESK_LOG_KANAL_ID else None)
    bot.fetch_channel = AsyncMock(return_value=sahte_kanal)

    monkeypatch.setattr(sk_mod, "_mod_yukle", lambda: mod)
    monkeypatch.setattr(sk_mod, "roblox_to_discord", lambda rid, rad="": discord_id)
    ham_env = {"users": {str(discord_id): {"cash": 1000, "bank": 5000, "inventory": envanter_dict or {}}}}
    monkeypatch.setattr(sk_mod, "_get_raw_data", lambda: ham_env)

    cog = SilahKontrol(bot)
    return cog, sahte_kanal, gonderilen_pmler, kuyruk


def test_norm_ve_tam_eslesme_beretta():
    eslesme = {"Beretta M9": ["Beretta 92"], "Colt M1911": ["Colt 1911"], "M4A1": []}
    assert norm("Beretta M9") == "beretta m9"
    assert norm("M4A1 Carbine!") == norm("m4a1 carbine")
    # Eşleşme tablosuyla Beretta M9 -> Beretta 92 bulmalı
    assert eslesen_envanter_silahi("Beretta M9", {"Beretta 92": 1}, eslesme) == "Beretta 92"
    # Adet 0 ise eşleşmemeli
    assert eslesen_envanter_silahi("Beretta M9", {"Beretta 92": 0}, eslesme) is None
    # Alt dize eşleşmesi olmamalı: M4 != M4A1
    assert eslesen_envanter_silahi("M4A1", {"M4": 1}, eslesme) is None


def test_envanterde_silah_varsa_uyari_yok(monkeypatch):
    async def _run():
        cog, kanal, pmler, kuyruk = _sahte_ortam(
            monkeypatch, envanter_dict={"Beretta 92": 1}, takim="Civilian", mod="canli"
        )
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000001}
            await cog.kill(k, {"x": 10, "z": 20, "postal": "210", "street": "Main"})
            await asyncio.sleep(0.02)
            assert kanal.send.call_count == 0
            assert pmler == []
            assert cog.sayaclar["atlanan_envanterde_var"] == 1
        finally:
            kuyruk.durdur()

    asyncio.run(_run())


def test_envanterde_yoksa_uyari_embed_pm_ve_allowed_mentions(monkeypatch):
    async def _run():
        cog, kanal, pmler, kuyruk = _sahte_ortam(
            monkeypatch, envanter_dict={"Colt 1911": 1}, takim="Civilian", mod="canli"
        )
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000002}
            await cog.kill(k, {"x": 10, "z": 20, "postal": "210", "street": "Main"})
            await asyncio.sleep(0.02)

            assert kanal.send.call_count == 1
            kwargs = kanal.send.call_args.kwargs
            assert kwargs["content"] == f"<@&{ESK_YETKILI_ROL_ID}>"
            am = kwargs["allowed_mentions"]
            assert am.everyone is False
            assert am.users is False
            assert isinstance(am.roles, list) and len(am.roles) == 1 and am.roles[0].id == ESK_YETKILI_ROL_ID

            embed = kwargs["embed"]
            assert "[DENEME]" not in embed.title
            alanlar = {f.name: f.value for f in embed.fields}
            assert "Colt 1911" in alanlar["🎒 Envanterindeki silahlar:"]

            assert len(pmler) == 1
            assert pmler[0].startswith(":pm AliRoblox ")
            assert len(pmler[0]) <= 100
            assert cog.sayaclar["uyari"] == 1
        finally:
            kuyruk.durdur()

    asyncio.run(_run())


def test_takim_civilian_degilse_veya_bilinmiyorsa_uyari_yok(monkeypatch):
    async def _run():
        # 1) Polis takımı -> muaf
        cog1, kanal1, pmler1, kuyruk1 = _sahte_ortam(monkeypatch, envanter_dict={}, takim="Police", mod="canli")
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Glock 17", "Timestamp": 1700000003}
            await cog1.kill(k, {})
            await asyncio.sleep(0.02)
            assert kanal1.send.call_count == 0
            assert pmler1 == []
        finally:
            kuyruk1.durdur()

        # 2) Takım alanı yoksa -> çık ve atlanan_takim artır
        cog2, kanal2, pmler2, kuyruk2 = _sahte_ortam(monkeypatch, envanter_dict={}, takim=None, mod="canli")
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000004}
            await cog2.kill(k, {})
            await asyncio.sleep(0.02)
            assert kanal2.send.call_count == 0
            assert pmler2 == []
            assert cog2.sayaclar["atlanan_takim"] == 1
        finally:
            kuyruk2.durdur()

    asyncio.run(_run())


def test_kayitsiz_oyuncu_ve_katalog_disi_silah_uyari_yok(monkeypatch):
    async def _run():
        # Kayıtsız oyuncu
        cog1, kanal1, pmler1, kuyruk1 = _sahte_ortam(monkeypatch, envanter_dict={}, takim="Civilian", discord_id=None)
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000005}
            await cog1.kill(k, {})
            await asyncio.sleep(0.02)
            assert kanal1.send.call_count == 0
            assert pmler1 == []
            assert cog1.sayaclar["atlanan_kayitsiz"] == 1
        finally:
            kuyruk1.durdur()

        # Katalog dışı silah ("Fists")
        cog2, kanal2, pmler2, kuyruk2 = _sahte_ortam(monkeypatch, envanter_dict={}, takim="Civilian", discord_id=555001)
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Fists", "Timestamp": 1700000006}
            await cog2.kill(k, {})
            await asyncio.sleep(0.02)
            assert kanal2.send.call_count == 0
            assert pmler2 == []
            assert cog2.sayaclar["atlanan_katalog"] == 1
        finally:
            kuyruk2.durdur()

    asyncio.run(_run())


def test_ayni_kayit_tek_uyari_ve_120sn_ping_siniri(monkeypatch):
    async def _run():
        cog, kanal, pmler, kuyruk = _sahte_ortam(monkeypatch, envanter_dict={}, takim="Civilian", mod="canli")
        try:
            k1 = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000010}
            await cog.kill(k1, {})
            await cog.kill(k1, {})  # Aynı kayıt tekrar
            await asyncio.sleep(0.02)
            assert kanal.send.call_count == 1
            assert kanal.send.call_args.kwargs["content"] == f"<@&{ESK_YETKILI_ROL_ID}>"

            # 120 sn içinde aynı öldürenin ikinci FARKLI ihlali -> embed gider ama rol etiketi YOK
            k2 = {"Killer": "AliRoblox:1001", "Killed": "Can:3003", "Weapon": "AK47", "Timestamp": 1700000020}
            await cog.kill(k2, {})
            await asyncio.sleep(0.02)
            assert kanal.send.call_count == 2
            kwargs2 = kanal.send.call_args.kwargs
            assert kwargs2["content"] is None
            assert kwargs2["allowed_mentions"].roles is False
            assert kwargs2["allowed_mentions"].everyone is False
            assert kwargs2["allowed_mentions"].users is False
        finally:
            kuyruk.durdur()

    asyncio.run(_run())


def test_deneme_modunda_pm_ve_rol_etiketi_yok(monkeypatch):
    async def _run():
        cog, kanal, pmler, kuyruk = _sahte_ortam(monkeypatch, envanter_dict={}, takim="Civilian", mod="deneme")
        try:
            k = {"Killer": "AliRoblox:1001", "Killed": "Veli:2002", "Weapon": "Beretta M9", "Timestamp": 1700000030}
            await cog.kill(k, {})
            await asyncio.sleep(0.02)
            assert kanal.send.call_count == 1
            kwargs = kanal.send.call_args.kwargs
            assert kwargs["content"] is None
            assert "[DENEME]" in kwargs["embed"].title
            assert pmler == []
        finally:
            kuyruk.durdur()

    asyncio.run(_run())


def test_yetkisiz_kullanici_esk_mod_ve_erlc_teshis_reddedilir(monkeypatch):
    async def _run():
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=None)
        monkeypatch.setattr(sk_mod, "_mod_yukle", lambda: "canli")
        sk_cog = SilahKontrol(bot)
        teshis_cog = ErlcTeshis(bot)

        # Yetkisiz kullanıcı (rol 1534712195709927605 yok)
        inter_yetkisiz = MagicMock()
        inter_yetkisiz.user = SimpleNamespace(id=777, roles=[SimpleNamespace(id=111111)])
        inter_yetkisiz.response = MagicMock()
        inter_yetkisiz.response.send_message = AsyncMock()
        inter_yetkisiz.response.defer = AsyncMock()

        await sk_cog.esk_mod.callback(sk_cog, inter_yetkisiz, discord.app_commands.Choice(name="deneme", value="deneme"))
        assert sk_cog.mod == "canli"
        assert inter_yetkisiz.response.send_message.call_count == 1
        assert inter_yetkisiz.response.send_message.call_args.kwargs["ephemeral"] is True

        inter_yetkisiz.response.send_message.reset_mock()
        await teshis_cog.erlc_teshis.callback(teshis_cog, inter_yetkisiz)
        assert inter_yetkisiz.response.send_message.call_count == 1
        assert inter_yetkisiz.response.defer.call_count == 0

        # Yetkili kullanıcı ile /esk-mod (dosya yazma mock'lu)
        kaydedilen = []
        monkeypatch.setattr(sk_mod, "save_json_atomic", lambda p, d: (kaydedilen.append(d) or True))
        inter_yetkili = MagicMock()
        inter_yetkili.user = SimpleNamespace(id=888, roles=[SimpleNamespace(id=AYAR_YETKILI_ROL_ID)])
        inter_yetkili.response = MagicMock()
        inter_yetkili.response.send_message = AsyncMock()
        inter_yetkili.response.defer = AsyncMock()
        inter_yetkili.followup = MagicMock()
        inter_yetkili.followup.send = AsyncMock()

        await sk_cog.esk_mod.callback(sk_cog, inter_yetkili, discord.app_commands.Choice(name="deneme", value="deneme"))
        assert sk_cog.mod == "deneme"
        assert kaydedilen == [{"mod": "deneme"}]

        # Maskeleme ve kalıcılık kontrolleri
        assert _maskele("Bacon_Exe1341:3847447402") == "B***"
        monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
        monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
        monkeypatch.delenv("RAILWAY_SERVICE_ID", raising=False)
        durum, _, _ = _veri_kaliciligi_durumu()
        assert durum == "BİLİNMİYOR"

        # Yetkili /erlc-teshis (ağsız, sahte canlı çekim)
        monkeypatch.setattr(
            teshis_cog,
            "_canli_erlc_cek",
            AsyncMock(
                return_value=(
                    {
                        "Players": [{"Player": "Ahmet:1", "Team": "Civilian", "Location": {"LocationX": 1, "LocationZ": 2}}],
                        "KillLogs": [{"Killer": "Ahmet:1", "Killed": "Mehmet:2", "Weapon": "Beretta M9", "Timestamp": 1700000099}],
                    },
                    "sahte test",
                )
            ),
        )
        await teshis_cog.erlc_teshis.callback(teshis_cog, inter_yetkili)
        assert inter_yetkili.response.defer.call_count == 1
        assert inter_yetkili.followup.send.call_count >= 1
        embed = inter_yetkili.followup.send.call_args.kwargs["embed"]
        tam_metin = " ".join(f.value for f in embed.fields)
        assert "Ahmet" not in tam_metin  # İsim maskelenmiş olmalı
        assert "A***" in tam_metin
        assert "Beretta M9" in tam_metin

        # 15 saniye bekleme (cooldown) ikinci çağrıyı reddetmeli
        inter_yetkili.response.send_message.reset_mock()
        await teshis_cog.erlc_teshis.callback(teshis_cog, inter_yetkili)
        assert inter_yetkili.response.send_message.call_count == 1
        assert "beklemelisiniz" in inter_yetkili.response.send_message.call_args.args[0]

        # 2000 karakteri aşan teşhis çıktısı birden fazla embed'e bölünmeli
        uzun_bolumler = [(f"Bölüm {i}", "X" * 800) for i in range(4)]
        bolunmus = teshis_cog._embedlere_bol(uzun_bolumler)
        assert len(bolunmus) >= 2

    asyncio.run(_run())


def test_volume_bosken_yedek_katalog_ve_eslesme_yuklenir(monkeypatch, tmp_path):
    """Railway Volume /app/data klasörünü gizlese bile 33 silahlık yedek katalog ve eşleşme yüklenmeli."""
    eksik_silahlar = tmp_path / "silahlar.json"
    eksik_eslesme = tmp_path / "silah_eslesme.json"
    monkeypatch.setattr(sk_mod, "SILAHLAR_FILE", str(eksik_silahlar))
    monkeypatch.setattr(sk_mod, "SILAH_ESLESME_FILE", str(eksik_eslesme))
    monkeypatch.setattr(sk_mod, "_mod_yukle", lambda: "canli")

    bot = MagicMock()
    cog = SilahKontrol(bot)

    assert len(cog.katalog_norm) == 33
    assert len(cog.eslesme) == 33
    assert eksik_eslesme.exists()  # Boş Volume'da otomatik tohumlanmalı
    assert eslesen_envanter_silahi("Beretta M9", {"Beretta 92": 1}, cog.eslesme) == "Beretta 92"
    assert eslesen_envanter_silahi("Colt M1911", {"Colt 1911": 1}, cog.eslesme) == "Colt 1911"


def test_live_radar_takim_ayristirma_ve_uc_uca_esk(monkeypatch, tmp_path):
    """LiveRadar -> erlc_kill_log -> SilahKontrol uçtan uca akışı (ağsız, sahte ER:LC yanıtı)."""
    import cogs.live_radar as lr_mod
    from cogs.live_radar import LiveRadar

    async def _run():
        monkeypatch.setattr(lr_mod, "KILLER_FILE", str(tmp_path / "gunluk_killer.json"))
        monkeypatch.setattr(lr_mod, "DASHBOARD_FILE", str(tmp_path / "radar_dashboard.json"))
        monkeypatch.setenv("ERLC_API_KEY", "test-sahte-anahtar")

        sahte_yanit_veri = {
            "CurrentPlayers": 3,
            "Players": [
                {
                    "Player": "SivilOyuncu:101",
                    "Team": "Civilian",
                    "Location": {"LocationX": 10.0, "LocationZ": 20.0, "PostalCode": "205", "StreetName": "Main"},
                },
                {
                    "Player": "PolisOyuncu:102",
                    "Team": "Police",
                    "Location": {"LocationX": 30.0, "LocationZ": 40.0, "PostalCode": "206", "StreetName": "Oak"},
                },
                {
                    "Player": "TakimsizOyuncu:103",
                    "Location": {"LocationX": 50.0, "LocationZ": 60.0, "PostalCode": "207", "StreetName": "Pine"},
                },
            ],
            "KillLogs": [
                {"Killer": "SivilOyuncu:101", "Killed": "HedefA:201", "Weapon": "Beretta M9", "Timestamp": 1700001001},
                {"Killer": "PolisOyuncu:102", "Killed": "HedefB:202", "Weapon": "Glock 17", "Timestamp": 1700001002},
                {"Killer": "TakimsizOyuncu:103", "Killed": "HedefC:203", "Weapon": "AK47", "Timestamp": 1700001003},
            ],
        }

        class _SahteResp:
            status = 200
            headers = {}

            async def json(self):
                return sahte_yanit_veri

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class _SahteSession:
            def get(self, *args, **kwargs):
                return _SahteResp()

        gonderilen_pmler = []

        async def sahte_gonderici(metin: str):
            gonderilen_pmler.append(metin)
            return (True, None)

        kuyruk = KomutKuyrugu(sahte_gonderici)
        kuyruk.ARALIK = 0.0
        kuyruk.baslat()

        sahte_kanal = MagicMock()
        sahte_kanal.send = AsyncMock()
        yakalanan_olaylar = []

        bot = MagicMock()
        bot.is_ready = MagicMock(return_value=True)
        bot.erlc_kuyruk = kuyruk
        bot.get_channel = MagicMock(side_effect=lambda cid: sahte_kanal if cid == ESK_LOG_KANAL_ID else None)
        bot.fetch_channel = AsyncMock(return_value=None)
        bot.dispatch = MagicMock(side_effect=lambda ev, *args: yakalanan_olaylar.append((ev, args)))

        radar = LiveRadar(bot)
        try:
            radar.arkaplan_konum_loop.cancel()
            radar.discord_dashboard_loop.cancel()
            radar.get_session = AsyncMock(return_value=_SahteSession())

            bot.get_cog = MagicMock(side_effect=lambda ad: radar if ad == "LiveRadar" else None)
            monkeypatch.setattr(sk_mod, "_mod_yukle", lambda: "canli")
            monkeypatch.setattr(sk_mod, "roblox_to_discord", lambda rid, rad="": 9000 + int(rid))
            monkeypatch.setattr(sk_mod, "_get_raw_data", lambda: {"users": {}})
            sk_cog = SilahKontrol(bot)
            teshis_cog = ErlcTeshis(bot)

            await radar.arkaplan_konum_loop.coro(radar)

            assert radar.aktif_oyuncular["SivilOyuncu"]["team"] == "Civilian"
            assert radar.aktif_oyuncular["PolisOyuncu"]["team"] == "Police"
            assert radar.aktif_oyuncular["TakimsizOyuncu"]["team"] is None
            assert len(yakalanan_olaylar) == 3

            for ev, args in yakalanan_olaylar:
                assert ev == "erlc_kill_log"
                await sk_cog.kill(*args)
            await asyncio.sleep(0.02)

            # Sadece SivilOyuncu ihlal üretmeli; Polis muaf; TakimsizOyuncu atlanan_takim
            assert sk_cog.sayaclar["uyari"] == 1
            assert sk_cog.sayaclar["atlanan_takim"] == 1
            assert sahte_kanal.send.call_count == 1
            assert len(gonderilen_pmler) == 1
            assert gonderilen_pmler[0].startswith(":pm SivilOyuncu ")

            # Takım alanı None olan önbellekte /erlc-teshis Team=hayır raporlamalı
            radar.aktif_oyuncular = {"TakimsizOyuncu": radar.aktif_oyuncular["TakimsizOyuncu"]}
            ozet = teshis_cog._canli_veri_ozeti(None, "önbellek test")
            assert "Team=`hayır`" in ozet
        finally:
            radar.arkaplan_konum_loop.cancel()
            radar.discord_dashboard_loop.cancel()
            kuyruk.durdur()

    asyncio.run(_run())
