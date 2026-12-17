# -*- coding: utf-8 -*-
"""
ER:LC gasp sistemi (;gasp oyun içi ve /gasp kanıtlı Discord girişi).
LiveRadar'ın yayınladığı 'on_erlc_kill_log' olayını bellekteki KillDeposu'nda (son 300)
tutar; onay/red işlemlerini kalıcı DynamicItem butonlarıyla ve data/gasp_kayitlari.json
dosyasıyla yönetir; envanter/nakit devrini tek _ENV_LOCK altında atomik gerçekleştirir.
"""

import asyncio
import logging
import math
import os
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.envanter_sistemi import (
    _ENV_LOCK,
    _get_raw_data,
    _save_raw_data,
    discord_to_roblox,
    format_usd,
)
from cogs.live_radar import roblox_to_discord
from utils.erlc_komut import ascii_temizle, pm_metnini_kisalt, varsayilan_kuyruk
from utils.erlc_konum import taze_konumlar
from utils.erlc_router import Ctx, komut, mesafe
from utils.storage import load_json, save_json_atomic

log = logging.getLogger("gasp")

# ── SABİTLER VE AYARLAR ──
GASP_MESAFE = 6          # öldürme noktasına yakınlık, birim
OLU_PENCERE_SN = 300     # ;gasp için öldürme kaydının yaşı üst sınırı (5 dk)
SLASH_PENCERE_SN = 1800  # /gasp için öldürme kaydının yaşı üst sınırı (30 dk)
ONAY_SURESI_SN = 600     # mağdurun cevap süresi (10 dk)
SECIM_SURESI_SN = 600    # öldürenin eşya seçme süresi (10 dk)
GASP_ADET_MODU = "bir"   # seçilen eşyadan 1 adet alınır
LOG_KANAL_ID = 1557080420258939012
AYAR_YETKILI_ROL_ID = 1534712195709927605
MAKS_KANIT_BOYUT = 25 * 1024 * 1024  # 25 MB
SAYFA_BASINA_ESYA = 24   # Discord Select en fazla 25 seçenek (24 eşya + 1 nakit)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
GASP_KAYIT_FILE = os.path.join(DATA_DIR, "gasp_kayitlari.json")
ERLC_AYAR_FILE = os.path.join(DATA_DIR, "erlc_ayar.json")
TZ_TR = timezone(timedelta(hours=3))


def _yetkili_mi(member: Any) -> bool:
    """Kullanıcının yalnızca izin verilen ayar rolüne sahip olup olmadığını kontrol eder."""
    return any(r.id == AYAR_YETKILI_ROL_ID for r in getattr(member, "roles", []))


def _gasp_mesafe_yukle() -> float:
    """data/erlc_ayar.json içinden gasp_mesafe değerini okur (yoksa GASP_MESAFE)."""
    veri = load_json(ERLC_AYAR_FILE, {})
    if isinstance(veri, dict):
        ham = veri.get("gasp_mesafe")
        if (
            isinstance(ham, (int, float))
            and not isinstance(ham, bool)
            and math.isfinite(ham)
            and 1 <= float(ham) <= 100
        ):
            return float(ham)
    return float(GASP_MESAFE)


def _sinir_metni(deger: float) -> str:
    """Mesafe sınırını tam sayıysa '6', ondalıklıysa '6.5' biçiminde döndürür."""
    return str(int(deger)) if float(deger).is_integer() else f"{deger:.1f}"


def _gorev_hata_yakala(gorev: asyncio.Task):
    """Arka plan görevlerinin yakalanmamış hatalarını loglar."""
    if gorev.cancelled():
        return
    hata = gorev.exception()
    if hata is not None:
        log.error("Gasp arka plan görevi hata verdi", exc_info=hata)


def _sayisal_mi(val: Any) -> bool:
    """Değerin bool olmayan int/float olup olmadığını kontrol eder."""
    return isinstance(val, (int, float)) and not isinstance(val, bool)


class KillDeposu:
    """Son 300 öldürme kaydını bellekte tutan halka tampon deposu."""

    def __init__(self):
        self.kayitlar = deque(maxlen=300)

    def ekle(self, kayit: dict):
        # kayit: id, killer_rid, killer_ad, victim_rid, victim_ad, silah, zaman(unix),
        #        konum {"x","z","postal","street"} | None, gasplandi(False)
        if any(r["id"] == kayit["id"] for r in self.kayitlar):
            return
        self.kayitlar.append(kayit)

    def bul(self, killer_rid: int, pencere_sn: float, victim_rid: Optional[int] = None):
        simdi = time.time()
        for r in reversed(self.kayitlar):
            if r["gasplandi"] or r["killer_rid"] != killer_rid:
                continue
            if victim_rid is not None and r["victim_rid"] != victim_rid:
                continue
            if simdi - r["zaman"] <= pencere_sn:
                yield r


class GaspButon(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"gasp:(?P<eylem>onay|red):(?P<id>[0-9a-f]+)",
):
    """Bot yeniden başlasa bile çalışan kalıcı Gasp Onay/Red butonu."""

    def __init__(self, eylem: str, gid: str):
        etiket = "Gaspı onaylıyorum" if eylem == "onay" else "Gaspı reddediyorum"
        stil = discord.ButtonStyle.success if eylem == "onay" else discord.ButtonStyle.danger
        super().__init__(
            discord.ui.Button(
                label=etiket,
                style=stil,
                custom_id=f"gasp:{eylem}:{gid}",
            )
        )
        self.eylem = eylem
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["eylem"], match["id"])

    async def callback(self, it: discord.Interaction):
        try:
            cog = it.client.get_cog("Gasp")
            if cog is None:
                return await it.response.send_message(
                    "Gasp sistemi şu anda aktif değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            await cog.buton(it, self.eylem, self.gid)
        except Exception:
            log.exception("GaspButon callback hatası (gid=%s)", self.gid)
            if not it.response.is_done():
                await it.response.send_message(
                    "❌ İşlem sırasında bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


class SecimSelect(discord.ui.Select):
    """Öldürene DM'de gösterilen sayfalı eşya/nakit seçim menüsü (en fazla 25 seçenek)."""

    def __init__(self, secenekler: List[discord.SelectOption], sayfa: int, toplam_sayfa: int):
        yer_tutucu = (
            f"Almak istediğin eşyayı veya nakdi seç (Sayfa {sayfa + 1}/{toplam_sayfa})"
            if toplam_sayfa > 1
            else "Almak istediğin eşyayı veya nakdi seç"
        )
        super().__init__(placeholder=yer_tutucu, min_values=1, max_values=1, options=secenekler)

    async def callback(self, it: discord.Interaction):
        try:
            v: SecimView = self.view
            if it.user.id != v.oldur_dc:
                return await it.response.send_message(
                    "Bu seçim menüsü sana ait değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            await it.response.defer()
            await v.cog.secim_yapildi(v.gid, self.values[0], it, v.deger_haritasi)
        except Exception:
            log.exception("SecimSelect callback hatası")
            if not it.response.is_done():
                await it.response.defer()


class SayfaButonu(discord.ui.Button):
    """Seçim menüsünde Önceki / Sonraki sayfa geçiş butonu."""

    def __init__(self, yon: int, devre_disi: bool):
        etiket = "◀️ Önceki" if yon < 0 else "Sonraki ▶️"
        super().__init__(label=etiket, style=discord.ButtonStyle.secondary, disabled=devre_disi)
        self.yon = yon

    async def callback(self, it: discord.Interaction):
        try:
            v: SecimView = self.view
            if it.user.id != v.oldur_dc:
                return await it.response.send_message(
                    "Bu seçim menüsü sana ait değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            yeni_sayfa = max(0, min(v.toplam_sayfa - 1, v.sayfa + self.yon))
            yeni_view = SecimView(
                cog=v.cog,
                gid=v.gid,
                oldur_dc=v.oldur_dc,
                magdur_ad=v.magdur_ad,
                esya_listesi=v.esya_listesi,
                nakit_payi=v.nakit_payi,
                sayfa=yeni_sayfa,
            )
            await it.response.edit_message(view=yeni_view)
        except Exception:
            log.exception("SayfaButonu callback hatası")
            if not it.response.is_done():
                await it.response.defer()


class SecimView(discord.ui.View):
    """
    Sayfalı gasp seçim görünümü (sayfa başına en fazla 24 eşya + 1 nakit = 25 seçenek).
    timeout=None kullanılır; süre SECIM_SURESI_SN boyunca cog tarafından yönetilir.
    """

    def __init__(
        self,
        cog: "Gasp",
        gid: str,
        oldur_dc: int,
        magdur_ad: str,
        esya_listesi: List[Tuple[str, int]],
        nakit_payi: int,
        sayfa: int = 0,
    ):
        super().__init__(timeout=None)
        self.cog = cog
        self.gid = gid
        self.oldur_dc = oldur_dc
        self.magdur_ad = magdur_ad
        self.esya_listesi = esya_listesi
        self.nakit_payi = nakit_payi
        self.toplam_sayfa = max(1, math.ceil(len(esya_listesi) / SAYFA_BASINA_ESYA)) if esya_listesi else 1
        self.sayfa = max(0, min(self.toplam_sayfa - 1, sayfa))
        self.deger_haritasi: Dict[str, str] = {}

        bas = self.sayfa * SAYFA_BASINA_ESYA
        dilim = esya_listesi[bas : bas + SAYFA_BASINA_ESYA]
        secenekler: List[discord.SelectOption] = []

        if nakit_payi > 0:
            secenekler.append(
                discord.SelectOption(
                    label=f"Nakit: {format_usd(nakit_payi)}"[:100],
                    value="__nakit__",
                    description="Mağdurun nakdinin üçte biri (banka hariç)",
                )
            )

        for idx, (ad, adet) in enumerate(dilim, start=bas):
            if ad != "__nakit__" and len(ad) <= 100 and ad not in self.deger_haritasi:
                deger = ad
            else:
                deger = f"item:{idx}"
            self.deger_haritasi[deger] = ad
            secenekler.append(
                discord.SelectOption(
                    label=f"{ad} (x{adet})"[:100],
                    value=deger,
                    description="Bu eşyadan 1 adet al",
                )
            )

        self.select_menu = SecimSelect(secenekler, self.sayfa, self.toplam_sayfa)
        self.add_item(self.select_menu)

        if self.toplam_sayfa > 1:
            self.add_item(SayfaButonu(-1, devre_disi=(self.sayfa == 0)))
            self.add_item(SayfaButonu(1, devre_disi=(self.sayfa >= self.toplam_sayfa - 1)))


@komut("gasp", bekleme=15)
async def gasp_komutu(ctx: Ctx):
    """Router üzerinden gelen oyun içi ;gasp komutunu Gasp cog'una iletir."""
    cog = ctx.bot.get_cog("Gasp")
    if cog is None:
        return
    await cog.oyun_gasp(ctx)


class Gasp(commands.Cog):
    """ER:LC oyun içi ;gasp ve Discord /gasp sistemi."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.depo = KillDeposu()
        self.kilit = asyncio.Lock()
        self.gasp_mesafe = _gasp_mesafe_yukle()
        self._islenen_kill_idler: set = set()
        self._secim_sayaclari: Dict[str, asyncio.Task] = {}
        self._yeniden_baslatma_gorevi: Optional[asyncio.Task] = None

    async def cog_load(self):
        # Kalıcı onay/red butonlarını kaydet
        self.bot.add_dynamic_items(GaspButon)
        if not self.sure_kontrol_loop.is_running():
            self.sure_kontrol_loop.start()
        self._yeniden_baslatma_gorevi = asyncio.create_task(self._yarim_kalanlari_gonder())
        self._yeniden_baslatma_gorevi.add_done_callback(_gorev_hata_yakala)

    def cog_unload(self):
        if self.sure_kontrol_loop.is_running():
            self.sure_kontrol_loop.cancel()
        if self._yeniden_baslatma_gorevi and not self._yeniden_baslatma_gorevi.done():
            self._yeniden_baslatma_gorevi.cancel()
        for gorev in list(self._secim_sayaclari.values()):
            if gorev and not gorev.done():
                gorev.cancel()
        self._secim_sayaclari.clear()

    # ── KALICI KAYIT YARDIMCILARI (yalnızca self.kilit altından çağrılır) ──

    @staticmethod
    def _kayitlari_oku() -> Dict[str, Dict[str, Any]]:
        veri = load_json(GASP_KAYIT_FILE, {"kayitlar": {}})
        if not isinstance(veri, dict):
            return {}
        kayitlar = veri.get("kayitlar")
        return kayitlar if isinstance(kayitlar, dict) else {}

    @staticmethod
    def _kayitlari_yaz(kayitlar: Dict[str, Dict[str, Any]]):
        save_json_atomic(GASP_KAYIT_FILE, {"kayitlar": kayitlar})

    def _kuyruk_al(self):
        return getattr(self.bot, "erlc_kuyruk", None) or varsayilan_kuyruk()

    def _pm_gonder(self, roblox_ad: str, mesaj: str, oncelik: int = 1):
        """Oyuncuya ASCII ve en fazla 100 karakterlik :pm komutunu kuyruğa ekler."""
        if not roblox_ad:
            return
        temiz = pm_metnini_kisalt(ascii_temizle(f":pm {roblox_ad} {mesaj}"), maks_uzunluk=100)
        gorev = asyncio.create_task(self._kuyruk_al().ekle(temiz, oncelik=oncelik))
        gorev.add_done_callback(_gorev_hata_yakala)

    @staticmethod
    def _konum_ayristir(kaynak: Any) -> Optional[Dict[str, Any]]:
        """Verilen sözlükten geçerli {x, z, postal, street} konum bilgisini çıkarır."""
        if not isinstance(kaynak, dict):
            return None
        x = kaynak.get("x")
        z = kaynak.get("z")
        if not (_sayisal_mi(x) and _sayisal_mi(z)):
            return None
        return {
            "x": float(x),
            "z": float(z),
            "postal": str(kaynak.get("postal", "-")),
            "street": str(kaynak.get("street", "-")),
        }

    @staticmethod
    def _oyuncu_konumu_bul(konumlar: Dict[str, Any], roblox_id: Any, roblox_ad: str = "") -> Optional[Dict[str, Any]]:
        rid_str = str(roblox_id or "").strip()
        if rid_str:
            for bilgi in konumlar.values():
                if isinstance(bilgi, dict) and str(bilgi.get("roblox_id") or "").strip() == rid_str:
                    return bilgi
        if roblox_ad:
            hedef = roblox_ad.strip().lower()
            for ad, bilgi in konumlar.items():
                if isinstance(bilgi, dict) and ad.strip().lower() == hedef:
                    return bilgi
        return None

    @staticmethod
    def _konum_metni(konum: Optional[Dict[str, Any]]) -> str:
        if not konum:
            return "Bilinmiyor"
        postal = konum.get("postal", "-")
        street = konum.get("street", "-")
        return f"Posta: `{postal}` • {street}"

    # ── 1) ÖLDÜRME DİNLEYİCİSİ ──

    @commands.Cog.listener("on_erlc_kill_log")
    async def kill(self, k: dict, pos_info: dict):
        """LiveRadar'dan gelen öldürme kaydını (kendi kendini öldürme hariç) KillDeposu'na ekler."""
        try:
            if not isinstance(k, dict):
                return

            ts_ham = k.get("Timestamp", 0)
            try:
                zaman = int(float(ts_ham)) if ts_ham else int(time.time())
            except (TypeError, ValueError):
                zaman = int(time.time())

            killer_raw = str(k.get("Killer", "Bilinmiyor:0"))
            victim_raw = str(k.get("Killed", "Bilinmiyor:0"))
            killer_ad = killer_raw.split(":", 1)[0].strip()
            killer_id_str = killer_raw.split(":", 1)[1].strip() if ":" in killer_raw else ""
            victim_ad = victim_raw.split(":", 1)[0].strip()
            victim_id_str = victim_raw.split(":", 1)[1].strip() if ":" in victim_raw else ""

            if not (killer_id_str.isdigit() and victim_id_str.isdigit()):
                return
            killer_rid = int(killer_id_str)
            victim_rid = int(victim_id_str)
            if killer_rid <= 0 or victim_rid <= 0:
                return

            # Kendi kendini öldürme kaydı depoya girmez
            if killer_rid == victim_rid:
                return

            raw_silah = k.get("Weapon")
            if raw_silah and str(raw_silah).strip().lower() not in ("none", "null", ""):
                silah = str(raw_silah).strip()
            else:
                silah = "Bilinmiyor"

            # Konum: önce pos_info, yoksa LiveRadar.aktif_oyuncular içindeki kurbanın son konumu
            konum = self._konum_ayristir(pos_info)
            if konum is None:
                radar = self.bot.get_cog("LiveRadar")
                aktif = getattr(radar, "aktif_oyuncular", None) if radar else None
                if isinstance(aktif, dict):
                    kurban_bilgi = self._oyuncu_konumu_bul(aktif, victim_rid, victim_ad)
                    konum = self._konum_ayristir(kurban_bilgi)

            kayit = {
                "id": f"{zaman}:{killer_rid}:{victim_rid}",
                "killer_rid": killer_rid,
                "killer_ad": killer_ad,
                "victim_rid": victim_rid,
                "victim_ad": victim_ad,
                "silah": silah,
                "zaman": zaman,
                "konum": konum,
                "gasplandi": False,
            }
            self.depo.ekle(kayit)
        except Exception:
            log.exception("on_erlc_kill_log gasp deposu dinleyicisinde hata")

    # ── 2) LOG EMBED & MESAJ YARDIMCILARI ──

    @staticmethod
    def _log_embed_olustur(
        *,
        oldur_dc: int,
        oldur_ad: str,
        magdur_dc: int,
        magdur_ad: str,
        silah: str,
        konum_metni: str,
        zaman: int,
        durum_metni: str,
        renk: discord.Color,
        kanit_var: bool = False,
        alinan: Optional[str] = None,
    ) -> discord.Embed:
        embed = discord.Embed(
            title="💰 Gasp Talebi",
            color=renk,
            timestamp=datetime.now(TZ_TR),
        )
        embed.add_field(name="Öldüren", value=f"<@{oldur_dc}>\n`{oldur_ad}`", inline=True)
        embed.add_field(name="Silah", value=f"`{silah}`", inline=True)
        embed.add_field(name="Mağdur", value=f"<@{magdur_dc}>\n`{magdur_ad}`", inline=True)
        embed.add_field(name="Konum", value=konum_metni, inline=False)
        embed.add_field(name="Zaman", value=f"<t:{int(zaman)}:f>", inline=True)
        embed.add_field(name="Durum", value=durum_metni, inline=True)
        if kanit_var:
            embed.add_field(name="Kanıt", value="Ekli dosya", inline=True)
        if alinan:
            embed.add_field(name="Alınan", value=alinan, inline=False)
        embed.set_footer(text="Piyade RP • Gasp Sistemi")
        return embed

    async def _log_kanali_bul(self):
        kanal = self.bot.get_channel(LOG_KANAL_ID)
        if kanal is None:
            try:
                kanal = await self.bot.fetch_channel(LOG_KANAL_ID)
            except Exception:
                kanal = None
        return kanal

    async def _log_mesajini_duzenle(
        self,
        kayit: Dict[str, Any],
        durum_metni: str,
        renk: discord.Color,
        *,
        butonlari_kaldir: bool = True,
        alinan: Optional[str] = None,
    ):
        mesaj_id = kayit.get("log_mesaj_id")
        if not mesaj_id:
            return
        try:
            kanal = await self._log_kanali_bul()
            if kanal is None:
                log.error("Gasp log kanalı bulunamadı (ID: %s)", LOG_KANAL_ID)
                return
            mesaj = await kanal.fetch_message(int(mesaj_id))
            embed = self._log_embed_olustur(
                oldur_dc=int(kayit["oldur_dc"]),
                oldur_ad=str(kayit.get("oldur_ad") or kayit["oldur_dc"]),
                magdur_dc=int(kayit["magdur_dc"]),
                magdur_ad=str(kayit.get("magdur_ad") or kayit["magdur_dc"]),
                silah=str(kayit.get("silah") or "Bilinmiyor"),
                konum_metni=str(kayit.get("konum_metni") or "Bilinmiyor"),
                zaman=int(kayit.get("zaman") or kayit.get("olusturma_ts") or time.time()),
                durum_metni=durum_metni,
                renk=renk,
                kanit_var=bool(kayit.get("kanit_var")),
                alinan=alinan or kayit.get("alinan"),
            )
            if butonlari_kaldir:
                await mesaj.edit(embed=embed, view=None)
            else:
                await mesaj.edit(embed=embed)
        except Exception:
            log.exception("Gasp log mesajı düzenlenemedi (gid=%s)", kayit.get("id"))

    @staticmethod
    def _kanit_dogrula(kanit: Any) -> Optional[str]:
        """Kanıt ekinin tür (image/ veya video/) ve boyut (<= 25 MB) doğrulamasını yapar."""
        if kanit is None:
            return "Kanıt dosyası eklemelisiniz."
        ctype = str(getattr(kanit, "content_type", "") or "").lower()
        if not (ctype.startswith("image/") or ctype.startswith("video/")):
            return "Kanıt yalnızca görsel (image/*) veya video (video/*) dosyası olmalıdır."
        boyut = getattr(kanit, "size", None)
        if not isinstance(boyut, int) or boyut <= 0 or boyut > MAKS_KANIT_BOYUT:
            return "Kanıt dosyası en fazla 25 MB olmalıdır."
        return None

    # ── 3) İKİ GİRİŞ, TEK İŞLEV ──

    async def oyun_gasp(self, ctx: Ctx):
        """Oyun içi ;gasp komutunu doğrular ve sonucu ASCII :pm ile bildirir."""
        try:
            if not roblox_to_discord(ctx.roblox_id):
                self._pm_gonder(ctx.roblox_ad, "Kayitli degilsin.")
                return
            _, mesaj = await self.gasp_baslat(int(ctx.roblox_id), magdur_rid=None, kanit=None, kaynak="oyun")
            self._pm_gonder(ctx.roblox_ad, mesaj)
        except Exception:
            log.exception(";gasp işlenirken beklenmeyen hata (rid=%s)", ctx.roblox_id)
            self._pm_gonder(ctx.roblox_ad, "Komut sirasinda hata olustu.")

    async def gasp_baslat(
        self,
        oldur_rid: int,
        magdur_rid: Optional[int] = None,
        kanit: Any = None,
        kaynak: str = "oyun",
    ) -> Tuple[bool, str]:
        """Hem oyun içi ;gasp hem Discord /gasp için ortak doğrulama ve talep oluşturma akışı."""
        oldur_rid = int(oldur_rid)
        oldur_dc = roblox_to_discord(oldur_rid)
        if not oldur_dc:
            return False, "Kayitli degilsin." if kaynak == "oyun" else "Roblox hesabın kayıtlı değil."

        secilen_kill: Optional[Dict[str, Any]] = None

        if kaynak == "oyun":
            konumlar = await taze_konumlar(self.bot)
            if konumlar is None:
                return False, "Konum alinamadi, tekrar dene."
            yazan_bilgi = self._oyuncu_konumu_bul(konumlar, oldur_rid)
            yazan_konum = self._konum_ayristir(yazan_bilgi)
            if yazan_konum is None:
                return False, "Sunucuda gorunmuyorsun."

            adaylar = []
            for r in self.depo.bul(oldur_rid, OLU_PENCERE_SN):
                k_konum = r.get("konum")
                if not k_konum:
                    continue
                d = mesafe(yazan_konum["x"], yazan_konum["z"], k_konum["x"], k_konum["z"])
                if d <= self.gasp_mesafe:
                    adaylar.append((d, -r["zaman"], r))

            if not adaylar:
                return False, "Yakininda gasp edilecek bir olum yok."
            adaylar.sort(key=lambda t: (t[0], t[1]))
            secilen_kill = adaylar[0][2]
        elif kaynak == "discord":
            hata = self._kanit_dogrula(kanit)
            if hata:
                return False, hata
            if magdur_rid is None:
                return False, "Geçerli bir mağdur belirtilmelidir."
            magdur_rid = int(magdur_rid)
            if magdur_rid == oldur_rid:
                return False, "Kendine gasp talebi açamazsın."
            eslesenler = list(self.depo.bul(oldur_rid, SLASH_PENCERE_SN, victim_rid=magdur_rid))
            if not eslesenler:
                return False, "Son 30 dakikada bu kişiyi öldürdüğün bir kayıt bulunamadı."
            secilen_kill = max(eslesenler, key=lambda r: r["zaman"])
        else:
            return False, "Gecersiz kaynak."

        # İki tarafın da kayıtlı olduğunu doğrula
        magdur_dc = roblox_to_discord(secilen_kill["victim_rid"])
        if not magdur_dc:
            return False, "Magdur kayitli degil." if kaynak == "oyun" else "Mağdurun Roblox hesabı kayıtlı değil."
        if int(oldur_dc) == int(magdur_dc):
            return False, "Kendine gasp acamazsin." if kaynak == "oyun" else "Kendine gasp talebi açamazsın."

        kill_id = secilen_kill["id"]
        gid = uuid.uuid4().hex[:12]

        # Çift gasp engeli (kilit altında rezerve et; kanal gönderimi başarısız olursa geri alınır)
        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            if (
                secilen_kill.get("gasplandi")
                or kill_id in self._islenen_kill_idler
                or any(k.get("kill_id") == kill_id for k in kayitlar.values())
            ):
                return (
                    False,
                    "Bu olum zaten gasplandi." if kaynak == "oyun" else "Bu öldürme kaydı zaten gasp edildi.",
                )
            secilen_kill["gasplandi"] = True
            self._islenen_kill_idler.add(kill_id)

        kayit_kaydedildi = False
        try:
            kanal = await self._log_kanali_bul()
            if kanal is None:
                log.error("Gasp log kanalı bulunamadı (ID: %s)", LOG_KANAL_ID)
                return False, "Log kanali bulunamadi." if kaynak == "oyun" else "Gasp log kanalı bulunamadı."

            konum_metni = self._konum_metni(secilen_kill.get("konum"))
            embed = self._log_embed_olustur(
                oldur_dc=int(oldur_dc),
                oldur_ad=secilen_kill["killer_ad"],
                magdur_dc=int(magdur_dc),
                magdur_ad=secilen_kill["victim_ad"],
                silah=secilen_kill["silah"],
                konum_metni=konum_metni,
                zaman=secilen_kill["zaman"],
                durum_metni="Mağdur onayı bekleniyor",
                renk=discord.Color.gold(),
                kanit_var=(kanit is not None),
            )
            view = discord.ui.View(timeout=None)
            view.add_item(GaspButon("onay", gid))
            view.add_item(GaspButon("red", gid))

            send_kwargs: Dict[str, Any] = {
                "content": f"<@{int(magdur_dc)}>",
                "embed": embed,
                "view": view,
                "allowed_mentions": discord.AllowedMentions(
                    users=[discord.Object(id=int(magdur_dc))],
                    roles=False,
                    everyone=False,
                ),
            }
            if kanit is not None:
                send_kwargs["file"] = await kanit.to_file()

            try:
                log_mesaj = await kanal.send(**send_kwargs)
            except Exception:
                log.exception("Gasp log mesajı gönderilemedi (kill_id=%s)", kill_id)
                return False, "Gasp talebi gonderilemedi." if kaynak == "oyun" else "Gasp log kanalına mesaj gönderilemedi."

            yeni_kayit = {
                "id": gid,
                "kill_id": kill_id,
                "oldur_dc": int(oldur_dc),
                "magdur_dc": int(magdur_dc),
                "oldur_ad": secilen_kill["killer_ad"],
                "magdur_ad": secilen_kill["victim_ad"],
                "silah": secilen_kill["silah"],
                "konum_metni": konum_metni,
                "durum": "bekliyor",
                "log_mesaj_id": log_mesaj.id,
                "olusturma_ts": time.time(),
                "onay_ts": None,
                "zaman": secilen_kill["zaman"],
                "kanit_var": bool(kanit is not None),
                "dm_tekrar_gonderildi": False,
                "alinan": None,
            }
            async with self.kilit:
                kayitlar = self._kayitlari_oku()
                kayitlar[gid] = yeni_kayit
                self._kayitlari_yaz(kayitlar)
            kayit_kaydedildi = True
            return True, "Gasp talebi olusturuldu."
        finally:
            async with self.kilit:
                self._islenen_kill_idler.discard(kill_id)
                if not kayit_kaydedildi:
                    secilen_kill["gasplandi"] = False

    # ── 4) ONAY / RED BUTONU ──

    async def buton(self, it: discord.Interaction, eylem: str, gid: str):
        """Log mesajındaki kalıcı Onay/Red butonuna basıldığında çalışır."""
        # 3) Onay / red kontrolü (kilit içinde hiçbir Discord await çağrısı yapılmaz)
        ret_mesaji: Optional[str] = None
        kayit_kopya: Optional[Dict[str, Any]] = None
        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            kayit = kayitlar.get(gid)
            if not kayit:
                ret_mesaji = "Bu gasp talebi bulunamadı."
            elif it.user.id != int(kayit["magdur_dc"]):
                ret_mesaji = "Bu butona yalnızca mağdur basabilir."
            elif kayit.get("durum") != "bekliyor":
                ret_mesaji = "Bu talep zaten sonuçlandı."
            elif eylem == "red":
                kayit["durum"] = "reddedildi"
                kayitlar[gid] = kayit
                self._kayitlari_yaz(kayitlar)
                kayit_kopya = dict(kayit)
            elif eylem == "onay":
                kayit["durum"] = "onaylandi"
                kayit["onay_ts"] = time.time()
                kayitlar[gid] = kayit
                self._kayitlari_yaz(kayitlar)
                kayit_kopya = dict(kayit)
            else:
                ret_mesaji = "Geçersiz işlem."

        if ret_mesaji is not None:
            return await it.response.send_message(
                ret_mesaji,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        # 3 saniye kuralı: ağır Discord çağrılarından önce defer ile yanıtla
        await it.response.defer()

        if eylem == "red":
            await self._log_mesajini_duzenle(
                kayit_kopya,
                "Mağdur reddetti",
                discord.Color.red(),
                butonlari_kaldir=True,
            )
            return

        # ONAY: log mesajını güncelle, sonra öldürene DM'den seçim menüsünü gönder
        await self._log_mesajini_duzenle(
            kayit_kopya,
            "Onaylandı, öldüren eşya seçiyor",
            discord.Color.blue(),
            butonlari_kaldir=True,
        )
        await self._secim_dm_gonder(kayit_kopya)

    # ── 5) SEÇİM MENÜSÜ VE SÜRE TAKİBİ ──

    async def _magdur_seceneklerini_oku(self, magdur_dc: int) -> Tuple[List[Tuple[str, int]], int]:
        """Mağdurun envanterini _ENV_LOCK altında taze okur (sadece okuma, yazma yok)."""
        async with _ENV_LOCK:
            veri = _get_raw_data()
        profil = (veri.get("users") or {}).get(str(magdur_dc)) or {}
        env = profil.get("inventory") or {}
        esyalar: List[Tuple[str, int]] = []
        for ad, adet in env.items():
            if isinstance(adet, int) and not isinstance(adet, bool) and adet > 0:
                esyalar.append((str(ad), adet))
        esyalar.sort(key=lambda x: x[0].lower())
        nakit_payi = max(0, int(profil.get("cash", 0)) // 3)
        return esyalar, nakit_payi

    async def _kullanici_bul(self, dc_id: int):
        kullanici = self.bot.get_user(int(dc_id))
        if kullanici is None:
            try:
                kullanici = await self.bot.fetch_user(int(dc_id))
            except Exception:
                kullanici = None
        return kullanici

    async def _secim_dm_gonder(self, kayit: Dict[str, Any]):
        """Öldürene mağdurun güncel eşya/nakit seçim menüsünü DM olarak gönderir."""
        gid = kayit["id"]
        oldur_dc = int(kayit["oldur_dc"])
        magdur_dc = int(kayit["magdur_dc"])
        magdur_ad = str(kayit.get("magdur_ad") or magdur_dc)

        esyalar, nakit_payi = await self._magdur_seceneklerini_oku(magdur_dc)
        if not esyalar and nakit_payi <= 0:
            async with self.kilit:
                kayitlar = self._kayitlari_oku()
                if gid in kayitlar and kayitlar[gid].get("durum") == "onaylandi":
                    kayitlar[gid]["durum"] = "tamamlandi"
                    kayitlar[gid]["alinan"] = "Yok (mağdurun alınacak bir şeyi yok)"
                    self._kayitlari_yaz(kayitlar)
                    kayit = dict(kayitlar[gid])
            await self._log_mesajini_duzenle(
                kayit,
                "Mağdurun alınacak bir şeyi yok",
                discord.Color.light_grey(),
                butonlari_kaldir=True,
                alinan="Yok",
            )
            return

        kullanici = await self._kullanici_bul(oldur_dc)
        if kullanici is None:
            await self._dm_kapali_isaretle(gid, kayit)
            return

        bitis_ts = int((kayit.get("onay_ts") or time.time()) + SECIM_SURESI_SN)
        embed = discord.Embed(
            title="💰 Gasp Onaylandı — Seçim Yap",
            description=(
                f"**{magdur_ad}** gasp talebini onayladı.\n"
                f"Aşağıdaki menüden **tek bir eşya (1 adet)** veya **nakdin üçte birini** seç.\n"
                f"⏱️ **Son Seçim Zamanı:** <t:{bitis_ts}:R>"
            ),
            color=discord.Color.blue(),
            timestamp=datetime.now(TZ_TR),
        )
        embed.set_footer(text=f"Gasp ID: {gid} • Piyade RP")

        view = SecimView(
            cog=self,
            gid=gid,
            oldur_dc=oldur_dc,
            magdur_ad=magdur_ad,
            esya_listesi=esyalar,
            nakit_payi=nakit_payi,
            sayfa=0,
        )

        try:
            await kullanici.send(
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await self._dm_kapali_isaretle(gid, kayit)
            return
        except Exception:
            log.exception("Öldürene gasp seçim DM'i gönderilemedi (gid=%s)", gid)
            await self._dm_kapali_isaretle(gid, kayit)
            return

        # Kalan seçim süresi için zamanlayıcı başlat
        kalan = max(0.0, ((kayit.get("onay_ts") or time.time()) + SECIM_SURESI_SN) - time.time())
        eski_gorev = self._secim_sayaclari.get(gid)
        if eski_gorev and not eski_gorev.done() and eski_gorev is not asyncio.current_task():
            eski_gorev.cancel()
        gorev = asyncio.create_task(self._secim_suresi_bekle(gid, kalan))
        gorev.add_done_callback(_gorev_hata_yakala)
        self._secim_sayaclari[gid] = gorev

    async def _dm_kapali_isaretle(self, gid: str, kayit: Dict[str, Any]):
        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            if gid in kayitlar and kayitlar[gid].get("durum") == "onaylandi":
                kayitlar[gid]["durum"] = "beklemede"
                self._kayitlari_yaz(kayitlar)
                kayit = dict(kayitlar[gid])
        await self._log_mesajini_duzenle(
            kayit,
            "Öldüren kişinin DM'i kapalı, yetkili bakacak",
            discord.Color.orange(),
            butonlari_kaldir=True,
        )

    async def _secim_suresi_bekle(self, gid: str, sure_sn: float):
        try:
            if sure_sn > 0:
                await asyncio.sleep(sure_sn)
            guncellenen = None
            async with self.kilit:
                kayitlar = self._kayitlari_oku()
                kayit = kayitlar.get(gid)
                if kayit and kayit.get("durum") == "onaylandi":
                    kayit["durum"] = "suresi_doldu"
                    kayitlar[gid] = kayit
                    self._kayitlari_yaz(kayitlar)
                    guncellenen = dict(kayit)
            if guncellenen:
                await self._log_mesajini_duzenle(
                    guncellenen,
                    "Süresi doldu (seçim yapılmadı)",
                    discord.Color.dark_grey(),
                    butonlari_kaldir=True,
                )
        except asyncio.CancelledError:
            return
        finally:
            if self._secim_sayaclari.get(gid) is asyncio.current_task():
                self._secim_sayaclari.pop(gid, None)

    async def _yarim_kalanlari_gonder(self):
        """Bot yeniden başladığında 'onaylandi' kalan kayıtlar için seçim DM'ini en fazla 1 kez gönderir."""
        try:
            wait_fn = getattr(self.bot, "wait_until_ready", None)
            if callable(wait_fn):
                await wait_fn()
            simdi = time.time()
            gonderilecekler: List[Dict[str, Any]] = []
            suresi_dolanlar: List[Dict[str, Any]] = []

            async with self.kilit:
                kayitlar = self._kayitlari_oku()
                degisti = False
                for gid, kayit in kayitlar.items():
                    if kayit.get("durum") != "onaylandi":
                        continue
                    onay_ts = kayit.get("onay_ts") or kayit.get("olusturma_ts") or simdi
                    if simdi - float(onay_ts) >= SECIM_SURESI_SN:
                        kayit["durum"] = "suresi_doldu"
                        kayitlar[gid] = kayit
                        suresi_dolanlar.append(dict(kayit))
                        degisti = True
                    elif not kayit.get("dm_tekrar_gonderildi"):
                        kayit["dm_tekrar_gonderildi"] = True
                        kayitlar[gid] = kayit
                        gonderilecekler.append(dict(kayit))
                        degisti = True
                if degisti:
                    self._kayitlari_yaz(kayitlar)

            for k in suresi_dolanlar:
                await self._log_mesajini_duzenle(
                    k,
                    "Süresi doldu (seçim yapılmadı)",
                    discord.Color.dark_grey(),
                    butonlari_kaldir=True,
                )
            for k in gonderilecekler:
                await self._secim_dm_gonder(k)
        except asyncio.CancelledError:
            return
        except Exception:
            log.exception("Yarım kalan gasp kayıtları işlenirken hata")

    # ── 6) SEÇİM VE ATOMİK DEVİR ──

    async def secim_yapildi(
        self,
        gid: str,
        secim_ham: str,
        it: discord.Interaction,
        deger_haritasi: Optional[Dict[str, str]] = None,
    ):
        """Öldüren menüden seçim yaptığında çift seçimi engelleyip atomik devri başlatır."""
        secim = "__nakit__" if secim_ham == "__nakit__" else (deger_haritasi or {}).get(secim_ham, secim_ham)

        # Çift tıklama/çift seçim engeli: devirden hemen önce durumu "tamamlandi" yap
        gecersiz = False
        magdur_dc = 0
        oldur_dc = 0
        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            kayit = kayitlar.get(gid)
            if not kayit or kayit.get("durum") != "onaylandi":
                gecersiz = True
            else:
                kayit["durum"] = "tamamlandi"
                kayitlar[gid] = kayit
                self._kayitlari_yaz(kayitlar)
                magdur_dc = int(kayit["magdur_dc"])
                oldur_dc = int(kayit["oldur_dc"])

        if gecersiz:
            return await it.followup.send(
                "Bu gasp talebi için seçim zaten tamamlandı veya süresi doldu.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        ok, mesaj, alinan = await self.devret(magdur_dc, oldur_dc, secim)
        if not ok:
            # Devir başarısızsa durumu "onaylandi"ya geri al
            async with self.kilit:
                kayitlar = self._kayitlari_oku()
                if gid in kayitlar and kayitlar[gid].get("durum") == "tamamlandi" and not kayitlar[gid].get("alinan"):
                    kayitlar[gid]["durum"] = "onaylandi"
                    self._kayitlari_yaz(kayitlar)
            await it.followup.send(
                f"❌ {mesaj}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        # Başarılı: zamanlayıcıyı iptal et, alınan bilgisini kaydet, DM ve log mesajını güncelle
        sayac = self._secim_sayaclari.pop(gid, None)
        if sayac and not sayac.done() and sayac is not asyncio.current_task():
            sayac.cancel()

        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            if gid in kayitlar:
                kayitlar[gid]["alinan"] = alinan
                self._kayitlari_yaz(kayitlar)
                kayit_kopya = dict(kayitlar[gid])
            else:
                kayit_kopya = {}

        if getattr(it, "message", None) is not None:
            try:
                onay_embed = discord.Embed(
                    title="✅ Gasp Tamamlandı",
                    description=f"Seçimin başarıyla devredildi.\n🎁 **Alınan:** **{alinan}**",
                    color=discord.Color.green(),
                    timestamp=datetime.now(TZ_TR),
                )
                await it.message.edit(embed=onay_embed, view=None)
            except Exception:
                log.exception("Öldürenin DM seçim mesajı güncellenemedi (gid=%s)", gid)

        await it.followup.send(
            f"✅ Gasp tamamlandı! Alınan: **{alinan}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        if kayit_kopya:
            await self._log_mesajini_duzenle(
                kayit_kopya,
                "Tamamlandı",
                discord.Color.green(),
                butonlari_kaldir=True,
                alinan=alinan,
            )

    async def devret(self, magdur_dc: int, oldur_dc: int, secim: str) -> Tuple[bool, str, Optional[str]]:
        """
        Tek _ENV_LOCK altında oku -> doğrula -> değiştir -> TEK kayıt ile devir yapar.
        Kilit içinde ASLA Discord veya başka bir await çağrısı yapılmaz.
        Dönüş: (ok, mesaj, alinan_metin)
        """
        async with _ENV_LOCK:
            veri = _get_raw_data()
            users = veri.setdefault("users", {})
            m = users.get(str(magdur_dc))
            if not m:
                return False, "Mağdurun envanter kaydı yok.", None

            # cogs/envanter_sistemi.py:get_user_profile (satır 106-116) ile birebir aynı varsayılan profil
            o_uid = str(oldur_dc)
            if o_uid not in users:
                users[o_uid] = {
                    "cash": 1000,
                    "bank": 5000,
                    "inventory": {},
                }
            o = users[o_uid]
            o.setdefault("cash", 1000)
            o.setdefault("bank", 5000)
            o.setdefault("inventory", {})

            if secim == "__nakit__":
                pay = int(m.get("cash", 0)) // 3
                if pay <= 0:
                    return False, "Mağdurun nakdi yetersiz.", None
                m["cash"] = int(m.get("cash", 0)) - pay
                o["cash"] = int(o.get("cash", 0)) + pay
                alinan = f"{format_usd(pay)} nakit"
            else:
                env = m.setdefault("inventory", {})
                mevcut = int(env.get(secim, 0))
                if mevcut <= 0:
                    return False, "Bu eşya artık mağdurda yok.", None
                adet = 1 if GASP_ADET_MODU == "bir" else mevcut
                env[secim] = mevcut - adet
                if env[secim] <= 0:
                    env.pop(secim, None)
                oe = o.setdefault("inventory", {})
                oe[secim] = int(oe.get(secim, 0)) + adet
                alinan = f"{secim} x{adet}"

            _save_raw_data(veri)
        return True, "OK", alinan

    # ── 7) ARKA PLAN SÜRE KONTROLÜ (30 SN) ──

    async def suresi_dolanlari_kontrol_et(self):
        """Süresi dolan 'bekliyor' ve 'onaylandi' kayıtlarını 'suresi_doldu' yapar."""
        simdi = time.time()
        guncellenecekler: List[Tuple[Dict[str, Any], str]] = []

        async with self.kilit:
            kayitlar = self._kayitlari_oku()
            degisti = False
            for gid, kayit in kayitlar.items():
                durum = kayit.get("durum")
                if durum == "bekliyor":
                    olusturma = float(kayit.get("olusturma_ts") or 0.0)
                    if simdi - olusturma >= ONAY_SURESI_SN:
                        kayit["durum"] = "suresi_doldu"
                        kayitlar[gid] = kayit
                        guncellenecekler.append((dict(kayit), "Süresi doldu (mağdur yanıtlamadı)"))
                        degisti = True
                elif durum == "onaylandi":
                    onay_ts = float(kayit.get("onay_ts") or kayit.get("olusturma_ts") or 0.0)
                    if simdi - onay_ts >= SECIM_SURESI_SN:
                        kayit["durum"] = "suresi_doldu"
                        kayitlar[gid] = kayit
                        guncellenecekler.append((dict(kayit), "Süresi doldu (seçim yapılmadı)"))
                        degisti = True
            if degisti:
                self._kayitlari_yaz(kayitlar)

        for kayit, metin in guncellenecekler:
            sayac = self._secim_sayaclari.pop(kayit["id"], None)
            if sayac and not sayac.done() and sayac is not asyncio.current_task():
                sayac.cancel()
            await self._log_mesajini_duzenle(
                kayit,
                metin,
                discord.Color.dark_grey(),
                butonlari_kaldir=True,
            )

    @tasks.loop(seconds=30)
    async def sure_kontrol_loop(self):
        try:
            await self.suresi_dolanlari_kontrol_et()
        except Exception:
            log.exception("Gasp süre kontrol döngüsünde hata")

    @sure_kontrol_loop.before_loop
    async def before_sure_kontrol_loop(self):
        wait_fn = getattr(self.bot, "wait_until_ready", None)
        if callable(wait_fn):
            await wait_fn()

    # ── SLASH KOMUTLARI (/gasp VE /gasp-ayar) ──

    @app_commands.command(name="gasp", description="Son 30 dakikada öldürdüğün kişiye kanıtla gasp talebi açar.")
    @app_commands.describe(
        kisi="Gasp talebi açacağın (öldürdüğün) Discord kullanıcısı",
        kanit="Görsel veya video kanıt dosyası (en fazla 25 MB)",
    )
    async def slash_gasp(self, interaction: discord.Interaction, kisi: discord.Member, kanit: discord.Attachment):
        """Kanıtlı Discord /gasp komutu."""
        try:
            hata = self._kanit_dogrula(kanit)
            if hata:
                return await interaction.response.send_message(
                    f"❌ {hata}",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            if interaction.user.id == kisi.id:
                return await interaction.response.send_message(
                    "❌ Kendine gasp talebi açamazsın.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            # Kesin kayıt çözümlemesi (display_name tahmini kullanılmaz)
            _, oldur_rid_str = discord_to_roblox(interaction.user.id, "")
            _, magdur_rid_str = discord_to_roblox(kisi.id, "")
            if not (oldur_rid_str and str(oldur_rid_str).isdigit()):
                return await interaction.response.send_message(
                    "❌ Roblox hesabın kayıtlı değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if not (magdur_rid_str and str(magdur_rid_str).isdigit()):
                return await interaction.response.send_message(
                    "❌ Seçtiğin kişinin Roblox hesabı kayıtlı değil.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            await interaction.response.defer(ephemeral=True)
            ok, mesaj = await self.gasp_baslat(
                int(oldur_rid_str),
                magdur_rid=int(magdur_rid_str),
                kanit=kanit,
                kaynak="discord",
            )
            onek = "✅" if ok else "❌"
            await interaction.followup.send(
                f"{onek} {mesaj}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            log.exception("/gasp komutu işlenirken beklenmeyen hata")
            if interaction.response.is_done():
                await interaction.followup.send(
                    "❌ Gasp talebi işlenirken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await interaction.response.send_message(
                    "❌ Gasp talebi işlenirken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    @app_commands.command(name="gasp-ayar", description="Oyun içi ;gasp mesafe sınırını (1-100) günceller.")
    @app_commands.rename(mesafe_degeri="mesafe")
    @app_commands.describe(mesafe_degeri="Öldürme noktasına azami mesafe sınırı (1 ile 100 arası)")
    async def gasp_ayar(self, interaction: discord.Interaction, mesafe_degeri: float):
        """Yalnızca yetkili rolün gasp_mesafe ayarını güncellemesini sağlar."""
        try:
            if not _yetkili_mi(interaction.user):
                return await interaction.response.send_message(
                    "❌ Bu komutu kullanmak için yetkiniz bulunmuyor.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if (
                isinstance(mesafe_degeri, bool)
                or not isinstance(mesafe_degeri, (int, float))
                or not math.isfinite(mesafe_degeri)
                or mesafe_degeri < 1
                or mesafe_degeri > 100
            ):
                return await interaction.response.send_message(
                    "❌ `mesafe` değeri **1 ile 100** arasında bir sayı olmalıdır.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            self.gasp_mesafe = float(mesafe_degeri)
            mevcut = load_json(ERLC_AYAR_FILE, {})
            if not isinstance(mevcut, dict):
                mevcut = {}
            mevcut["gasp_mesafe"] = self.gasp_mesafe
            kayit_ok = save_json_atomic(ERLC_AYAR_FILE, mevcut)
            ek = "" if kayit_ok else " ⚠️ (Diske yazılamadı, yalnızca bellekte güncellendi.)"
            await interaction.response.send_message(
                f"✅ `gasp_mesafe` = **{_sinir_metni(self.gasp_mesafe)} birim** olarak güncellendi.{ek}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            log.exception("/gasp-ayar komutu işlenirken beklenmeyen hata")
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ Ayar güncellenirken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


async def setup(bot: commands.Bot):
    await bot.add_cog(Gasp(bot))
