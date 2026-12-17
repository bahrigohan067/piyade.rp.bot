# -*- coding: utf-8 -*-
"""
cogs/gasp.py için çevrimdışı (ağsız) birim ve akış testleri.
Sahte bot, kanal, DM, kuyruk ve geçici envanter/kayıt dosyaları kullanılır.
"""

import asyncio
import json
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

import cogs.gasp as gasp_mod
from cogs.gasp import (
    AYAR_YETKILI_ROL_ID,
    LOG_KANAL_ID,
    ONAY_SURESI_SN,
    SECIM_SURESI_SN,
    Gasp,
    GaspButon,
    SecimView,
)
from utils.erlc_router import KOMUTLAR, Ctx
from utils.storage import load_json, save_json_atomic


class _SahteKuyruk:
    def __init__(self):
        self.cagrilar = []

    async def ekle(self, metin: str, oncelik: int = 1):
        self.cagrilar.append((metin, oncelik))
        return (True, None)


def _sahte_etkilesim(user_id: int, roller=None, client=None):
    it = MagicMock()
    it.user = SimpleNamespace(id=user_id, roles=[SimpleNamespace(id=r) for r in (roller or [])])
    it.client = client
    it.response = MagicMock()
    it.response.is_done = MagicMock(return_value=False)
    it.response.send_message = AsyncMock()
    it.response.edit_message = AsyncMock()
    it.response.defer = AsyncMock()
    it.followup = MagicMock()
    it.followup.send = AsyncMock()
    it.message = MagicMock()
    it.message.edit = AsyncMock()
    return it


def _sahte_kanit(content_type="image/png", size=1024, filename="kanit.png"):
    att = MagicMock()
    att.content_type = content_type
    att.size = size
    att.filename = filename
    att.to_file = AsyncMock(return_value=f"FILE:{filename}")
    return att


def _sahte_ortam(
    monkeypatch,
    tmp_path,
    *,
    konumlar=None,
    r2d=None,
    d2r=None,
    envanter_users=None,
    dm_forbidden=False,
    radar_aktif=None,
):
    kayit_file = tmp_path / "gasp_kayitlari.json"
    ayar_file = tmp_path / "erlc_ayar.json"
    env_file = tmp_path / "envanter_verileri.json"

    save_json_atomic(str(env_file), {"users": envanter_users or {}})

    monkeypatch.setattr(gasp_mod, "GASP_KAYIT_FILE", str(kayit_file))
    monkeypatch.setattr(gasp_mod, "ERLC_AYAR_FILE", str(ayar_file))
    monkeypatch.setattr(
        gasp_mod,
        "_get_raw_data",
        lambda: load_json(str(env_file), {"users": {}}),
    )
    monkeypatch.setattr(
        gasp_mod,
        "_save_raw_data",
        lambda d: save_json_atomic(str(env_file), d),
    )

    r2d_map = r2d if r2d is not None else {1001: 7001, 2002: 7002, 3003: 7003}
    monkeypatch.setattr(gasp_mod, "roblox_to_discord", lambda rid, rad="": r2d_map.get(int(rid)))

    d2r_map = d2r if d2r is not None else {7001: ("Katil", "1001"), 7002: ("Magdur", "2002"), 7003: ("Baska", "3003")}
    monkeypatch.setattr(gasp_mod, "discord_to_roblox", lambda did, dn="": d2r_map.get(int(did), (None, None)))

    async def sahte_taze(_bot):
        return konumlar

    monkeypatch.setattr(gasp_mod, "taze_konumlar", sahte_taze)

    sahte_log_mesaj = MagicMock()
    sahte_log_mesaj.id = 999001
    sahte_log_mesaj.edit = AsyncMock()

    sahte_log_kanal = MagicMock()
    sahte_log_kanal.send = AsyncMock(return_value=sahte_log_mesaj)
    sahte_log_kanal.fetch_message = AsyncMock(return_value=sahte_log_mesaj)

    sahte_kullanicilar = {}
    for dc_id in (7001, 7002, 7003):
        u = MagicMock()
        if dm_forbidden and dc_id == 7001:
            u.send = AsyncMock(side_effect=discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "kapali"))
        else:
            u.send = AsyncMock(return_value=MagicMock(id=888000 + dc_id))
        sahte_kullanicilar[dc_id] = u

    sahte_radar = SimpleNamespace(aktif_oyuncular=radar_aktif if radar_aktif is not None else {})
    kuyruk = _SahteKuyruk()

    bot = MagicMock()
    bot.erlc_kuyruk = kuyruk
    bot.add_dynamic_items = MagicMock()
    bot.get_channel = MagicMock(side_effect=lambda cid: sahte_log_kanal if cid == LOG_KANAL_ID else None)
    bot.fetch_channel = AsyncMock(return_value=sahte_log_kanal)
    bot.get_user = MagicMock(side_effect=lambda did: sahte_kullanicilar.get(int(did)))
    bot.fetch_user = AsyncMock(side_effect=lambda did: sahte_kullanicilar.get(int(did)))
    bot.wait_until_ready = AsyncMock()

    cog = Gasp(bot)

    def _get_cog(ad):
        if ad == "Gasp":
            return cog
        if ad == "LiveRadar":
            return sahte_radar
        return None

    bot.get_cog = MagicMock(side_effect=_get_cog)
    return cog, bot, kuyruk, sahte_log_kanal, sahte_log_mesaj, sahte_kullanicilar, kayit_file, env_file, ayar_file


def _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=10.0, z=20.0, zaman=None, silah="Beretta M9"):
    ts = int(zaman if zaman is not None else time.time())
    cog.depo.ekle(
        {
            "id": f"{ts}:{killer_rid}:{victim_rid}",
            "killer_rid": killer_rid,
            "killer_ad": "Katil" if killer_rid == 1001 else "Baska",
            "victim_rid": victim_rid,
            "victim_ad": "Magdur",
            "silah": silah,
            "zaman": ts,
            "konum": {"x": x, "z": z, "postal": "210", "street": "Main St"} if x is not None else None,
            "gasplandi": False,
        }
    )


def test_dinleyici_depo_kaydi_ve_kendi_kendini_oldurme(monkeypatch, tmp_path):
    async def _run():
        assert "gasp" in KOMUTLAR
        radar_aktif = {"Magdur": {"roblox_id": "2002", "x": 55.0, "z": 66.0, "postal": "301", "street": "Oak"}}
        cog, *_ = _sahte_ortam(monkeypatch, tmp_path, radar_aktif=radar_aktif)

        ts = int(time.time())
        # 1) Normal kill + pos_info
        await cog.kill(
            {"Killer": "Katil:1001", "Killed": "Magdur:2002", "Weapon": "AK47", "Timestamp": ts},
            {"x": 12.0, "z": 34.0, "postal": "210", "street": "Main"},
        )
        assert len(cog.depo.kayitlar) == 1
        k1 = cog.depo.kayitlar[0]
        assert k1["id"] == f"{ts}:1001:2002"
        assert k1["konum"] == {"x": 12.0, "z": 34.0, "postal": "210", "street": "Main"}
        assert k1["gasplandi"] is False

        # 2) pos_info boş -> LiveRadar.aktif_oyuncular içindeki kurbanın konumuna düşer
        await cog.kill(
            {"Killer": "Katil:1001", "Killed": "Magdur:2002", "Weapon": "Beretta M9", "Timestamp": ts + 1},
            {},
        )
        assert len(cog.depo.kayitlar) == 2
        assert cog.depo.kayitlar[1]["konum"]["x"] == 55.0

        # 3) Kendi kendini öldürme depoya GİRMEZ
        await cog.kill(
            {"Killer": "Katil:1001", "Killed": "Katil:1001", "Weapon": "AK47", "Timestamp": ts + 2},
            {"x": 1.0, "z": 1.0},
        )
        assert len(cog.depo.kayitlar) == 2

    asyncio.run(_run())


def test_oyun_gasp_mesafe_baskasinin_oldurmesi_ve_cift_gasp(monkeypatch, tmp_path):
    async def _run():
        konumlar = {"Katil": {"roblox_id": "1001", "x": 10.0, "z": 20.0}}
        cog, bot, kuyruk, log_kanal, _, _, kayit_file, _, _ = _sahte_ortam(monkeypatch, tmp_path, konumlar=konumlar)

        # 1) 6 birim dışında -> reddedilir
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=30.0, z=20.0)
        ok, msg = await cog.gasp_baslat(1001, kaynak="oyun")
        assert ok is False
        assert "Yakininda gasp edilecek bir olum yok." == msg

        # 2) Başkasının (3003) öldürdüğü kişi için 1001 gasp açamaz
        cog.depo.kayitlar.clear()
        _kill_ekle(cog, killer_rid=3003, victim_rid=2002, x=11.0, z=20.0)
        ok, _ = await cog.gasp_baslat(1001, kaynak="oyun")
        assert ok is False

        # 3) 6 birim içinde -> talep oluşur, log mesajında sadece mağdur etiketlenir
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=13.0, z=24.0)  # mesafe = 5.0
        await cog.oyun_gasp(Ctx(bot=bot, roblox_ad="Katil", roblox_id=1001, args=[], ham=";gasp"))
        await asyncio.sleep(0)
        assert log_kanal.send.call_count == 1
        kw = log_kanal.send.call_args.kwargs
        assert kw["content"] == "<@7002>"
        am = kw["allowed_mentions"]
        assert am.everyone is False and am.roles is False
        assert len(am.users) == 1 and am.users[0].id == 7002
        assert any("Gasp talebi olusturuldu." in m for m, _ in kuyruk.cagrilar)
        assert kayit_file.exists()

        # 4) Aynı öldürme iki kez gasp edilemez
        ok2, _ = await cog.gasp_baslat(1001, kaynak="oyun")
        assert ok2 is False
        assert log_kanal.send.call_count == 1

    asyncio.run(_run())


def test_slash_gasp_dosya_turu_boyut_ve_30_dk_siniri(monkeypatch, tmp_path):
    async def _run():
        cog, _, _, log_kanal, *_ = _sahte_ortam(monkeypatch, tmp_path)
        kisi = SimpleNamespace(id=7002)

        # 1) Yanlış dosya türü reddedilir
        it = _sahte_etkilesim(7001)
        await cog.slash_gasp.callback(cog, it, kisi, _sahte_kanit(content_type="text/plain"))
        assert "görsel" in it.response.send_message.call_args.args[0]
        assert log_kanal.send.call_count == 0

        # 2) 25 MB üstü reddedilir
        it_big = _sahte_etkilesim(7001)
        await cog.slash_gasp.callback(cog, it_big, kisi, _sahte_kanit(size=26 * 1024 * 1024))
        assert "25 MB" in it_big.response.send_message.call_args.args[0]

        # 3) 30 dk'dan eski kayıt reddedilir
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, zaman=time.time() - 2000)
        it_old = _sahte_etkilesim(7001)
        await cog.slash_gasp.callback(cog, it_old, kisi, _sahte_kanit())
        assert "Son 30 dakikada" in it_old.followup.send.call_args.args[0]
        assert log_kanal.send.call_count == 0

        # 4) Geçerli kayıt (uzak mesafe olsa bile kanıtla kabul edilir)
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=9999.0, z=9999.0, zaman=time.time() - 60)
        it_ok = _sahte_etkilesim(7001)
        await cog.slash_gasp.callback(cog, it_ok, kisi, _sahte_kanit(filename="delil.png"))
        assert log_kanal.send.call_count == 1
        assert log_kanal.send.call_args.kwargs["file"] == "FILE:delil.png"

    asyncio.run(_run())


def test_buton_yetki_red_onay_ve_dm_kapali(monkeypatch, tmp_path):
    async def _run():
        konumlar = {"Katil": {"roblox_id": "1001", "x": 10.0, "z": 20.0}}
        env = {"7002": {"cash": 300, "bank": 5000, "inventory": {"Levye": 2}}}
        cog, bot, _, _, log_mesaj, kullanicilar, kayit_file, _, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, envanter_users=env
        )
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=11.0, z=20.0)
        ok, _ = await cog.gasp_baslat(1001, kaynak="oyun")
        assert ok is True
        gid = next(iter(load_json(str(kayit_file))["kayitlar"].keys()))

        # DynamicItem regex ayrıştırması ve from_custom_id doğrulaması
        m = GaspButon.__discord_ui_compiled_template__.fullmatch(f"gasp:onay:{gid}")
        assert m is not None and m["eylem"] == "onay" and m["id"] == gid
        btn_obj = await GaspButon.from_custom_id(None, None, m)
        assert btn_obj.eylem == "onay" and btn_obj.gid == gid

        # 1) Mağdur dışında biri basınca hiçbir şey değişmez
        it_baska = _sahte_etkilesim(7001, client=bot)
        await cog.buton(it_baska, "onay", gid)
        assert "yalnızca mağdur" in it_baska.response.send_message.call_args.args[0]
        assert load_json(str(kayit_file))["kayitlar"][gid]["durum"] == "bekliyor"

        # 2) Red: durum reddedildi, butonlar kalkar (view=None)
        it_red = _sahte_etkilesim(7002, client=bot)
        await cog.buton(it_red, "red", gid)
        assert it_red.response.defer.call_count == 1
        assert load_json(str(kayit_file))["kayitlar"][gid]["durum"] == "reddedildi"
        assert log_mesaj.edit.call_args.kwargs["view"] is None

        # 3) Onay: durum onaylandi, öldürene seçim DM'i gider
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=11.0, z=20.0, zaman=time.time() + 5)
        ok2, _ = await cog.gasp_baslat(1001, kaynak="oyun")
        assert ok2 is True
        gid2 = [k for k in load_json(str(kayit_file))["kayitlar"].keys() if k != gid][0]
        try:
            it_onay = _sahte_etkilesim(7002, client=bot)
            await cog.buton(it_onay, "onay", gid2)
            assert load_json(str(kayit_file))["kayitlar"][gid2]["durum"] == "onaylandi"
            assert kullanicilar[7001].send.call_count == 1
            assert isinstance(kullanicilar[7001].send.call_args.kwargs["view"], SecimView)
        finally:
            cog.cog_unload()

        # 4) Onay ama öldürenin DM'i kapalı -> beklemede
        cog_dm, bot_dm, _, _, _, _, kf_dm, _, _ = _sahte_ortam(
            monkeypatch, tmp_path / "dm", konumlar=konumlar, envanter_users=env, dm_forbidden=True
        )
        (tmp_path / "dm").mkdir(exist_ok=True)
        _kill_ekle(cog_dm, killer_rid=1001, victim_rid=2002, x=11.0, z=20.0)
        assert (await cog_dm.gasp_baslat(1001, kaynak="oyun"))[0] is True
        gid_dm = next(iter(load_json(str(kf_dm))["kayitlar"].keys()))
        await cog_dm.buton(_sahte_etkilesim(7002, client=bot_dm), "onay", gid_dm)
        assert load_json(str(kf_dm))["kayitlar"][gid_dm]["durum"] == "beklemede"

    asyncio.run(_run())


def test_devir_nakit_esya_yoksa_ve_cift_secim_engeli(monkeypatch, tmp_path):
    async def _run():
        env = {
            "7001": {"cash": 50, "bank": 5000, "inventory": {}},
            "7002": {"cash": 100, "bank": 9000, "inventory": {"Levye": 1}},
        }
        konumlar = {"Katil": {"roblox_id": "1001", "x": 10.0, "z": 20.0}}
        cog, bot, _, _, _, _, kayit_file, env_file, _ = _sahte_ortam(
            monkeypatch, tmp_path, konumlar=konumlar, envanter_users=env
        )

        # 1) Nakit: cash 100 -> öldürene 33, mağdurda 67, banka (9000) değişmez
        ok, _, _ = await cog.devret(7002, 7001, "__nakit__")
        assert ok is True
        veri = load_json(str(env_file))
        assert veri["users"]["7002"]["cash"] == 67
        assert veri["users"]["7002"]["bank"] == 9000
        assert veri["users"]["7001"]["cash"] == 83

        # 2) Nakit: cash 2 -> 2 // 3 == 0 -> reddedilir
        veri["users"]["7002"]["cash"] = 2
        save_json_atomic(str(env_file), veri)
        ok_az, _, _ = await cog.devret(7002, 7001, "__nakit__")
        assert ok_az is False
        assert load_json(str(env_file))["users"]["7002"]["cash"] == 2

        # 3) Eşya: 1 adet taşınır, mağdurda 0 kalırsa anahtar silinir
        ok_e, _, alinan = await cog.devret(7002, 7001, "Levye")
        assert ok_e is True and alinan == "Levye x1"
        veri = load_json(str(env_file))
        assert "Levye" not in veri["users"]["7002"]["inventory"]
        assert veri["users"]["7001"]["inventory"]["Levye"] == 1

        # 4) Eşya devirden önce gitmişse -> "artık mağdurda yok", iki taraf değişmez
        ok_yok, msg_yok, _ = await cog.devret(7002, 7001, "Levye")
        assert ok_yok is False
        assert "artık mağdurda yok" in msg_yok
        assert load_json(str(env_file))["users"]["7001"]["inventory"]["Levye"] == 1

        # 5) Yeni öldüren profili (7003) get_user_profile varsayılanlarıyla (1000/5000/{}) açılır
        veri = load_json(str(env_file))
        veri["users"]["7002"]["cash"] = 90
        save_json_atomic(str(env_file), veri)
        ok_yeni, _, _ = await cog.devret(7002, 7003, "__nakit__")
        assert ok_yeni is True
        veri = load_json(str(env_file))
        assert veri["users"]["7003"] == {"cash": 1030, "bank": 5000, "inventory": {}}

        # 6) Çift seçim ikinci kez devir yapmaz
        veri["users"]["7002"]["inventory"] = {"Bıçak": 2}
        save_json_atomic(str(env_file), veri)
        _kill_ekle(cog, killer_rid=1001, victim_rid=2002, x=11.0, z=20.0)
        assert (await cog.gasp_baslat(1001, kaynak="oyun"))[0] is True
        gid = next(iter(load_json(str(kayit_file))["kayitlar"].keys()))
        try:
            await cog.buton(_sahte_etkilesim(7002, client=bot), "onay", gid)
            await cog.secim_yapildi(gid, "Bıçak", _sahte_etkilesim(7001))
            await cog.secim_yapildi(gid, "Bıçak", _sahte_etkilesim(7001))  # İkinci deneme
            veri = load_json(str(env_file))
            assert veri["users"]["7002"]["inventory"]["Bıçak"] == 1  # Yalnızca 1 kez alınmış olmalı
            assert veri["users"]["7001"]["inventory"]["Bıçak"] == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())


def test_30_esya_sayfalama_sure_dolumu_ve_gasp_ayar(monkeypatch, tmp_path):
    async def _run():
        cog, _, _, _, log_mesaj, _, kayit_file, _, ayar_file = _sahte_ortam(monkeypatch, tmp_path)

        # 1) 30 eşya + nakit -> sayfa 1: 25 seçenek (24 eşya + 1 nakit), sayfa 2: 7 seçenek (6 eşya + 1 nakit)
        esyalar = [(f"Esya{i:02d}", i + 1) for i in range(30)]
        v0 = SecimView(cog, "abc123def456", 7001, "Magdur", esyalar, nakit_payi=50, sayfa=0)
        assert len(v0.select_menu.options) == 25
        assert v0.select_menu.options[0].value == "__nakit__"

        sonraki_btn = next(c for c in v0.children if isinstance(c, discord.ui.Button) and "Sonraki" in c.label)
        it_sayfa = _sahte_etkilesim(7001)
        await sonraki_btn.callback(it_sayfa)
        v1 = it_sayfa.response.edit_message.call_args.kwargs["view"]
        assert v1.sayfa == 1
        assert len(v1.select_menu.options) == 7  # 6 kalan eşya + 1 nakit
        assert v1.select_menu.options[0].value == "__nakit__"

        # 2) Süre dolunca suresi_doldu
        simdi = time.time()
        save_json_atomic(
            str(kayit_file),
            {
                "kayitlar": {
                    "g1": {
                        "id": "g1",
                        "kill_id": "1:1001:2002",
                        "oldur_dc": 7001,
                        "magdur_dc": 7002,
                        "oldur_ad": "Katil",
                        "magdur_ad": "Magdur",
                        "silah": "AK47",
                        "konum_metni": "Posta: 210",
                        "durum": "bekliyor",
                        "log_mesaj_id": 999001,
                        "olusturma_ts": simdi - ONAY_SURESI_SN - 10,
                        "onay_ts": None,
                    },
                    "g2": {
                        "id": "g2",
                        "kill_id": "2:1001:2002",
                        "oldur_dc": 7001,
                        "magdur_dc": 7002,
                        "oldur_ad": "Katil",
                        "magdur_ad": "Magdur",
                        "silah": "AK47",
                        "konum_metni": "Posta: 210",
                        "durum": "onaylandi",
                        "log_mesaj_id": 999001,
                        "olusturma_ts": simdi - SECIM_SURESI_SN - 100,
                        "onay_ts": simdi - SECIM_SURESI_SN - 5,
                    },
                }
            },
        )
        await cog.suresi_dolanlari_kontrol_et()
        kayitlar = load_json(str(kayit_file))["kayitlar"]
        assert kayitlar["g1"]["durum"] == "suresi_doldu"
        assert kayitlar["g2"]["durum"] == "suresi_doldu"
        assert log_mesaj.edit.call_count == 2

        # 3) /gasp-ayar yetkisiz reddedilir, yetkili diğer anahtarları koruyarak kaydeder
        save_json_atomic(str(ayar_file), {"ilkyardim_mesafe": 12.0})
        it_yetkisiz = _sahte_etkilesim(555, roller=[111])
        await cog.gasp_ayar.callback(cog, it_yetkisiz, 15)
        assert cog.gasp_mesafe == 6.0

        it_aralik = _sahte_etkilesim(888, roller=[AYAR_YETKILI_ROL_ID])
        await cog.gasp_ayar.callback(cog, it_aralik, 150)
        assert cog.gasp_mesafe == 6.0

        it_yetkili = _sahte_etkilesim(888, roller=[AYAR_YETKILI_ROL_ID])
        await cog.gasp_ayar.callback(cog, it_yetkili, 15)
        assert cog.gasp_mesafe == 15.0
        assert load_json(str(ayar_file)) == {"ilkyardim_mesafe": 12.0, "gasp_mesafe": 15.0}

    asyncio.run(_run())


def test_yeniden_baslatmada_onaylandi_dm_en_fazla_bir_kez_gider(monkeypatch, tmp_path):
    async def _run():
        env = {"7002": {"cash": 300, "bank": 5000, "inventory": {"Levye": 1}}}
        cog, _, _, _, _, kullanicilar, kayit_file, _, _ = _sahte_ortam(monkeypatch, tmp_path, envanter_users=env)
        simdi = time.time()
        save_json_atomic(
            str(kayit_file),
            {
                "kayitlar": {
                    "r1": {
                        "id": "r1",
                        "kill_id": "10:1001:2002",
                        "oldur_dc": 7001,
                        "magdur_dc": 7002,
                        "oldur_ad": "Katil",
                        "magdur_ad": "Magdur",
                        "silah": "AK47",
                        "konum_metni": "Posta: 210",
                        "durum": "onaylandi",
                        "log_mesaj_id": 999001,
                        "olusturma_ts": simdi - 20,
                        "onay_ts": simdi - 10,
                        "dm_tekrar_gonderildi": False,
                    }
                }
            },
        )
        try:
            await cog._yarim_kalanlari_gonder()
            await cog._yarim_kalanlari_gonder()  # İkinci yeniden başlatmada tekrar gitmemeli
            assert kullanicilar[7001].send.call_count == 1
        finally:
            cog.cog_unload()

    asyncio.run(_run())
