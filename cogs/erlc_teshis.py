# -*- coding: utf-8 -*-
"""
ER:LC canlı teşhis komutu (/erlc-teshis).
Gizli anahtar veya tam oyuncu adı göstermeden yalnızca yapı, sayaç ve kalıcılık bilgisi üretir.
"""

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from utils.erlc_komut import uyari_403_goruldu
from utils.erlc_limits import blok_kaydet, kalan_bekleme
from utils.erlc_router import KOMUTLAR

log = logging.getLogger("erlc.teshis")

TESHIS_YETKILI_ROL_ID = 1534712195709927605
TESHIS_BEKLEME_SN = 15.0
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
TZ_TR = timezone(timedelta(hours=3))


def _yetkili_mi(member: Any) -> bool:
    """Kullanıcının yalnızca izin verilen teşhis rolüne sahip olup olmadığını kontrol eder."""
    return any(r.id == TESHIS_YETKILI_ROL_ID for r in getattr(member, "roles", []))


def _maskele(ad: Any) -> str:
    """Oyuncu adını gizlilik için 'A***' biçiminde maskeler."""
    metin = str(ad or "").strip()
    if ":" in metin:
        metin = metin.split(":", 1)[0].strip()
    if not metin:
        return "?"
    return f"{metin[0]}***"


def _veri_kaliciligi_durumu(data_dir: str = DATA_DIR) -> Tuple[str, str, str]:
    """
    RAILWAY_VOLUME_MOUNT_PATH ortam değişkenine ve data/ gerçek yoluna göre
    veri kalıcılığı durumunu hesaplar.
    Dönüş: (durum_metni, gercek_data_yolu, volume_yolu_metni)
    """
    gercek_data = os.path.realpath(data_dir)
    vol_env = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    railway_ortami = bool(
        vol_env
        or os.environ.get("RAILWAY_ENVIRONMENT")
        or os.environ.get("RAILWAY_PROJECT_ID")
        or os.environ.get("RAILWAY_SERVICE_ID")
    )

    if vol_env:
        gercek_vol = os.path.realpath(vol_env)
        try:
            ortak = os.path.commonpath([gercek_data, gercek_vol])
            if ortak == gercek_vol:
                return ("KALICI", gercek_data, gercek_vol)
            return ("KALICI DEĞİL (her deploy'da sıfırlanabilir)", gercek_data, gercek_vol)
        except ValueError:
            return ("KALICI DEĞİL (her deploy'da sıfırlanabilir)", gercek_data, gercek_vol)

    if railway_ortami:
        return ("KALICI DEĞİL (her deploy'da sıfırlanabilir)", gercek_data, "Tanımlı değil")

    return ("BİLİNMİYOR", gercek_data, "Tanımlı değil")


class ErlcTeshis(commands.Cog):
    """ER:LC webhook, canlı API şeması, kalıcılık ve E.S.K sayaçlarını raporlayan cog."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._son_kullanim: Dict[int, float] = {}

    async def _canli_erlc_cek(self) -> Tuple[Optional[dict], str]:
        """
        ER:LC API'sinden tek bir GET isteğiyle Players ve KillLogs ham yapısını çeker.
        LiveRadar'ın mevcut oturumunu ve Server-Key başlığını kullanır.
        """
        api_key = os.environ.get("ERLC_API_KEY", "").strip("'\" \r\n\t")
        if not api_key:
            return (None, "ERLC_API_KEY tanımlı değil")

        bekle = kalan_bekleme()
        if bekle > 0:
            return (None, f"429 hız sınırı bloğu aktif ({round(bekle, 1)} sn kaldı)")

        base_url = os.environ.get("ERLC_BASE_URL", "https://api.erlc.gg/v2").rstrip("/")
        url = f"{base_url}/server?Players=true&KillLogs=true"
        headers = {"Server-Key": api_key}

        radar = self.bot.get_cog("LiveRadar")
        ozel_oturum = False
        session = None
        try:
            if radar is not None and hasattr(radar, "get_session"):
                session = await radar.get_session()
            else:
                session = aiohttp.ClientSession()
                ozel_oturum = True

            timeout = aiohttp.ClientTimeout(total=5)
            async with session.get(url, headers=headers, timeout=timeout) as resp:
                if resp.status == 200:
                    return (await resp.json(), "canlı API (200)")
                if resp.status == 429:
                    sure = blok_kaydet(resp.headers)
                    return (None, f"HTTP 429 (Retry-After: {sure} sn)")
                return (None, f"HTTP {resp.status}")
        except Exception as e:
            log.exception("/erlc-teshis canlı ER:LC sorgusu başarısız")
            return (None, f"İstek hatası: {type(e).__name__}")
        finally:
            if ozel_oturum and session is not None and not session.closed:
                await session.close()

    def _canli_veri_ozeti(self, ham_veri: Optional[dict], kaynak_notu: str) -> str:
        """ER:LC oyuncu ve öldürme kayıtlarının yalnızca yapı ve maskeli özetini üretir."""
        satirlar = [f"**Kaynak:** `{kaynak_notu}`"]

        if isinstance(ham_veri, dict):
            players = ham_veri.get("Players") if isinstance(ham_veri.get("Players"), list) else []
            kills = ham_veri.get("KillLogs") if isinstance(ham_veri.get("KillLogs"), list) else []

            # Oyuncu kayıt şeması
            if players and isinstance(players[0], dict):
                ornek_p = players[0]
                p_alanlar = sorted(str(k) for k in ornek_p.keys())
                loc = ornek_p.get("Location") if isinstance(ornek_p.get("Location"), dict) else {}
                loc_var = "evet" if ("LocationX" in loc and "LocationZ" in loc) else "hayır"
                team_var = "evet" if ("Team" in ornek_p or "team" in ornek_p) else "hayır"
                callsign_var = "evet" if ("Callsign" in ornek_p or "callsign" in ornek_p) else "hayır"
                satirlar.append(f"**Oyuncu sayısı:** `{len(players)}`")
                satirlar.append(f"**Oyuncu alanları:** `{', '.join(p_alanlar)}`")
                satirlar.append(f"**Alan kontrolü:** Team=`{team_var}` | Location(X/Z)=`{loc_var}` | Callsign=`{callsign_var}`")
                takim_ornekleri = [
                    f"{_maskele(p.get('Player'))}: `{p.get('Team', p.get('team', 'YOK'))}`"
                    for p in players[:5]
                    if isinstance(p, dict)
                ]
                if takim_ornekleri:
                    satirlar.append(f"**Örnek takımlar:** {', '.join(takim_ornekleri)}")
            else:
                satirlar.append("**Oyuncu alanları:** `Oyunda oyuncu yok (Players boş)`")

            # Oyuncu ad/ham metin -> takım haritası (son 3 öldürmede takım göstermek için)
            oyuncu_takim_haritasi: Dict[str, str] = {}
            for p in players:
                if isinstance(p, dict):
                    p_raw = str(p.get("Player") or "").strip()
                    p_takim = str(p.get("Team", p.get("team", "YOK")))
                    if p_raw:
                        oyuncu_takim_haritasi[p_raw] = p_takim
                        oyuncu_takim_haritasi[p_raw.split(":", 1)[0].strip()] = p_takim

            # Öldürme kayıt şeması
            if kills and isinstance(kills[0], dict):
                k_alanlar = sorted(str(x) for x in kills[0].keys())
                weapon_var = "evet" if ("Weapon" in kills[0] or "weapon" in kills[0]) else "hayır"
                satirlar.append(f"**KillLog alanları:** `{', '.join(k_alanlar)}` | Weapon=`{weapon_var}`")
                son3 = []
                for kayit in kills[-3:]:
                    if not isinstance(kayit, dict):
                        continue
                    k_raw = str(kayit.get("Killer") or "").strip()
                    k_ad_saf = k_raw.split(":", 1)[0].strip()
                    k_takim = oyuncu_takim_haritasi.get(k_raw) or oyuncu_takim_haritasi.get(k_ad_saf) or "Bilinmiyor"
                    k_mask = _maskele(k_raw)
                    v_mask = _maskele(kayit.get("Killed"))
                    silah = kayit.get("Weapon", kayit.get("weapon", "YOK"))
                    son3.append(f"`{k_mask}` (`{k_takim}`) -> `{v_mask}` | Silah: `{silah}`")
                if son3:
                    satirlar.append("**Son 3 öldürme:**\n" + "\n".join(f"• {s}" for s in son3))
            else:
                satirlar.append("**KillLog alanları:** `Kayıt yok (KillLogs boş)`")
        else:
            # Canlı istek başarısızsa LiveRadar önbellek yapısını raporla
            radar = self.bot.get_cog("LiveRadar")
            aktif = getattr(radar, "aktif_oyuncular", {}) if radar else {}
            if aktif:
                ilk = next(iter(aktif.values()))
                alanlar = sorted(ilk.keys()) if isinstance(ilk, dict) else []
                team_var = "evet" if (isinstance(ilk, dict) and bool(ilk.get("team") or ilk.get("Team"))) else "hayır"
                loc_var = "evet" if (isinstance(ilk, dict) and "x" in ilk and "z" in ilk) else "hayır"
                satirlar.append(f"**LiveRadar önbellek oyuncu sayısı:** `{len(aktif)}`")
                satirlar.append(f"**Önbellek alanları:** `{', '.join(alanlar)}` | Team=`{team_var}` | X/Z=`{loc_var}`")
            else:
                satirlar.append("*Canlı API alınamadı ve LiveRadar önbelleği boş.*")

        return "\n".join(satirlar)

    def _embedlere_bol(self, bolumler: List[Tuple[str, str]]) -> List[discord.Embed]:
        """Toplam metin 2000 karakteri aşarsa bölümleri birden fazla embed'e böler."""
        embedler: List[discord.Embed] = []
        mevcut = discord.Embed(
            title="🩺 ER:LC Sistem Teşhis Raporu",
            color=discord.Color.blurple(),
            timestamp=datetime.now(TZ_TR),
        )
        toplam_uzunluk = len(mevcut.title or "")

        for baslik, deger in bolumler:
            kesik_deger = (deger or "—")[:1020]
            ek_uzunluk = len(baslik) + len(kesik_deger)
            if mevcut.fields and (toplam_uzunluk + ek_uzunluk > 1900):
                embedler.append(mevcut)
                mevcut = discord.Embed(
                    title="🩺 ER:LC Sistem Teşhis Raporu (Devam)",
                    color=discord.Color.blurple(),
                    timestamp=datetime.now(TZ_TR),
                )
                toplam_uzunluk = len(mevcut.title or "")
            mevcut.add_field(name=baslik, value=kesik_deger, inline=False)
            toplam_uzunluk += ek_uzunluk

        embedler.append(mevcut)
        return embedler

    @app_commands.command(name="erlc-teshis", description="ER:LC webhook, canlı API alanları, kuyruk ve E.S.K teşhisini gösterir.")
    async def erlc_teshis(self, interaction: discord.Interaction):
        """Sadece yetkili role açık, 15 sn beklemeli ve ephemeral teşhis raporu."""
        try:
            if not _yetkili_mi(interaction.user):
                return await interaction.response.send_message(
                    "❌ Bu komutu kullanmak için yetkiniz bulunmuyor.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            uid = interaction.user.id
            simdi = time.monotonic()
            son = self._son_kullanim.get(uid)
            if son is not None and (simdi - son) < TESHIS_BEKLEME_SN:
                kalan = int(TESHIS_BEKLEME_SN - (simdi - son)) + 1
                return await interaction.response.send_message(
                    f"⏳ Bu komutu tekrar kullanmak için **{kalan} saniye** beklemelisiniz.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            self._son_kullanim[uid] = simdi

            await interaction.response.defer(ephemeral=True)

            # 1) Webhook sayaçları (cogs/erlc_komutlar.py)
            komut_cog = self.bot.get_cog("ErlcKomutlar")
            if komut_cog is not None:
                son_ts = getattr(komut_cog, "son_webhook_ts", None)
                son_ts_str = f"<t:{int(son_ts)}:R>" if son_ts else "Henüz yok"
                wh_sayi = getattr(komut_cog, "webhook_sayisi", 0)
                son_kmt = getattr(komut_cog, "son_komut", None) or "—"
                wh_metin = (
                    f"**Son paket zamanı:** {son_ts_str}\n"
                    f"**Toplam paket:** `{wh_sayi}`\n"
                    f"**Son komut adı:** `{son_kmt}`"
                )
            else:
                wh_metin = "ErlcKomutlar cog'u yüklü değil."

            # 2) ER:LC canlı veri (tek istek + önbellek yedeği)
            ham_veri, kaynak_notu = await self._canli_erlc_cek()
            canli_metin = self._canli_veri_ozeti(ham_veri, kaynak_notu)

            # 3) Veri kalıcılığı
            kalicilik, data_yolu, vol_yolu = _veri_kaliciligi_durumu()
            kalicilik_metin = (
                f"**Durum:** `{kalicilik}`\n"
                f"**RAILWAY_VOLUME_MOUNT_PATH:** `{vol_yolu}`\n"
                f"**data/ gerçek yolu:** `{data_yolu}`"
            )

            # 4) Komut kuyruğu
            kuyruk = getattr(self.bot, "erlc_kuyruk", None)
            if kuyruk is not None:
                bekleyen = kuyruk.kuyruk.qsize()
                son_hata = getattr(kuyruk, "son_hata", None) or "Yok"
            else:
                bekleyen = "Başlatılmamış"
                son_hata = "—"
            kuyruk_metin = (
                f"**Bekleyen:** `{bekleyen}`\n"
                f"**Son hata:** `{str(son_hata)[:180]}`\n"
                f"**403 görüldü mü:** `{'Evet' if uyari_403_goruldu() else 'Hayır'}`"
            )

            # 5) Kayıtlı ";" komutları
            kayitli_komutlar = sorted(KOMUTLAR.keys())
            komutlar_metin = ", ".join(f"`;{k}`" for k in kayitli_komutlar) if kayitli_komutlar else "Yok"

            # 6) Silah kontrolü (E.S.K)
            silah_cog = self.bot.get_cog("SilahKontrol")
            if silah_cog is not None:
                s = getattr(silah_cog, "sayaclar", {})
                kat_sayi = len(getattr(silah_cog, "katalog_norm", set()) or set())
                esl_sayi = len(getattr(silah_cog, "eslesme", {}) or {})
                silah_metin = (
                    f"**Mod:** `{getattr(silah_cog, 'mod', '?')}` | "
                    f"**Katalog:** `{kat_sayi}` | **Eşleşme:** `{esl_sayi}`\n"
                    f"**İşlenen:** `{s.get('islenen', 0)}` | **Uyarı:** `{s.get('uyari', 0)}`\n"
                    f"**Atlanan (katalog):** `{s.get('atlanan_katalog', 0)}` | "
                    f"**Atlanan (takım):** `{s.get('atlanan_takim', 0)}`\n"
                    f"**Atlanan (kayıtsız):** `{s.get('atlanan_kayitsiz', 0)}` | "
                    f"**Atlanan (envanterde var):** `{s.get('atlanan_envanterde_var', 0)}`"
                )
            else:
                silah_metin = "SilahKontrol cog'u yüklü değil."

            bolumler = [
                ("1️⃣ Webhook", wh_metin),
                ("2️⃣ ER:LC Canlı Veri", canli_metin),
                ("3️⃣ Veri Kalıcılığı", kalicilik_metin),
                ("4️⃣ Komut Kuyruğu", kuyruk_metin),
                ("5️⃣ Kayıtlı ';' Komutları", komutlar_metin),
                ("6️⃣ Silah Kontrolü (E.S.K)", silah_metin),
            ]

            embedler = self._embedlere_bol(bolumler)
            for embed in embedler:
                await interaction.followup.send(
                    embed=embed,
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except Exception:
            log.exception("/erlc-teshis komutu işlenirken beklenmeyen hata")
            if interaction.response.is_done():
                await interaction.followup.send(
                    "❌ Teşhis raporu hazırlanırken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await interaction.response.send_message(
                    "❌ Teşhis raporu hazırlanırken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


async def setup(bot: commands.Bot):
    await bot.add_cog(ErlcTeshis(bot))
