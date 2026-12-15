# -*- coding: utf-8 -*-
"""
ER:LC Envantersiz Silah Kullanımı (E.S.K) denetim modülü.
LiveRadar'ın yayınladığı 'erlc_kill_log' olayını dinler; yeni sorgu döngüsü açmaz.
"""

import asyncio
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Set, Tuple

import discord
from discord import app_commands
from discord.ext import commands

from cogs.envanter_sistemi import SILAH_ESYALARI, _ENV_LOCK, _get_raw_data
from cogs.live_radar import roblox_to_discord
from utils.erlc_komut import varsayilan_kuyruk
from utils.silah import eslesen_envanter_silahi, norm
from utils.storage import load_json, save_json_atomic

log = logging.getLogger("erlc.silah_kontrol")

# ── SABİTLER VE AYARLAR ──
ESK_AKTIF = True
ESK_TAKIMLAR = ["Civilian"]
ESK_LOG_KANAL_ID = 1557045447808520393
ESK_YETKILI_ROL_ID = 1559247570381832272
AYAR_YETKILI_ROL_ID = 1534712195709927605
PM_COOLDOWN_SN = 120.0
PING_COOLDOWN_SN = 120.0

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
SILAHLAR_FILE = os.path.join(DATA_DIR, "silahlar.json")
SILAH_ESLESME_FILE = os.path.join(DATA_DIR, "silah_eslesme.json")
ESK_AYAR_FILE = os.path.join(DATA_DIR, "esk_ayar.json")

TZ_TR = timezone(timedelta(hours=3))

# Railway Volume /app/data klasörünü maskelerse bile E.S.K katalog ve eşleşmesinin
# boş kalmaması için 33 ER:LC silahını içeren varsayılan yedek tablo
VARSAYILAN_SILAH_ESLESME: Dict[str, list] = {
    "Beretta M9": ["Beretta 92"],
    "M249": [],
    "Remington MSR": [],
    "AK47": [],
    "PPSH 41": [],
    "Colt M1911": ["Colt 1911"],
    "Remington 700": [],
    "TEC-9": [],
    "Desert Eagle": [],
    "M14": [],
    "LMT L129A1": [],
    "Kriss Vector": [],
    "Colt Python": [],
    "Skorpion": [],
    "Remington 870": [],
    "Lemat Revolver": [],
    "Ruger SR 556": [],
    "Orsis T 5000": [],
    "M&P 15": [],
    "Glock 17": [],
    "M&P 9": [],
    "Sauer P226": [],
    "Shield 9": [],
    "FN Five-seven": [],
    "M4A1": [],
    "Fabarm FP6": [],
    "Benelli M4": [],
    "MP5": [],
    "Kahr CW9": [],
    "Model 29": [],
    "SPAS 12": [],
    "Type 89": [],
    "G36C": [],
}


def _katalog_yukle(eslesme_yedek: Optional[Dict[str, list]] = None) -> Set[str]:
    """
    data/silahlar.json içindeki tüm silah adlarını normalize edilmiş küme olarak döndürür.
    Dosya Railway Volume nedeniyle diskte yoksa eşleşme tablosu anahtarlarına (33 silah) düşer.
    """
    veri = load_json(SILAHLAR_FILE, {})
    adlar: Set[str] = set()
    if isinstance(veri, dict):
        for ad in (veri.get("silahlar") or {}).keys():
            n = norm(ad)
            if n:
                adlar.add(n)
        for grup_listesi in (veri.get("gruplar") or {}).values():
            if isinstance(grup_listesi, list):
                for ad in grup_listesi:
                    n = norm(ad)
                    if n:
                        adlar.add(n)
    if not adlar:
        yedek = eslesme_yedek if isinstance(eslesme_yedek, dict) and eslesme_yedek else VARSAYILAN_SILAH_ESLESME
        for ad in yedek.keys():
            n = norm(ad)
            if n:
                adlar.add(n)
        log.info("data/silahlar.json bulunamadı; yedek katalog kullanıldı (%d silah).", len(adlar))
    return adlar


def _eslesme_yukle() -> Dict[str, list]:
    """
    data/silah_eslesme.json dosyasından ER:LC -> envanter silah eşleşmesini yükler.
    Dosya yoksa veya boşsa (ör. yeni bağlanan Railway Volume) varsayılan 33 silahlık
    tabloyu atomik olarak diske yazar ve döndürür.
    """
    veri = load_json(SILAH_ESLESME_FILE, {})
    if isinstance(veri, dict) and veri:
        return veri
    yedek = {k: list(v) for k, v in VARSAYILAN_SILAH_ESLESME.items()}
    save_json_atomic(SILAH_ESLESME_FILE, yedek)
    log.info("data/silah_eslesme.json bulunamadı; varsayılan eşleşme tablosu oluşturuldu (%d silah).", len(yedek))
    return yedek


def _mod_yukle() -> str:
    """data/esk_ayar.json dosyasından çalışma modunu ('canli' veya 'deneme') okur."""
    veri = load_json(ESK_AYAR_FILE, {})
    if isinstance(veri, dict):
        mod = str(veri.get("mod") or "canli").strip().lower()
        if mod in ("deneme", "canli"):
            return mod
    return "canli"


def _yetkili_mi(member: Any) -> bool:
    """Kullanıcının yalnızca izin verilen ayar rolüne sahip olup olmadığını kontrol eder."""
    return any(r.id == AYAR_YETKILI_ROL_ID for r in getattr(member, "roles", []))


class SilahKontrol(commands.Cog):
    """Öldürme kayıtlarında envantersiz silah kullanımını denetleyen cog."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.mod: str = _mod_yukle()
        self.eslesme: Dict[str, list] = _eslesme_yukle()
        self.katalog_norm: Set[str] = _katalog_yukle(self.eslesme)

        # Envanterdeki silahları embed'de göstermek için bilinen silah eşya adları kümesi
        self.bilinen_silah_esyalari_norm: Set[str] = set(self.katalog_norm)
        for ad in SILAH_ESYALARI.keys():
            self.bilinen_silah_esyalari_norm.add(norm(ad))
        for eslesenler in self.eslesme.values():
            if isinstance(eslesenler, list):
                for ad in eslesenler:
                    if ad:
                        self.bilinen_silah_esyalari_norm.add(norm(ad))

        # Bellekte tutulan çalışma sayaçları (/erlc-teshis tarafından okunur)
        self.sayaclar: Dict[str, int] = {
            "islenen": 0,
            "uyari": 0,
            "atlanan_katalog": 0,
            "atlanan_takim": 0,
            "atlanan_kayitsiz": 0,
            "atlanan_envanterde_var": 0,
        }

        # Tekrar ve hız sınırı takibi
        self._islenen_uyarilar: Set[Tuple[str, str, Any]] = set()
        self._son_pm: Dict[Tuple[str, str], float] = {}
        self._son_ping: Dict[str, float] = {}

    def _oyuncu_takimi_bul(self, killer_id: str, killer_name: str) -> Optional[str]:
        """LiveRadar.aktif_oyuncular içinden öldüren oyuncunun takım adını okur (yoksa None)."""
        radar = self.bot.get_cog("LiveRadar")
        if radar is None:
            return None
        aktif = getattr(radar, "aktif_oyuncular", None) or {}
        hedef_bilgi = None

        # Önce Roblox ID ile kesin arama
        if killer_id and killer_id != "0":
            for _, bilgi in aktif.items():
                if isinstance(bilgi, dict) and str(bilgi.get("roblox_id") or "") == str(killer_id):
                    hedef_bilgi = bilgi
                    break

        # ID ile bulunamadıysa ad ile arama
        if hedef_bilgi is None and killer_name:
            if killer_name in aktif and isinstance(aktif[killer_name], dict):
                hedef_bilgi = aktif[killer_name]
            else:
                kn_low = killer_name.lower()
                for ad, bilgi in aktif.items():
                    if ad.lower() == kn_low and isinstance(bilgi, dict):
                        hedef_bilgi = bilgi
                        break

        if not isinstance(hedef_bilgi, dict):
            return None

        takim = hedef_bilgi.get("team")
        if takim is None:
            takim = hedef_bilgi.get("Team")
        if takim is None:
            return None
        takim_str = str(takim).strip()
        return takim_str or None

    def _envanter_silahlari_metni(self, envanter: dict) -> str:
        """Envanterde adet > 0 olan bilinen silah eşyalarını okunabilir metne çevirir."""
        bulunanlar = []
        for ad, adet in (envanter or {}).items():
            if isinstance(adet, int) and not isinstance(adet, bool) and adet > 0:
                if norm(ad) in self.bilinen_silah_esyalari_norm:
                    bulunanlar.append(f"{ad} (x{adet})")
        return ", ".join(bulunanlar) if bulunanlar else "Yok"

    @commands.Cog.listener("on_erlc_kill_log")
    async def kill(self, k: dict, pos_info: dict):
        """LiveRadar'dan gelen her yeni öldürme kaydını 8 adımlı sırayla denetler."""
        try:
            # 1) Genel aktiflik kontrolü
            if not ESK_AKTIF:
                return
            if not isinstance(k, dict):
                return

            self.sayaclar["islenen"] += 1

            # live_radar.py:_process_kill_logs (satır 518-542) ile birebir aynı alan okuması
            ts = k.get("Timestamp", 0)
            killer_raw = str(k.get("Killer", "Bilinmiyor:0"))
            victim_raw = str(k.get("Killed", "Bilinmiyor:0"))
            killer_name = killer_raw.split(":")[0].strip()
            killer_id = killer_raw.split(":")[1].strip() if ":" in killer_raw else "0"
            victim_name = victim_raw.split(":")[0].strip()

            # 2) Silah adını oku; boş/None/"none"/"null" ise silahsız öldürme, çık
            raw_silah = k.get("Weapon")
            if not raw_silah or str(raw_silah).strip().lower() in ("none", "null", ""):
                return
            silah = str(raw_silah).strip()

            # 3) Silah data/silahlar.json kataloğunda değilse (yumruk, sopa, araç vb.) atla
            silah_norm = norm(silah)
            if silah_norm not in self.katalog_norm:
                self.sayaclar["atlanan_katalog"] += 1
                log.info("eşleşmeyen silah (katalogda yok): %s", silah)
                return

            # 4) Öldürenin takımını LiveRadar'dan al; yoksa/bilinmiyorsa çık, ESK_TAKIMLAR dışındaysa muaf
            takim = self._oyuncu_takimi_bul(killer_id, killer_name)
            if not takim:
                self.sayaclar["atlanan_takim"] += 1
                return
            izinli_takimlar = {t.lower() for t in ESK_TAKIMLAR}
            if takim.lower() not in izinli_takimlar:
                return

            # 5) Kayıtlı Discord hesabı kontrolü (kayıtsız oyuncuyu suçlama)
            isim_yedek = killer_name if killer_id in ("", "0") else ""
            discord_id = roblox_to_discord(killer_id, isim_yedek)
            if not discord_id:
                self.sayaclar["atlanan_kayitsiz"] += 1
                return

            # 6) Envanteri mevcut _ENV_LOCK altında sadece OKU (yazma yok)
            async with _ENV_LOCK:
                veri = _get_raw_data()
            envanter = veri.get("users", {}).get(str(discord_id), {}).get("inventory", {}) or {}

            # 7) Silah envanterde tam eşleşmeyle varsa sorun yok, çık
            if eslesen_envanter_silahi(silah, envanter, self.eslesme) is not None:
                self.sayaclar["atlanan_envanterde_var"] += 1
                return

            # 8) İHLAL (envanterde yok)
            # 8a) Aynı öldürme kaydı için tekrar süzgeci
            tekrar_anahtari = (str(killer_id), victim_raw, ts)
            if tekrar_anahtari in self._islenen_uyarilar:
                return
            self._islenen_uyarilar.add(tekrar_anahtari)
            if len(self._islenen_uyarilar) > 2000:
                self._islenen_uyarilar.clear()
                self._islenen_uyarilar.add(tekrar_anahtari)

            self.sayaclar["uyari"] += 1
            simdi = time.monotonic()

            # 8b) Oyuna :pm (yalnızca canli modda, aynı öldüren+silah için 120 sn'de bir, ASCII & <=100 karakter)
            if self.mod == "canli" and killer_name:
                pm_anahtari = (str(killer_id), silah_norm)
                son_pm = self._son_pm.get(pm_anahtari)
                if son_pm is None or (simdi - son_pm) >= PM_COOLDOWN_SN:
                    self._son_pm[pm_anahtari] = simdi
                    pm_metni = f":pm {killer_name} Envanterde olmayan silahla oldurme tespit edildi. Yetkiliye bildirildi."
                    if len(pm_metni) > 100:
                        pm_metni = pm_metni[:100].rstrip()
                    kuyruk = getattr(self.bot, "erlc_kuyruk", None) or varsayilan_kuyruk()
                    asyncio.create_task(kuyruk.ekle(pm_metni, oncelik=2))

            # 8c) Log kanalına embed hazırla
            baslik = "🚨 E.S.K İHLALİ • Envantersiz Silah Kullanımı"
            if self.mod == "deneme":
                baslik = f"[DENEME] {baslik}"

            pos = pos_info if isinstance(pos_info, dict) else {}
            x_val = pos.get("x", "-")
            z_val = pos.get("z", "-")
            postal = pos.get("postal", "-")
            street = pos.get("street", "-")
            konum_metni = f"X: `{x_val}` | Z: `{z_val}` • Posta: `{postal}` • {street}"
            try:
                ts_int = int(float(ts)) if ts else 0
            except (TypeError, ValueError):
                ts_int = 0
            zaman_metni = f"<t:{ts_int}:f>" if ts_int > 0 else datetime.now(TZ_TR).strftime("%Y-%m-%d %H:%M:%S")
            env_silah_str = self._envanter_silahlari_metni(envanter)

            embed = discord.Embed(
                title=baslik,
                description=f"**{killer_name}** envanterinde bulunmayan **`{silah}`** ile öldürme gerçekleştirdi.",
                color=discord.Color.dark_red() if self.mod == "canli" else discord.Color.orange(),
                timestamp=datetime.fromtimestamp(ts_int, tz=timezone.utc) if ts_int > 0 else datetime.now(TZ_TR),
            )
            embed.add_field(name="👤 Öldüren", value=f"**{killer_name}** (`{killer_id}`)\n<@{discord_id}>", inline=True)
            embed.add_field(name="🎯 Öldürülen", value=f"**{victim_name}**", inline=True)
            embed.add_field(name="🔫 Silah", value=f"`{silah}`", inline=True)
            embed.add_field(name="📍 Konum", value=konum_metni, inline=False)
            embed.add_field(name="🕒 Zaman", value=zaman_metni, inline=True)
            embed.add_field(name="🎒 Envanterindeki silahlar:", value=env_silah_str[:1024], inline=False)
            embed.set_footer(text=f"Piyade RP • E.S.K Silah Denetimi (Mod: {self.mod})")

            # 8d) Rol etiketi yalnızca canli modda ve aynı öldüren için 120 sn'de en fazla 1 kez
            icerik = None
            izinler = discord.AllowedMentions.none()
            if self.mod == "canli":
                son_ping = self._son_ping.get(str(killer_id))
                if son_ping is None or (simdi - son_ping) >= PING_COOLDOWN_SN:
                    self._son_ping[str(killer_id)] = simdi
                    icerik = f"<@&{ESK_YETKILI_ROL_ID}>"
                    izinler = discord.AllowedMentions(
                        roles=[discord.Object(id=ESK_YETKILI_ROL_ID)],
                        users=False,
                        everyone=False,
                    )

            # 8e) Kanalı bul ve gönder (bulunamazsa log.error yaz, çökme)
            kanal = self.bot.get_channel(ESK_LOG_KANAL_ID)
            if kanal is None:
                try:
                    kanal = await self.bot.fetch_channel(ESK_LOG_KANAL_ID)
                except Exception:
                    kanal = None

            if kanal is None:
                log.error("E.S.K log kanalı bulunamadı (ID: %s)", ESK_LOG_KANAL_ID)
                return

            await kanal.send(content=icerik, embed=embed, allowed_mentions=izinler)
        except Exception:
            log.exception("on_erlc_kill_log E.S.K denetiminde beklenmeyen hata")

    @app_commands.command(name="esk-mod", description="E.S.K silah kontrol modunu (deneme/canli) değiştirir.")
    @app_commands.describe(secim="Çalışma modu: deneme (sessiz) veya canli (pm + rol etiketi)")
    @app_commands.choices(
        secim=[
            app_commands.Choice(name="deneme", value="deneme"),
            app_commands.Choice(name="canli", value="canli"),
        ]
    )
    async def esk_mod(self, interaction: discord.Interaction, secim: app_commands.Choice[str]):
        """Yalnızca yetkili rolün E.S.K denetim modunu değiştirmesini sağlar."""
        try:
            if not _yetkili_mi(interaction.user):
                return await interaction.response.send_message(
                    "❌ Bu komutu kullanmak için yetkiniz bulunmuyor.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            yeni_mod = secim.value if isinstance(secim, app_commands.Choice) else str(secim)
            if yeni_mod not in ("deneme", "canli"):
                return await interaction.response.send_message(
                    "❌ Geçersiz mod seçimi. Yalnızca `deneme` veya `canli` seçilebilir.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            self.mod = yeni_mod
            kayit_ok = save_json_atomic(ESK_AYAR_FILE, {"mod": yeni_mod})
            ek = "" if kayit_ok else " ⚠️ (Diske yazılamadı, yalnızca bellekte güncellendi.)"
            await interaction.response.send_message(
                f"✅ E.S.K silah kontrol modu **`{yeni_mod}`** olarak ayarlandı.{ek}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            log.exception("/esk-mod komutu işlenirken beklenmeyen hata")
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ İşlem sırasında bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


async def setup(bot: commands.Bot):
    await bot.add_cog(SilahKontrol(bot))
