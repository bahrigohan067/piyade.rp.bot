# -*- coding: utf-8 -*-
"""
Yetkili kayıt düzenleme komutu (/kayıt-düzenle).
cogs/registration.py içindeki mevcut veri katmanı, kilit, doğrulayıcı ve
dosya güncelleme fonksiyonlarını doğrudan import ederek kullanır.
Roblox alanları (roblox_id, roblox_ad, roblox_gorunen_ad, roblox_avatar,
roblox_index) hiçbir zaman değiştirilmez.
"""

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.registration import (
    _cinsiyet_normalize,
    _kaydet,
    _kilit,
    _nick_olustur,
    _veri,
    dosya_guncelle,
    karakter_adi_kaydet,
    karakter_adi_kullanildi_mi,
    kayit_al,
)

log = logging.getLogger("kayit.duzenle")

# ── SABİTLER ──
YETKILI_ROL_ID = 1534712195709927605
MIN_YAS = 18
MAX_YAS = 120
GECMIS_LIMIT = 20
GECERLI_CINSIYETLER = ("Erkek", "Kız")
TZ_TR = timezone(timedelta(hours=3))


def _yetkili_mi(member: Any) -> bool:
    """Kullanıcının yalnızca izin verilen kayıt düzenleme rolüne sahip olup olmadığını kontrol eder."""
    return any(r.id == YETKILI_ROL_ID for r in getattr(member, "roles", []))


def _bosluk_temizle(metin: Any) -> str:
    """Birden fazla boşluğu tek boşluğa indirip baş/son boşlukları siler."""
    return re.sub(r"\s+", " ", str(metin or "")).strip()


class KayitDuzenleModal(discord.ui.Modal, title="Kayıt Düzenle"):
    """Mevcut kayıt değerleriyle önceden dolu 4 alanlı düzenleme modalı."""

    def __init__(self, cog: "KayitDuzenle", uye: discord.Member, mevcut: dict):
        super().__init__(timeout=300)
        self.cog = cog
        self.uye = uye
        # Eşzamanlı açılan iki modalın dokunmadığı alanları birbirinin üstüne yazmaması için açılış anı
        self.baslangic = {
            "gercek_ad": _bosluk_temizle(mevcut.get("gercek_ad", "")),
            "karakter_ad": _bosluk_temizle(mevcut.get("karakter_ad", "")),
            "karakter_yas": str(mevcut.get("karakter_yas", "")).strip(),
            "cinsiyet": str(mevcut.get("cinsiyet", "")).strip(),
        }

        self.gercek_ad = discord.ui.TextInput(
            label="Gerçek ad",
            default=str(mevcut.get("gercek_ad", ""))[:50],
            max_length=50,
        )
        self.karakter_ad = discord.ui.TextInput(
            label="Karakter adı soyadı",
            default=str(mevcut.get("karakter_ad", ""))[:50],
            max_length=50,
        )
        self.karakter_yas = discord.ui.TextInput(
            label="Karakter yaşı (18+)",
            default=str(mevcut.get("karakter_yas", ""))[:3],
            max_length=3,
        )
        self.cinsiyet = discord.ui.TextInput(
            label="Cinsiyet (Erkek / Kız)",
            default=str(mevcut.get("cinsiyet", ""))[:10],
            max_length=10,
        )
        for g in (self.gercek_ad, self.karakter_ad, self.karakter_yas, self.cinsiyet):
            self.add_item(g)

    async def on_submit(self, it: discord.Interaction):
        try:
            await self.cog.uygula(it, self.uye, self)
        except Exception:
            log.exception("KayitDuzenleModal on_submit sırasında beklenmeyen hata")
            if it.response.is_done():
                await it.followup.send(
                    "❌ Kayıt düzenlenirken beklenmeyen bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await it.response.send_message(
                    "❌ Kayıt düzenlenirken beklenmeyen bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )


class KayitDuzenle(commands.Cog):
    """Tamamlanmış üye kayıtlarını (Roblox alanları hariç) düzenleyen cog."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="kayıt-düzenle", description="Kayıtlı bir üyenin kayıt bilgilerini düzenler.")
    @app_commands.describe(kisi="Kayıt bilgileri düzenlenecek Discord üyesi")
    async def kayit_duzenle(self, interaction: discord.Interaction, kisi: discord.Member):
        """Yetkili rol kontrolü ve mevcut kayıt kontrolü yaptıktan sonra düzenleme modalını açar."""
        try:
            # 1. yetki kontrolü (komut başında)
            if not _yetkili_mi(interaction.user):
                return await interaction.response.send_message(
                    "❌ Bu komutu kullanmak için yetkiniz bulunmuyor.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            kayit = kayit_al(kisi.id)
            if not kayit or kayit.get("asama") != "tamamlandi":
                return await interaction.response.send_message(
                    "❌ Kayıt bulunamadı.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            karakter = kayit.get("karakter") if isinstance(kayit.get("karakter"), dict) else {}
            mevcut = {
                "gercek_ad": str(kayit.get("gercek_ad") or ""),
                "karakter_ad": str(karakter.get("ad") or ""),
                "karakter_yas": str(karakter.get("yas") if karakter.get("yas") is not None else ""),
                "cinsiyet": str(kayit.get("cinsiyet") or ""),
            }
            await interaction.response.send_modal(KayitDuzenleModal(self, kisi, mevcut))
        except Exception:
            log.exception("/kayıt-düzenle komutu işlenirken beklenmeyen hata")
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ Komut çalıştırılırken bir hata oluştu.",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    async def _denetim_logu_gonder(
        self,
        client: Any,
        yetkili_id: int,
        uye_id: int,
        degisen: Dict[str, List[Any]],
        yeni_nick: str,
    ):
        """
        KAYIT_LOG_KANAL_ID ortam değişkeni tanımlıysa denetim embed'i gönderir.
        Tanımlı değilse cogs/registration.py:21 genel duyuru kanalı olduğu için
        log atlanır ve log.warning yazılır.
        """
        ham_kanal_id = os.environ.get("KAYIT_LOG_KANAL_ID", "").strip()
        if not (ham_kanal_id and ham_kanal_id.isdigit()):
            log.warning(
                "KAYIT_LOG_KANAL_ID ortam değişkeni tanımlı değil; kayıt düzenleme denetim logu atlandı "
                "(registration.py:21 kanalı genel üye duyuru kanalı olduğu için kullanılmadı)."
            )
            return

        kanal_id = int(ham_kanal_id)
        try:
            kanal = client.get_channel(kanal_id)
            if kanal is None:
                try:
                    kanal = await client.fetch_channel(kanal_id)
                except Exception:
                    kanal = None
            if kanal is None:
                log.warning("KAYIT_LOG_KANAL_ID (%s) kanalı bulunamadı; denetim logu atlandı.", kanal_id)
                return

            fark_satirlari = [f"• **{alan}:** `{eski}` -> `{yeni}`" for alan, (eski, yeni) in degisen.items()]
            embed = discord.Embed(
                title="📝 Kayıt Düzenlendi",
                description="\n".join(fark_satirlari),
                color=discord.Color.blurple(),
                timestamp=datetime.now(TZ_TR),
            )
            embed.add_field(name="Yetkili", value=f"<@{yetkili_id}> (`{yetkili_id}`)", inline=True)
            embed.add_field(name="Düzenlenen Üye", value=f"<@{uye_id}> (`{uye_id}`)", inline=True)
            embed.add_field(name="Güncel Takma Ad", value=f"`{yeni_nick}`", inline=False)
            embed.set_footer(text="Piyade RP • Kayıt Denetim Logu")

            await kanal.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("Kayıt düzenleme denetim logu gönderilemedi")

    async def uygula(self, it: discord.Interaction, uye: discord.Member, modal: KayitDuzenleModal):
        """Modal gönderimini _kilit(uid) altında doğrular, atomik kaydeder ve dış güncellemeleri yapar."""
        # 2. yetki kontrolü (on_submit başında)
        if not _yetkili_mi(it.user):
            return await it.response.send_message(
                "❌ Bu işlemi yapmak için yetkiniz bulunmuyor.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        await it.response.defer(ephemeral=True)

        uid = int(uye.id)
        hata_mesaji: Optional[str] = None
        degisiklik_yok = False
        degisen: Dict[str, List[Any]] = {}
        yeni_nick = ""
        guncel_kayit: Optional[dict] = None

        baslangic = getattr(modal, "baslangic", None)

        async with _kilit(uid):
            veri = _veri()
            kayit = kayit_al(uid)
            if not kayit or kayit.get("asama") != "tamamlandi":
                hata_mesaji = "Kayıt bulunamadı."
            else:
                # 1) Doğrulama (boş alan yok, 18 <= yas <= 120, _cinsiyet_normalize -> Erkek/Kız)
                girilen_gercek_ad = _bosluk_temizle(modal.gercek_ad.value)
                girilen_karakter_ad = _bosluk_temizle(modal.karakter_ad.value)
                girilen_yas_str = str(modal.karakter_yas.value or "").strip()
                girilen_cinsiyet_ham = str(modal.cinsiyet.value or "").strip()

                if not (girilen_gercek_ad and girilen_karakter_ad and girilen_yas_str and girilen_cinsiyet_ham):
                    hata_mesaji = "Hiçbir alan boş bırakılamaz."
                elif not (girilen_yas_str.isascii() and girilen_yas_str.isdigit()) or not (
                    MIN_YAS <= int(girilen_yas_str) <= MAX_YAS
                ):
                    hata_mesaji = f"Karakter yaşı {MIN_YAS} ile {MAX_YAS} arasında geçerli bir sayı olmalıdır."
                else:
                    girilen_yas = int(girilen_yas_str)
                    girilen_cinsiyet = _cinsiyet_normalize(girilen_cinsiyet_ham)
                    if girilen_cinsiyet not in GECERLI_CINSIYETLER:
                        hata_mesaji = "Cinsiyet geçersiz. Yalnızca Erkek veya Kız girebilirsiniz."
                    else:
                        eski_gercek_ad = str(kayit.get("gercek_ad") or "")
                        karakter = kayit.get("karakter") if isinstance(kayit.get("karakter"), dict) else {}
                        eski_karakter_ad = str(karakter.get("ad") or "")
                        eski_yas = karakter.get("yas")
                        eski_yas_int = int(eski_yas) if str(eski_yas).isdigit() else eski_yas
                        eski_cinsiyet = str(kayit.get("cinsiyet") or "")

                        # Eşzamanlı düzenlemelerde yetkilinin dokunmadığı alanı mevcut güncel değerde koru
                        if isinstance(baslangic, dict):
                            hedef_gercek_ad = (
                                girilen_gercek_ad if girilen_gercek_ad != baslangic.get("gercek_ad") else eski_gercek_ad
                            )
                            hedef_karakter_ad = (
                                girilen_karakter_ad
                                if girilen_karakter_ad != baslangic.get("karakter_ad")
                                else eski_karakter_ad
                            )
                            hedef_yas = (
                                girilen_yas if girilen_yas_str != baslangic.get("karakter_yas") else eski_yas_int
                            )
                            hedef_cinsiyet = (
                                girilen_cinsiyet
                                if girilen_cinsiyet != _cinsiyet_normalize(baslangic.get("cinsiyet", ""))
                                else eski_cinsiyet
                            )
                        else:
                            hedef_gercek_ad = girilen_gercek_ad
                            hedef_karakter_ad = girilen_karakter_ad
                            hedef_yas = girilen_yas
                            hedef_cinsiyet = girilen_cinsiyet

                        if hedef_gercek_ad != eski_gercek_ad:
                            degisen["gercek_ad"] = [eski_gercek_ad, hedef_gercek_ad]
                        if hedef_karakter_ad != eski_karakter_ad:
                            degisen["karakter.ad"] = [eski_karakter_ad, hedef_karakter_ad]
                        if hedef_yas != eski_yas_int:
                            degisen["karakter.yas"] = [eski_yas, hedef_yas]
                        if hedef_cinsiyet != eski_cinsiyet:
                            degisen["cinsiyet"] = [eski_cinsiyet, hedef_cinsiyet]

                        # 2) Hiçbir alan değişmediyse yazma yapma
                        if not degisen:
                            degisiklik_yok = True
                        else:
                            # 3) Karakter adı değiştiyse benzersizlik ve indeks güncellemesi
                            if "karakter.ad" in degisen:
                                kullanildi, aciklama = karakter_adi_kullanildi_mi(
                                    getattr(uye, "guild", None), hedef_karakter_ad, haric_uid=uid
                                )
                                if kullanildi:
                                    hata_mesaji = f"Karakter adı kullanılamaz: {aciklama or 'Başkasına ait.'}"

                            if hata_mesaji is None:
                                if "karakter.ad" in degisen:
                                    kk = veri.setdefault("kullanilan_karakterler", {})
                                    eski_anahtar = _bosluk_temizle(eski_karakter_ad).lower()
                                    yeni_anahtar = hedef_karakter_ad.lower()
                                    if eski_anahtar and eski_anahtar != yeni_anahtar:
                                        mevcut_sahip = kk.get(eski_anahtar)
                                        if isinstance(mevcut_sahip, dict) and str(mevcut_sahip.get("uid")) == str(uid):
                                            kk.pop(eski_anahtar, None)
                                    karakter_adi_kaydet(hedef_karakter_ad, uid)

                                # 4) Alanları güncelle (Roblox alanlarına ASLA dokunma)
                                kayit["gercek_ad"] = hedef_gercek_ad
                                kayit.setdefault("karakter", {})
                                kayit["karakter"]["ad"] = hedef_karakter_ad
                                kayit["karakter"]["yas"] = hedef_yas
                                kayit["cinsiyet"] = hedef_cinsiyet

                                roblox_ad = str(kayit.get("roblox_ad") or "")
                                yeni_nick = _nick_olustur(hedef_karakter_ad, roblox_ad)
                                kayit.setdefault("final", {})
                                kayit["final"]["nick"] = yeni_nick

                                # 5) Düzenleme geçmişine ekle (en fazla son 20 kayıt)
                                gecmis = kayit.get("duzenleme_gecmisi")
                                if not isinstance(gecmis, list):
                                    gecmis = []
                                gecmis.append(
                                    {
                                        "tarih": datetime.now(timezone.utc).isoformat(),
                                        "yetkili_id": it.user.id,
                                        "degisen": degisen,
                                    }
                                )
                                kayit["duzenleme_gecmisi"] = gecmis[-GECMIS_LIMIT:]

                                # 6) Kilit içinde tek kayıt
                                await _kaydet()
                                guncel_kayit = kayit

        if hata_mesaji is not None:
            return await it.followup.send(
                f"❌ {hata_mesaji}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        if degisiklik_yok or guncel_kayit is None:
            return await it.followup.send(
                "ℹ️ Değişiklik yok.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        # 7) Kilit DIŞINDA: Discord takma adını güncelle (hata olursa kaydı geri ALMA)
        nick_uyari = ""
        try:
            await uye.edit(nick=yeni_nick, reason=f"Kayıt düzenleme (Yetkili ID: {it.user.id})")
        except (discord.Forbidden, discord.HTTPException) as e:
            log.warning("Takma ad Discord'da değiştirilemedi (uid=%s): %s", uid, e)
            nick_uyari = "\n⚠️ Takma ad Discord'da değiştirilemedi (rol hiyerarşisi)."

        # 8) Canlı üye dosyası mesajını güncelle
        try:
            await dosya_guncelle(it.client, guncel_kayit)
        except Exception:
            log.exception("dosya_guncelle sırasında hata (uid=%s)", uid)

        # 9) Denetim logu (KAYIT_LOG_KANAL_ID ortam değişkeni)
        await self._denetim_logu_gonder(it.client, it.user.id, uid, degisen, yeni_nick)

        # 10) Yetkiliye ephemeral özet
        farklar = "\n".join(f"• **{alan}:** `{eski}` -> `{yeni}`" for alan, (eski, yeni) in degisen.items())
        await it.followup.send(
            f"✅ <@{uid}> kaydı güncellendi.\n{farklar}\n• **Takma Ad:** `{yeni_nick}`{nick_uyari}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(KayitDuzenle(bot))
