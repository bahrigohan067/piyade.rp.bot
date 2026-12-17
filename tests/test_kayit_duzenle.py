# -*- coding: utf-8 -*-
"""
cogs/kayit_duzenle.py için çevrimdışı (ağsız) birim ve eşzamanlılık testleri.
Her test izole geçici kayit_data.json üzerinde çalışır; gerçek veriye dokunulmaz.
"""

import asyncio
import copy
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

import cogs.kayit_duzenle as kd_mod
import cogs.registration as reg_mod
from cogs.kayit_duzenle import YETKILI_ROL_ID, KayitDuzenle, KayitDuzenleModal
from utils.storage import load_json, save_json_atomic


def _ornek_veri():
    return {
        "kullanicilar": {
            "5001": {
                "discord_id": 5001,
                "asama": "tamamlandi",
                "gercek_ad": "Ahmet Yılmaz",
                "cinsiyet": "Erkek",
                "roblox_id": "123456",
                "roblox_ad": "AhmetRBLX",
                "roblox_gorunen_ad": "AhmetDisplay",
                "roblox_avatar": "https://example.com/avatar.png",
                "karakter": {"ad": "John Carter", "yas": 24, "tarih": 1700000000},
                "final": {"yetkili_id": 1, "tarih": 1700000001, "nick": "John Carter | AhmetRBLX", "roller": "Üye"},
                "dosya_mesaj_id": 44444,
            },
            "5002": {
                "discord_id": 5002,
                "asama": "tamamlandi",
                "gercek_ad": "Mehmet Demir",
                "cinsiyet": "Erkek",
                "roblox_id": "654321",
                "roblox_ad": "MehmetRBLX",
                "karakter": {"ad": "Mike Ross", "yas": 28, "tarih": 1700000000},
                "final": {"yetkili_id": 1, "tarih": 1700000001, "nick": "Mike Ross | MehmetRBLX", "roller": "Üye"},
            },
            "5003": {
                "discord_id": 5003,
                "asama": "karakter_bekliyor",
                "gercek_ad": "Eksik Kayit",
                "cinsiyet": "Erkek",
                "roblox_id": "999999",
                "roblox_ad": "EksikRBLX",
            },
        },
        "roblox_index": {"123456": "5001", "654321": "5002", "999999": "5003"},
        "kullanilan_karakterler": {
            "john carter": {"ad": "John Carter", "uid": 5001, "tarih": 1700000000},
            "mike ross": {"ad": "Mike Ross", "uid": 5002, "tarih": 1700000000},
        },
        "silinecek_threadler": {},
        "ck_basvurulari": {},
        "ck_gecmisi": {},
    }


def _ortam_kur(monkeypatch, tmp_path, *, veri=None, log_kanal_id=None, edit_forbidden=False):
    dosya = tmp_path / "kayit_data.json"
    save_json_atomic(str(dosya), veri if veri is not None else _ornek_veri())

    monkeypatch.setattr(reg_mod, "DATA_PATH", str(dosya))
    monkeypatch.setattr(reg_mod, "_VERI", None)
    monkeypatch.setattr(reg_mod, "_KILITLER", {})

    if log_kanal_id is not None:
        monkeypatch.setenv("KAYIT_LOG_KANAL_ID", str(log_kanal_id))
    else:
        monkeypatch.delenv("KAYIT_LOG_KANAL_ID", raising=False)

    dosya_mock = AsyncMock()
    monkeypatch.setattr(kd_mod, "dosya_guncelle", dosya_mock)

    sahte_log_kanal = MagicMock()
    sahte_log_kanal.send = AsyncMock()
    sahte_duyuru_kanal = MagicMock()
    sahte_duyuru_kanal.send = AsyncMock()

    bot = MagicMock()
    bot.get_channel = MagicMock(
        side_effect=lambda cid: sahte_log_kanal
        if (log_kanal_id is not None and cid == int(log_kanal_id))
        else (sahte_duyuru_kanal if cid == reg_mod.KAYIT_LOG_KANAL_ID else None)
    )
    bot.fetch_channel = AsyncMock(return_value=None)

    sahte_guild = SimpleNamespace(members=[])

    def _uye_yap(uid, nick="John Carter | AhmetRBLX"):
        u = MagicMock()
        u.id = uid
        u.nick = nick
        u.display_name = nick
        u.mention = f"<@{uid}>"
        u.guild = sahte_guild
        if edit_forbidden:
            u.edit = AsyncMock(
                side_effect=discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "hiyerarsi")
            )
        else:
            u.edit = AsyncMock()
        return u

    cog = KayitDuzenle(bot)
    return cog, bot, dosya, dosya_mock, sahte_log_kanal, sahte_duyuru_kanal, _uye_yap


def _etkilesim(user_id, roller=None, client=None):
    it = MagicMock()
    it.user = SimpleNamespace(id=user_id, roles=[SimpleNamespace(id=r) for r in (roller or [])])
    it.client = client
    it.response = MagicMock()
    it.response.is_done = MagicMock(return_value=False)
    it.response.send_message = AsyncMock()
    it.response.send_modal = AsyncMock()
    it.response.defer = AsyncMock()
    it.followup = MagicMock()
    it.followup.send = AsyncMock()
    return it


def _sahte_modal(gercek_ad, karakter_ad, karakter_yas, cinsiyet, baslangic=None):
    m = SimpleNamespace(
        gercek_ad=SimpleNamespace(value=gercek_ad),
        karakter_ad=SimpleNamespace(value=karakter_ad),
        karakter_yas=SimpleNamespace(value=str(karakter_yas)),
        cinsiyet=SimpleNamespace(value=cinsiyet),
    )
    if baslangic is not None:
        m.baslangic = baslangic
    return m


def test_yetki_kayitsiz_ve_komut_adi(monkeypatch, tmp_path):
    async def _run():
        cog, bot, _, _, _, _, uye_yap = _ortam_kur(monkeypatch, tmp_path)
        assert cog.kayit_duzenle.name == "kayıt-düzenle"

        uye = uye_yap(5001)
        # 1) Yetkisiz kullanıcı komutta reddedilir
        it_yok = _etkilesim(999, roller=[111], client=bot)
        await cog.kayit_duzenle.callback(cog, it_yok, uye)
        assert it_yok.response.send_modal.call_count == 0
        assert it_yok.response.send_message.call_args.kwargs["ephemeral"] is True

        # 2) Yetkisiz kullanıcı on_submit / uygula'da da reddedilir
        it_submit = _etkilesim(999, roller=[], client=bot)
        modal = _sahte_modal("Yeni", "Jane Doe", "25", "Kız")
        await cog.uygula(it_submit, uye, modal)
        assert it_submit.response.defer.call_count == 0
        assert it_submit.response.send_message.call_count == 1
        assert reg_mod.kayit_al(5001)["gercek_ad"] == "Ahmet Yılmaz"

        # 3) Kayıtsız kişi (9999) ve tamamlanmamış kayıt (5003) reddedilir
        for uid in (9999, 5003):
            it_yetkili = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
            await cog.kayit_duzenle.callback(cog, it_yetkili, uye_yap(uid))
            assert "Kayıt bulunamadı" in it_yetkili.response.send_message.call_args.args[0]
            assert it_yetkili.response.send_modal.call_count == 0

        # 4) Geçerli kayıt için modal mevcut değerlerle önceden dolu açılır
        it_ok = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.kayit_duzenle.callback(cog, it_ok, uye)
        assert it_ok.response.send_modal.call_count == 1
        acilan = it_ok.response.send_modal.call_args.args[0]
        assert isinstance(acilan, KayitDuzenleModal)
        assert acilan.gercek_ad.default == "Ahmet Yılmaz"
        assert acilan.karakter_ad.default == "John Carter"
        assert acilan.karakter_yas.default == "24"
        assert acilan.cinsiyet.default == "Erkek"

    asyncio.run(_run())


def test_yas_ve_cinsiyet_dogrulamasi(monkeypatch, tmp_path):
    async def _run():
        cog, bot, _, _, _, _, uye_yap = _ortam_kur(monkeypatch, tmp_path)
        uye = uye_yap(5001)

        # 17, 121, "abc" reddedilir
        for kotu_yas in ("17", "121", "abc", ""):
            it = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
            await cog.uygula(it, uye, _sahte_modal("Ahmet Yılmaz", "John Carter", kotu_yas, "Erkek"))
            assert reg_mod.kayit_al(5001)["karakter"]["yas"] == 24

        # Geçersiz cinsiyet reddedilir
        it_c = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_c, uye, _sahte_modal("Ahmet Yılmaz", "John Carter", "24", "uzayli"))
        assert "Cinsiyet geçersiz" in it_c.followup.send.call_args.args[0]

        # 18 kabul edilir
        it_18 = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_18, uye, _sahte_modal("Ahmet Yılmaz", "John Carter", "18", "Erkek"))
        assert reg_mod.kayit_al(5001)["karakter"]["yas"] == 18

        # 120 kabul edilir
        it_120 = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_120, uye, _sahte_modal("Ahmet Yılmaz", "John Carter", "120", "kiz"))
        assert reg_mod.kayit_al(5001)["karakter"]["yas"] == 120
        assert reg_mod.kayit_al(5001)["cinsiyet"] == "Kız"

    asyncio.run(_run())


def test_guncelleme_roblox_koruma_indeks_degisiklik_yok_ve_log(monkeypatch, tmp_path, caplog):
    async def _run():
        cog, bot, dosya, dosya_mock, _, duyuru_kanal, uye_yap = _ortam_kur(monkeypatch, tmp_path)
        uye = uye_yap(5001)

        onceki = copy.deepcopy(load_json(str(dosya)))
        kaydet_sayaci = [0]
        gercek_kaydet = kd_mod._kaydet

        async def sayacli_kaydet():
            kaydet_sayaci[0] += 1
            await gercek_kaydet()

        monkeypatch.setattr(kd_mod, "_kaydet", sayacli_kaydet)

        # 1) Değişiklik yoksa dosyaya yazılmaz
        it_ayni = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_ayni, uye, _sahte_modal("Ahmet Yılmaz", "John Carter", "24", "Erkek"))
        assert "Değişiklik yok" in it_ayni.followup.send.call_args.args[0]
        assert kaydet_sayaci[0] == 0

        # 2) Başkasına ait karakter adı ("Mike Ross") reddedilir
        it_cakisma = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_cakisma, uye, _sahte_modal("Ahmet Yılmaz", "Mike Ross", "24", "Erkek"))
        assert "kullanılamaz" in it_cakisma.followup.send.call_args.args[0]
        assert kaydet_sayaci[0] == 0

        # 3) Geçerli güncelleme (KAYIT_LOG_KANAL_ID yok -> warning, genel duyuru kanalına YAZILMAZ)
        with caplog.at_level(logging.WARNING, logger="kayit.duzenle"):
            it_ok = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
            await cog.uygula(it_ok, uye, _sahte_modal("Ali Veli", "Alex Mercer", "30", "Erkek"))

        assert kaydet_sayaci[0] == 1
        assert dosya_mock.call_count == 1
        assert duyuru_kanal.send.call_count == 0
        assert any("KAYIT_LOG_KANAL_ID" in r.getMessage() for r in caplog.records)

        sonraki = load_json(str(dosya))
        k = sonraki["kullanicilar"]["5001"]
        assert k["gercek_ad"] == "Ali Veli"
        assert k["karakter"]["ad"] == "Alex Mercer"
        assert k["karakter"]["yas"] == 30
        assert k["final"]["nick"] == "Alex Mercer | AhmetRBLX"

        # Roblox alanları ve roblox_index ASLA değişmez
        for alan in ("roblox_id", "roblox_ad", "roblox_gorunen_ad", "roblox_avatar"):
            assert k[alan] == onceki["kullanicilar"]["5001"][alan]
        assert sonraki["roblox_index"] == onceki["roblox_index"]

        # kullanilan_karakterler indeksi: eski silindi, yeni eklendi
        assert "john carter" not in sonraki["kullanilan_karakterler"]
        assert sonraki["kullanilan_karakterler"]["alex mercer"]["uid"] == 5001

        # 4) Kendi eski adına geri dönebilir
        it_geri = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it_geri, uye, _sahte_modal("Ali Veli", "John Carter", "30", "Erkek"))
        sonraki2 = load_json(str(dosya))
        assert "alex mercer" not in sonraki2["kullanilan_karakterler"]
        assert sonraki2["kullanilan_karakterler"]["john carter"]["uid"] == 5001

    asyncio.run(_run())


def test_forbidden_nick_gecmis_limiti_ve_eszamanli_duzenleme(monkeypatch, tmp_path):
    async def _run():
        # 1) uye.edit Forbidden -> kayıt yine güncellenir, uyarı gider, log kanalına embed gider
        cog, bot, dosya, _, log_kanal, _, uye_yap = _ortam_kur(
            monkeypatch, tmp_path, log_kanal_id=777888, edit_forbidden=True
        )
        uye = uye_yap(5001)
        it = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
        await cog.uygula(it, uye, _sahte_modal("Yeni Isim", "Jack Ryan", "26", "Erkek"))

        assert load_json(str(dosya))["kullanicilar"]["5001"]["gercek_ad"] == "Yeni Isim"
        assert "rol hiyerarşisi" in it.followup.send.call_args.args[0]
        assert log_kanal.send.call_count == 1
        am = log_kanal.send.call_args.kwargs["allowed_mentions"]
        assert am.everyone is False and am.users is False and am.roles is False

        # 2) duzenleme_gecmisi en fazla 20 kayıt tutar
        for i in range(25):
            it_i = _etkilesim(888, roller=[YETKILI_ROL_ID], client=bot)
            await cog.uygula(it_i, uye, _sahte_modal(f"Ad {i}", "Jack Ryan", str(20 + (i % 40)), "Erkek"))
        gecmis = load_json(str(dosya))["kullanicilar"]["5001"]["duzenleme_gecmisi"]
        assert len(gecmis) == 20
        assert gecmis[-1]["degisen"]["gercek_ad"][1] == "Ad 24"

        # 3) Eşzamanlı iki düzenleme (aynı kullanıcı, asyncio.gather) birbirini ezmez
        cog2, bot2, dosya2, _, _, _, uye_yap2 = _ortam_kur(monkeypatch, tmp_path / "conc")
        uye2 = uye_yap2(5001)
        baslangic = {
            "gercek_ad": "Ahmet Yılmaz",
            "karakter_ad": "John Carter",
            "karakter_yas": "24",
            "cinsiyet": "Erkek",
        }
        m1 = _sahte_modal("Ahmet Yeni", "John Carter", "24", "Erkek", baslangic=baslangic)
        m2 = _sahte_modal("Ahmet Yılmaz", "John Carter", "35", "Erkek", baslangic=baslangic)

        gercek_kaydet = kd_mod._kaydet

        async def yavas_kaydet():
            await asyncio.sleep(0.01)
            await gercek_kaydet()

        monkeypatch.setattr(kd_mod, "_kaydet", yavas_kaydet)

        await asyncio.gather(
            cog2.uygula(_etkilesim(888, roller=[YETKILI_ROL_ID], client=bot2), uye2, m1),
            cog2.uygula(_etkilesim(889, roller=[YETKILI_ROL_ID], client=bot2), uye2, m2),
        )
        son = load_json(str(dosya2))["kullanicilar"]["5001"]
        assert son["gercek_ad"] == "Ahmet Yeni"
        assert son["karakter"]["yas"] == 35
        assert len(son["duzenleme_gecmisi"]) == 2

    asyncio.run(_run())
