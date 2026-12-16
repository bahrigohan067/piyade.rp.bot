# -*- coding: utf-8 -*-
"""
ER:LC oyun içi ";ilkyardım" komutu ve 3 aşamalı DM ilk yardım müdahale sistemi.
Komut girişi yalnızca utils/erlc_router.py üzerinden gelir; tüm giden :heal / :pm
komutları paylaşılan utils/erlc_komut.py kuyruğundan geçer.
"""

import asyncio
import logging
import math
import os
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands

from cogs.envanter_sistemi import _ENV_LOCK, _get_raw_data
from cogs.live_radar import roblox_to_discord
from utils.erlc_komut import ascii_temizle, pm_metnini_kisalt, varsayilan_kuyruk
from utils.erlc_konum import taze_konumlar
from utils.erlc_router import Ctx, komut
from utils.storage import load_json, save_json_atomic

log = logging.getLogger("ilkyardim")

# ── SABİTLER VE AYARLAR ──
MESAFE = 6
SURE_SN = 20
PANEL_SURE_SN = 120
KANAL_ID = 1582105537489797161
CANTA = "İlk Yardım Kiti"
SIRAYI_GOSTER = False
AYAR_YETKILI_ROL_ID = 1534712195709927605

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
ERLC_AYAR_FILE = os.path.join(DATA_DIR, "erlc_ayar.json")
TZ_TR = timezone(timedelta(hours=3))

# 3 müdahale türü için doğru aşama sıraları
DOGRU: Dict[str, List[Tuple[str, str]]] = {
    "acik_yara": [
        ("kontrol", "Durumu kontrol et"),
        ("sar", "Yarayı temiz bez ile sar"),
        ("stabilize", "Stabilize et (Güvenceye Al)"),
    ],
    "kirik": [
        ("kontrol", "Durumu kontrol et"),
        ("sabitle", "Kırık olan kısmı sabitle"),
        ("hastane", "Kişiye hastaneye gitmesi için yardımcı ol"),
    ],
    "diger": [
        ("kontrol", "Durumu kontrol et"),
        ("ilkyardim", "İlk yardım uygula"),
        ("stabilize", "Stabilize et"),
    ],
}

# Tür başlık, buton etiketi, emoji ve renk bilgileri
TUR_BILGI: Dict[str, Dict[str, Any]] = {
    "acik_yara": {
        "ad": "Açık yara",
        "emoji": "🩸",
        "aciklama": "Kanamalı, kesik ve delici yaralanmalarda kullanılır.",
        "buton_stili": discord.ButtonStyle.danger,
        "renk": discord.Color.red(),
    },
    "kirik": {
        "ad": "Kemik kırığı",
        "emoji": "🦴",
        "aciklama": "Kırık, çıkık ve ağır darbe durumlarında kullanılır.",
        "buton_stili": discord.ButtonStyle.primary,
        "renk": discord.Color.orange(),
    },
    "diger": {
        "ad": "Diğer Durumlar",
        "emoji": "🩺",
        "aciklama": "Bayılma, şok ve diğer acil sağlık durumlarında kullanılır.",
        "buton_stili": discord.ButtonStyle.success,
        "renk": discord.Color.blue(),
    },
}


def karisik(tur: str) -> List[Tuple[str, str]]:
    """Verilen türün 3 aşamasını doğru sırayla ASLA aynı olmayacak şekilde karıştırır."""
    dogru = DOGRU[tur]
    adaylar = dogru[:]
    while True:
        random.shuffle(adaylar)
        if [a[0] for a in adaylar] != [d[0] for d in dogru]:
            return adaylar


def _yetkili_mi(member: Any) -> bool:
    """Kullanıcının yalnızca izin verilen ayar rolüne sahip olup olmadığını kontrol eder."""
    return any(r.id == AYAR_YETKILI_ROL_ID for r in getattr(member, "roles", []))


def _ayar_yukle() -> Tuple[float, bool]:
    """data/erlc_ayar.json içinden ilkyardim_mesafe ve kalibrasyon ayarlarını okur."""
    veri = load_json(ERLC_AYAR_FILE, {})
    mesafe = float(MESAFE)
    kalibrasyon = True
    if isinstance(veri, dict):
        ham_mesafe = veri.get("ilkyardim_mesafe")
        if (
            isinstance(ham_mesafe, (int, float))
            and not isinstance(ham_mesafe, bool)
            and math.isfinite(ham_mesafe)
            and 1 <= float(ham_mesafe) <= 100
        ):
            mesafe = float(ham_mesafe)
        ham_kal = veri.get("kalibrasyon")
        if isinstance(ham_kal, bool):
            kalibrasyon = ham_kal
    return mesafe, kalibrasyon


def _gorev_hata_yakala(gorev: asyncio.Task):
    """Arka planda çalışan fire-and-forget görevlerin yakalanmamış hatalarını loglar."""
    if gorev.cancelled():
        return
    hata = gorev.exception()
    if hata is not None:
        log.error("Arka plan :pm görevi hata verdi", exc_info=hata)


class Oturum:
    """Aktif bir ilk yardım müdahalesinin durum ve zamanlayıcı bilgilerini tutar."""

    def __init__(self, dc_id: int, yardim_eden_ad: str, yardim_eden_rid: int, hedef_ad: str, hedef_rid: str = ""):
        self.dc_id = dc_id
        self.yardim_eden_ad = yardim_eden_ad
        self.yardim_eden_rid = yardim_eden_rid
        self.hedef_ad = hedef_ad
        self.hedef_rid = hedef_rid
        self.tur: Optional[str] = None
        self.adim: int = 0
        self.bitti: bool = False
        self.mesaj: Optional[discord.Message] = None
        self.sayac: Optional[asyncio.Task] = None
        self.panel_sayac: Optional[asyncio.Task] = None
        self.baslangic: float = time.time()


class TurButonu(discord.ui.Button):
    """DM seçim panelindeki 3 müdahale türünden birini temsil eden buton."""

    def __init__(self, tur: str):
        bilgi = TUR_BILGI[tur]
        super().__init__(
            label=bilgi["ad"],
            emoji=bilgi["emoji"],
            style=bilgi["buton_stili"],
        )
        self.tur = tur

    async def callback(self, it: discord.Interaction):
        try:
            v = self.view
            s = v.oturum
            if it.user.id != s.dc_id:
                return await it.response.send_message(
                    "Bu panel sana ait değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if s.bitti or s.tur is not None:
                return await it.response.defer()
            await v.cog.tur_secildi(s, self.tur, it)
        except Exception:
            log.exception("İlk yardım tür seçimi butonunda beklenmeyen hata")
            if not it.response.is_done():
                await it.response.defer()


class PanelView(discord.ui.View):
    """3 tür butonunu barındıran ilk seçim paneli (timeout'u kendi zamanlayıcımız yönetir)."""

    def __init__(self, cog: "IlkYardim", oturum: Oturum):
        super().__init__(timeout=None)
        self.cog = cog
        self.oturum = oturum
        for tur in ("acik_yara", "kirik", "diger"):
            self.add_item(TurButonu(tur))


class AsamaButon(discord.ui.Button):
    """Karışık sırada gösterilen 3 müdahale aşamasından birini temsil eden buton."""

    def __init__(self, anahtar: str, etiket: str):
        super().__init__(label=etiket, style=discord.ButtonStyle.secondary)
        self.anahtar = anahtar

    async def callback(self, it: discord.Interaction):
        try:
            v = self.view
            s = v.oturum
            if it.user.id != s.dc_id:
                return await it.response.send_message(
                    "Bu panel sana ait değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if s.bitti:
                return await it.response.defer()
            beklenen = DOGRU[s.tur][s.adim][0]
            if self.anahtar != beklenen:
                await it.response.defer()
                return await v.cog.bitir(s, False, "Yanlış sıra")
            s.adim += 1
            self.disabled = True
            self.style = discord.ButtonStyle.success
            if s.adim == 3:
                # 3 sn içinde yanıt verip kuyruk beklenirken kullanıcıya bilgi göster
                for item in v.children:
                    item.disabled = True
                bekleme_embed = v.cog._iyilestiriliyor_embed(s)
                await it.response.edit_message(embed=bekleme_embed, view=v)
                await v.cog.bitir(s, True)
            else:
                await it.response.edit_message(view=v)
        except Exception:
            log.exception("İlk yardım aşama butonunda beklenmeyen hata")
            if not it.response.is_done():
                await it.response.defer()


class AsamaView(discord.ui.View):
    """20 saniyelik aşama paneli (discord.py'nin sıfırlanan timeout'u KULLANILMAZ)."""

    def __init__(self, cog: "IlkYardim", oturum: Oturum):
        super().__init__(timeout=None)
        self.cog = cog
        self.oturum = oturum
        for anahtar, etiket in karisik(oturum.tur):
            self.add_item(AsamaButon(anahtar, etiket))


@komut("ilkyardim", "iy", "yardim", "ilk-yardim", "ilk_yardim", bekleme=15)
async def ilkyardim_komutu(ctx: Ctx):
    """Router üzerinden gelen ;ilkyardım ve takma adlarını IlkYardim cog'una iletir."""
    cog = ctx.bot.get_cog("IlkYardim")
    if cog is None:
        return
    await cog.baslat(ctx)


class IlkYardim(commands.Cog):
    """ER:LC oyun içi ;ilkyardım müdahale akışı ve /erlc-ayar yönetimi."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.aktif_oturumlar: Dict[int, Oturum] = {}  # anahtar: yardim_eden roblox_id
        self.mesafe, self.kalibrasyon = _ayar_yukle()

    def cog_unload(self):
        # Cog kapanırken bekleyen zamanlayıcı görevlerini temizce iptal et
        for s in list(self.aktif_oturumlar.values()):
            s.bitti = True
            if s.sayac and not s.sayac.done():
                s.sayac.cancel()
            if s.panel_sayac and not s.panel_sayac.done():
                s.panel_sayac.cancel()
        self.aktif_oturumlar.clear()

    def _kuyruk_al(self):
        """Bot genelinde paylaşılan giden komut kuyruğunu döndürür."""
        return getattr(self.bot, "erlc_kuyruk", None) or varsayilan_kuyruk()

    def _pm_gonder(self, roblox_ad: str, mesaj: str, oncelik: int = 1):
        """Oyuncuya ASCII ve en fazla 100 karakterlik :pm komutunu kuyruğa bırakır."""
        if not roblox_ad:
            return
        temiz_komut = pm_metnini_kisalt(ascii_temizle(f":pm {roblox_ad} {mesaj}"), maks_uzunluk=100)
        kuyruk = self._kuyruk_al()
        gorev = asyncio.create_task(kuyruk.ekle(temiz_komut, oncelik=oncelik))
        gorev.add_done_callback(_gorev_hata_yakala)

    @staticmethod
    def _oyuncu_bul(konumlar: Dict[str, Dict[str, Any]], roblox_id: Any, roblox_ad: str = "") -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """taze_konumlar() sözlüğünde önce Roblox ID, yoksa kullanıcı adıyla oyuncuyu arar."""
        rid_str = str(roblox_id or "").strip()
        if rid_str:
            for ad, bilgi in konumlar.items():
                if isinstance(bilgi, dict) and str(bilgi.get("roblox_id") or "").strip() == rid_str:
                    return ad, bilgi
        if roblox_ad:
            ad_low = roblox_ad.strip().lower()
            for ad, bilgi in konumlar.items():
                if isinstance(bilgi, dict) and ad.strip().lower() == ad_low:
                    return ad, bilgi
        return None, None

    @staticmethod
    def _sinir_metni(deger: float) -> str:
        """Mesafe sınırını tam sayıysa '6', ondalıklıysa '6.5' biçiminde döndürür."""
        return str(int(deger)) if float(deger).is_integer() else f"{deger:.1f}"

    def _panel_embed(self, hedef_ad: str) -> discord.Embed:
        """DM'e gönderilen ilk tür seçim paneli embed'i (doğru sıralama YAZILMAZ)."""
        aciklama_satirlari = [
            f"🤕 **Müdahale Edilecek Oyuncu:** **{hedef_ad}**",
            "",
            "Aşağıdaki **3 müdahale türünden** yaralının durumuna uygun olanı seçin.",
            f"Tür seçildiğinde **{SURE_SN} saniye** süreniz başlar; karışık gelen **3 aşamayı doğru sırayla** uygulayın.",
            "",
        ]
        for anahtar in ("acik_yara", "kirik", "diger"):
            b = TUR_BILGI[anahtar]
            satir = f"{b['emoji']} **{b['ad']}:** {b['aciklama']}"
            if SIRAYI_GOSTER:
                sira_metni = " -> ".join(etk for _, etk in DOGRU[anahtar])
                satir += f"\n> Sıra: {sira_metni}"
            aciklama_satirlari.append(satir)

        embed = discord.Embed(
            title="🚑 İlk Yardım Müdahale Paneli",
            description="\n".join(aciklama_satirlari),
            color=discord.Color.red(),
            timestamp=datetime.now(TZ_TR),
        )
        embed.set_footer(text=f"Seçim için {PANEL_SURE_SN} saniyeniz var • Piyade RP")
        return embed

    def _asama_embed(self, s: Oturum) -> discord.Embed:
        """Tür seçildikten sonra gösterilen 20 saniyelik aşama paneli embed'i."""
        bilgi = TUR_BILGI[s.tur]
        bitis_ts = int(time.time() + SURE_SN)
        embed = discord.Embed(
            title=f"{bilgi['emoji']} {bilgi['ad']} ({SURE_SN} Saniye)",
            description=(
                f"🤕 **Müdahale Edilen Oyuncu:** **{s.hedef_ad}**\n"
                f"⏱️ **Süre Sonu:** <t:{bitis_ts}:R>\n\n"
                f"Aşağıdaki karışık dizilmiş **3 aşamayı doğru sırayla**, **{SURE_SN} saniye** içinde uygulayın.\n"
                "⚠️ Yanlış sıra veya süre aşımında panel silinir ve işlem başarısız olur."
            ),
            color=bilgi["renk"],
            timestamp=datetime.now(TZ_TR),
        )
        embed.set_footer(text="Piyade RP • İlk Yardım Sistemi")
        return embed

    def _iyilestiriliyor_embed(self, s: Oturum) -> discord.Embed:
        """3 aşama tamamlandığında :heal kuyruğu beklenirken gösterilen ara embed."""
        bilgi = TUR_BILGI[s.tur]
        embed = discord.Embed(
            title="⏳ İyileştiriliyor...",
            description=(
                f"**{bilgi['ad']}** aşamaları doğru sırayla tamamlandı.\n"
                f"🤕 **{s.hedef_ad}** için oyun içi iyileştirme uygulanıyor, lütfen bekleyin..."
            ),
            color=discord.Color.gold(),
            timestamp=datetime.now(TZ_TR),
        )
        embed.set_footer(text="Piyade RP • İlk Yardım Sistemi")
        return embed

    async def baslat(self, ctx: Ctx):
        """Router'dan gelen ;ilkyardım isteğini zorunlu kontrol sırasıyla başlatır."""
        try:
            rid = int(ctx.roblox_id)

            # a) Discord kayıt kontrolü
            discord_id = roblox_to_discord(ctx.roblox_id)
            if not discord_id:
                self._pm_gonder(ctx.roblox_ad, "Kayitli degilsin.")
                return

            # b) Taze konum verisi ve sunucu varlığı kontrolü
            konumlar = await taze_konumlar(self.bot)
            if konumlar is None:
                self._pm_gonder(ctx.roblox_ad, "Konum alinamadi, tekrar dene.")
                return

            yazan_ad, yazan_bilgi = self._oyuncu_bul(konumlar, rid, ctx.roblox_ad)
            if not yazan_ad or not isinstance(yazan_bilgi, dict):
                self._pm_gonder(ctx.roblox_ad, "Sunucuda gorunmuyorsun.")
                return

            hx = yazan_bilgi.get("x")
            hz = yazan_bilgi.get("z")
            if not isinstance(hx, (int, float)) or not isinstance(hz, (int, float)):
                self._pm_gonder(ctx.roblox_ad, "Konum alinamadi, tekrar dene.")
                return

            # c) Envanterde İlk Yardım Kiti kontrolü (sadece OKU, çanta TÜKETİLMEZ)
            async with _ENV_LOCK:
                veri = _get_raw_data()
            envanter = veri.get("users", {}).get(str(discord_id), {}).get("inventory", {}) or {}
            canta_adedi = envanter.get(CANTA, 0)
            if not (isinstance(canta_adedi, int) and not isinstance(canta_adedi, bool) and canta_adedi > 0):
                self._pm_gonder(ctx.roblox_ad, "Ilk yardim kitin yok.")
                return

            # d & e) Kendisi hariç (roblox_id ve ad karşılaştırması) en yakın oyuncuyu bul
            en_yakin_ad: Optional[str] = None
            en_yakin_rid: str = ""
            min_dist = float("inf")
            rid_str = str(rid)

            for p_ad, p_bilgi in konumlar.items():
                if not isinstance(p_bilgi, dict):
                    continue
                p_rid = str(p_bilgi.get("roblox_id") or "").strip()
                # e) Hedef kendisi olamaz
                if p_rid and p_rid == rid_str:
                    continue
                if p_ad.strip().lower() == yazan_ad.strip().lower():
                    continue

                ox = p_bilgi.get("x")
                oz = p_bilgi.get("z")
                if not isinstance(ox, (int, float)) or not isinstance(oz, (int, float)):
                    continue

                d = math.hypot(float(hx) - float(ox), float(hz) - float(oz))
                if d < min_dist:
                    min_dist = d
                    en_yakin_ad = p_ad
                    en_yakin_rid = p_rid

            if en_yakin_ad is None or en_yakin_rid == rid_str:
                self._pm_gonder(ctx.roblox_ad, "Yakinda kimse yok.")
                return

            if min_dist > self.mesafe:
                if self.kalibrasyon:
                    sinir_str = self._sinir_metni(self.mesafe)
                    self._pm_gonder(
                        ctx.roblox_ad,
                        f"En yakin oyuncu {min_dist:.1f} birim uzakta (sinir {sinir_str}).",
                    )
                else:
                    self._pm_gonder(ctx.roblox_ad, "Yakinda kimse yok.")
                return

            # f) Zaten aktif bir ilk yardım oturumu var mı kontrol et ve hemen kilitle
            if rid in self.aktif_oturumlar:
                self._pm_gonder(ctx.roblox_ad, "Zaten bir ilk yardim islemin var.")
                return

            oturum = Oturum(
                dc_id=int(discord_id),
                yardim_eden_ad=yazan_ad,
                yardim_eden_rid=rid,
                hedef_ad=en_yakin_ad,
                hedef_rid=en_yakin_rid,
            )
            self.aktif_oturumlar[rid] = oturum

            # g) DM gönder (discord.Forbidden veya kullanıcı erişilemezse oturumu temizle ve :pm at)
            gonderildi = False
            try:
                kullanici = self.bot.get_user(int(discord_id))
                if kullanici is None:
                    try:
                        kullanici = await self.bot.fetch_user(int(discord_id))
                    except Exception:
                        kullanici = None

                if kullanici is None:
                    self._pm_gonder(ctx.roblox_ad, "DM'lerin kapali, ac ve tekrar dene.")
                    return

                panel_view = PanelView(self, oturum)
                oturum.mesaj = await kullanici.send(
                    embed=self._panel_embed(en_yakin_ad),
                    view=panel_view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                gonderildi = True
                oturum.panel_sayac = asyncio.create_task(self.panel_sure_say(oturum))
            except discord.Forbidden:
                self._pm_gonder(ctx.roblox_ad, "DM'lerin kapali, ac ve tekrar dene.")
            finally:
                if not gonderildi and self.aktif_oturumlar.get(rid) is oturum:
                    self.aktif_oturumlar.pop(rid, None)
        except Exception:
            log.exception("İlk yardım başlatılırken beklenmeyen hata (rid=%s)", ctx.roblox_id)
            self._pm_gonder(ctx.roblox_ad, "Komut sirasinda hata olustu.")

    async def panel_sure_say(self, s: Oturum):
        """120 sn içinde müdahale türü seçilmezse panel mesajını siler ve oturumu sonlandırır."""
        try:
            await asyncio.sleep(PANEL_SURE_SN)
            if not s.bitti and s.tur is None:
                await self.bitir(s, False, "Seçim süresi doldu")
        except asyncio.CancelledError:
            return
        except Exception:
            log.exception("İlk yardım panel zamanlayıcısında beklenmeyen hata")

    async def sure_say(self, s: Oturum):
        """Tür seçildikten sonra kesin 20 sn zamanlayıcısını yönetir."""
        try:
            await asyncio.sleep(SURE_SN)
            if not s.bitti:
                await self.bitir(s, False, "Süre doldu")
        except asyncio.CancelledError:
            return
        except Exception:
            log.exception("İlk yardım aşama zamanlayıcısında beklenmeyen hata")

    async def tur_secildi(self, s: Oturum, tur: str, it: discord.Interaction):
        """Seçilen türe göre aynı DM mesajını karışık 3 aşamalı panele çevirir ve 20 sn başlatır."""
        if s.bitti or s.tur is not None:
            if not it.response.is_done():
                await it.response.defer()
            return

        # 120 sn panel zamanlayıcısını iptal et
        mevcut_gorev = asyncio.current_task()
        if s.panel_sayac and s.panel_sayac is not mevcut_gorev:
            s.panel_sayac.cancel()

        s.tur = tur
        s.baslangic = time.time()
        asama_view = AsamaView(self, s)
        await it.response.edit_message(embed=self._asama_embed(s), view=asama_view)
        s.sayac = asyncio.create_task(self.sure_say(s))

    async def _dm_bildir(self, s: Oturum, metin: str):
        """Oturum sahibinin DM kanalına güvenli şekilde düz mesaj gönderir."""
        try:
            if s.mesaj is not None and getattr(s.mesaj, "channel", None) is not None:
                await s.mesaj.channel.send(metin, allowed_mentions=discord.AllowedMentions.none())
                return
            kullanici = self.bot.get_user(s.dc_id)
            if kullanici is None:
                kullanici = await self.bot.fetch_user(s.dc_id)
            if kullanici is not None:
                await kullanici.send(metin, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("İlk yardım DM bildirimi gönderilemedi (dc_id=%s)", s.dc_id)

    async def _log_gonder(self, s: Oturum, sonuc_metni: str, gecen_sn: float, basarili: bool):
        """Her ilk yardım bitişinde KANAL_ID kanalına etiketsiz embed log gönderir."""
        try:
            kanal = self.bot.get_channel(KANAL_ID)
            if kanal is None:
                try:
                    kanal = await self.bot.fetch_channel(KANAL_ID)
                except Exception:
                    kanal = None
            if kanal is None:
                log.error("İlk yardım log kanalı bulunamadı (ID: %s)", KANAL_ID)
                return

            tur_adi = TUR_BILGI[s.tur]["ad"] if s.tur in TUR_BILGI else "Seçilmedi"
            simdi_ts = int(time.time())
            embed = discord.Embed(
                title="🚑 İlk Yardım Kaydı",
                color=discord.Color.green() if basarili else discord.Color.red(),
                timestamp=datetime.now(TZ_TR),
            )
            embed.add_field(name="Yardım Eden", value=f"**{s.yardim_eden_ad}** (`{s.yardim_eden_rid}`)", inline=True)
            embed.add_field(name="Yardım Edilen", value=f"**{s.hedef_ad}**", inline=True)
            embed.add_field(name="Tür", value=tur_adi, inline=True)
            embed.add_field(name="Sonuç", value=sonuc_metni, inline=True)
            embed.add_field(name="Süre", value=f"{gecen_sn:.1f} sn", inline=True)
            embed.add_field(name="Zaman", value=f"<t:{simdi_ts}:f>", inline=True)
            embed.set_footer(text="Piyade RP • İlk Yardım Logu")

            await kanal.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("İlk yardım log embed'i gönderilemedi")

    async def bitir(self, s: Oturum, basarili: bool, sebep: str = ""):
        """
        İlk yardım oturumunu çift çağrıya karşı korumalı biçimde sonlandırır.
        Sayaç görevi kendi kendini asla iptal etmez.
        """
        if s.bitti:
            return
        s.bitti = True

        mevcut_gorev = asyncio.current_task()
        if s.sayac and s.sayac is not mevcut_gorev:
            s.sayac.cancel()
        if s.panel_sayac and s.panel_sayac is not mevcut_gorev:
            s.panel_sayac.cancel()

        if self.aktif_oturumlar.get(s.yardim_eden_rid) is s:
            self.aktif_oturumlar.pop(s.yardim_eden_rid, None)

        gecen_sn = round(max(0.0, time.time() - s.baslangic), 1)
        log_basarili = False
        sonuc_metni = ""

        try:
            if basarili:
                # Hedef hâlâ oyuncu listesinde mi tekrar doğrula
                konumlar = await taze_konumlar(self.bot)
                hedef_ad_guncel, _ = (
                    self._oyuncu_bul(konumlar, s.hedef_rid, s.hedef_ad)
                    if isinstance(konumlar, dict)
                    else (None, None)
                )
                if not hedef_ad_guncel:
                    # Hedef sunucudan ayrıldıysa :heal gönderme
                    if s.mesaj is not None:
                        try:
                            await s.mesaj.delete()
                        except Exception:
                            log.exception("Hedef ayrıldıktan sonra panel mesajı silinemedi")
                    ayrilma_sebebi = "Hedef oyuncu sunucudan ayrıldı"
                    await self._dm_bildir(s, f"❌ İlk yardım başarısız: {ayrilma_sebebi}")
                    sonuc_metni = f"Başarısız ({ayrilma_sebebi})"
                else:
                    kuyruk = self._kuyruk_al()
                    ok, hata = await kuyruk.ekle(f":heal {hedef_ad_guncel}", oncelik=0)
                    if ok:
                        log_basarili = True
                        sonuc_metni = "Başarılı"
                        basari_embed = discord.Embed(
                            title="✅ İlk Yardım Başarılı",
                            description=(
                                f"🤕 **{hedef_ad_guncel}** başarıyla iyileştirildi!\n"
                                f"⏱️ **Süre:** `{gecen_sn:.1f} sn`"
                            ),
                            color=discord.Color.green(),
                            timestamp=datetime.now(TZ_TR),
                        )
                        basari_embed.set_footer(text="Piyade RP • İlk Yardım Sistemi")
                        if s.mesaj is not None:
                            try:
                                await s.mesaj.edit(embed=basari_embed, view=None)
                            except Exception:
                                log.exception("Başarı panel mesajı güncellenemedi")
                    else:
                        hata_metni = hata or "Bilinmeyen hata"
                        log.error("İlk yardım :heal başarısız (hedef=%s): %s", hedef_ad_guncel, hata_metni)
                        sonuc_metni = f"Başarısız (:heal hatası: {hata_metni})"
                        hata_embed = discord.Embed(
                            title="❌ İyileştirme Gönderilemedi",
                            description=(
                                f"Aşamalar tamamlandı ancak oyun içi iyileştirme uygulanamadı.\n"
                                f"⚠️ **Hata:** `{hata_metni}`"
                            ),
                            color=discord.Color.red(),
                            timestamp=datetime.now(TZ_TR),
                        )
                        if s.mesaj is not None:
                            try:
                                await s.mesaj.edit(embed=hata_embed, view=None)
                            except Exception:
                                log.exception("Hata panel mesajı güncellenemedi")
                        await self._dm_bildir(s, f"❌ İlk yardım iyileştirmesi gönderilemedi: {hata_metni}")
            else:
                if s.mesaj is not None:
                    try:
                        await s.mesaj.delete()
                    except Exception:
                        log.exception("Başarısız ilk yardım panel mesajı silinemedi")
                neden = sebep or "İşlem iptal edildi"
                await self._dm_bildir(s, f"❌ İlk yardım başarısız: {neden}")
                sonuc_metni = f"Başarısız ({neden})"
        except Exception:
            log.exception("İlk yardım bitir() içinde beklenmeyen hata")
            sonuc_metni = sonuc_metni or "Başarısız (Sistem hatası)"

        await self._log_gonder(s, sonuc_metni, gecen_sn, log_basarili)

    @app_commands.command(
        name="erlc-ayar",
        description="ER:LC ilk yardım mesafe (1-100) ve kalibrasyon ayarlarını günceller.",
    )
    @app_commands.describe(
        ilkyardim_mesafe="İlk yardım azami mesafe sınırı (1 ile 100 arası)",
        kalibrasyon="Yakında kimse yokken en yakın mesafeyi :pm ile göster (isteğe bağlı)",
    )
    async def erlc_ayar(
        self,
        interaction: discord.Interaction,
        ilkyardim_mesafe: float,
        kalibrasyon: Optional[bool] = None,
    ):
        """Yalnızca yetkili rolün ilk yardım mesafe/kalibrasyon ayarını güncellemesini sağlar."""
        try:
            if not _yetkili_mi(interaction.user):
                return await interaction.response.send_message(
                    "❌ Bu komutu kullanmak için yetkiniz bulunmuyor.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            if (
                isinstance(ilkyardim_mesafe, bool)
                or not isinstance(ilkyardim_mesafe, (int, float))
                or not math.isfinite(ilkyardim_mesafe)
                or ilkyardim_mesafe < 1
                or ilkyardim_mesafe > 100
            ):
                return await interaction.response.send_message(
                    "❌ `ilkyardim_mesafe` değeri **1 ile 100** arasında bir sayı olmalıdır.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            self.mesafe = float(ilkyardim_mesafe)
            if kalibrasyon is not None:
                self.kalibrasyon = bool(kalibrasyon)

            mevcut_ayar = load_json(ERLC_AYAR_FILE, {})
            if not isinstance(mevcut_ayar, dict):
                mevcut_ayar = {}
            mevcut_ayar["ilkyardim_mesafe"] = self.mesafe
            mevcut_ayar["kalibrasyon"] = self.kalibrasyon
            kayit_ok = save_json_atomic(ERLC_AYAR_FILE, mevcut_ayar)

            ek = "" if kayit_ok else " ⚠️ (Diske yazılamadı, yalnızca bellekte güncellendi.)"
            kal_str = "Açık" if self.kalibrasyon else "Kapalı"
            await interaction.response.send_message(
                f"✅ ER:LC ayarları güncellendi: `ilkyardim_mesafe` = **{self._sinir_metni(self.mesafe)} birim**, "
                f"`kalibrasyon` = **{kal_str}**.{ek}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            log.exception("/erlc-ayar komutu işlenirken beklenmeyen hata")
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ Ayar güncellenirken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


async def setup(bot: commands.Bot):
    await bot.add_cog(IlkYardim(bot))
