import discord
from discord.ext import commands, tasks
import aiohttp
import asyncio
import os
import json
import time
from datetime import datetime, timezone, timedelta
from utils.storage import load_json, save_json_atomic
from utils.erlc_limits import kalan_bekleme, blok_kaydet

RADAR_KANAL_ID = 1553721461389266974
RDM_LOG_KANAL_ID = 1554099605837185044
ESK_LOG_KANAL_ID = 1557045447808520393
ESK_ESKI_BLOK_AKTIF = False

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
BOLGELER_FILE = os.path.join(DATA_DIR, "bolgeler.json")
KILLER_FILE = os.path.join(DATA_DIR, "gunluk_killer.json")
DASHBOARD_FILE = os.path.join(DATA_DIR, "radar_dashboard.json")
KAYIT_FILE = os.path.join(DATA_DIR, "kayit_data.json")
ENVANTER_FILE = os.path.join(DATA_DIR, "envanter_verileri.json")

def roblox_to_discord(roblox_id: str, roblox_name: str = "") -> int | None:
    """Roblox ID veya kullanıcı adından Discord ID'sini bulur."""
    kayit_data = load_json(KAYIT_FILE, {})
    roblox_idx = kayit_data.get("roblox_index", {})
    if str(roblox_id) in roblox_idx:
        try:
            return int(roblox_idx[str(roblox_id)])
        except (ValueError, TypeError):
            pass
    for uid_str, user_data in kayit_data.get("kullanicilar", {}).items():
        if str(user_data.get("roblox_id")) == str(roblox_id):
            try:
                return int(uid_str)
            except (ValueError, TypeError):
                pass
        if roblox_name and str(user_data.get("roblox_ad", "")).lower() == roblox_name.lower():
            try:
                return int(uid_str)
            except (ValueError, TypeError):
                pass
    return None

# Dosya okunamasa bile Safezone kontrolünün asla aksamaması için yedek tanımlar (4 Köşe Poligon)
TANIMLI_BOLGELER = {
    "gun_shop": {
        "name": "Gunshop Etkileşimli Bölge (Safezone)",
        "postal_codes": ["227"],
        "points": [
            {"x": 1095.33, "z": 3411.18},
            {"x": 1118.24, "z": 3408.05},
            {"x": 1129.06, "z": 3388.36},
            {"x": 1110.77, "z": 3395.14}
        ]
    },
    "police_department": {
        "name": "Polis Departmanı (Safezone)",
        "postal_codes": ["310", "316", "317"],
        "points": [
            {"x": 2946.46, "z": 3474.49},
            {"x": 2945.49, "z": 3559.07},
            {"x": 2809.82, "z": 3562.42},
            {"x": 2811.28, "z": 3473.87}
        ]
    },
    "fire_department": {
        "name": "Fire Departman (Safezone)",
        "postal_codes": ["228", "229"],
        "points": [
            {"x": 1358.66, "z": 3370.96},
            {"x": 1284.1, "z": 3306.45},
            {"x": 1207.34, "z": 3440.44},
            {"x": 1317.57, "z": 3459.93}
        ]
    },
    "city_spawn": {
        "name": "City Spawn (Safezone)",
        "postal_codes": ["210", "211"],
        "points": [
            {"x": 1465.45, "z": 3935.5},
            {"x": 1616.43, "z": 3933.91},
            {"x": 1615.94, "z": 3845.71},
            {"x": 1464.1, "z": 3843.23}
        ]
    },
    "fire_department_2": {
        "name": "Fire Departman 2 (Safezone)",
        "postal_codes": ["228"],
        "points": [
            {"x": 1281.5, "z": 3631.9},
            {"x": 1281.3, "z": 3482.4},
            {"x": 1215.2, "z": 3480.2},
            {"x": 1213.8, "z": 3634.0}
        ]
    },
    "hastane": {
        "name": "Hastane (Safezone)",
        "postal_codes": ["322"],
        "points": [
            {"x": 2612.0, "z": 3261.6},
            {"x": 2786.2, "z": 3261.7},
            {"x": 2787.4, "z": 3356.6},
            {"x": 2609.5, "z": 3357.0}
        ]
    },
    "hapishane": {
        "name": "Hapishane (Safezone)",
        "postal_codes": ["301"],
        "points": [
            {"x": 3477.3, "z": 2907.1},
            {"x": 3558.3, "z": 2841.9},
            {"x": 3483.6, "z": 2751.3},
            {"x": 3402.4, "z": 2818.4}
        ]
    },
    "campton_spawn": {
        "name": "Campton Spawn (Safezone)",
        "postal_codes": ["1102"],
        "points": [
            {"x": 4065.5, "z": 1377.0},
            {"x": 4065.6, "z": 1434.7},
            {"x": 3927.5, "z": 1434.6},
            {"x": 3926.2, "z": 1371.8}
        ]
    },
    "gun_shop_campton": {
        "name": "Gunshop Campton (Safezone)",
        "postal_codes": ["1105"],
        "points": [
            {"x": 3958.9, "z": 1288.1},
            {"x": 3960.5, "z": 1269.6},
            {"x": 3934.7, "z": 1269.6},
            {"x": 3933.7, "z": 1288.4}
        ]
    },
    "sheriff_department": {
        "name": "Sheriff Departmanı (Safezone)",
        "postal_codes": ["1101"],
        "points": [
            {"x": 3643.6, "z": 1331.5},
            {"x": 3643.2, "z": 1472.1},
            {"x": 3506.5, "z": 1473.3},
            {"x": 3507.5, "z": 1331.0}
        ]
    },
    "tool_shop": {
        "name": "ToolShop (Safezone)",
        "postal_codes": ["218", "317"],
        "points": [
            {"x": 2748.4, "z": 3750.4},
            {"x": 2746.2, "z": 3713.5},
            {"x": 2803.0, "z": 3713.6},
            {"x": 2802.9, "z": 3750.8}
        ]
    }
}

def point_in_polygon(x: float, z: float, polygon: list) -> bool:
    """
    Ray-Casting Algoritması:
    (x, z) koordinatının verilen 4 noktalı çokgen (safezone sınırları) içinde
    olup olmadığını milimetrik kesinlikle hesaplar.
    """
    if not polygon or len(polygon) < 3:
        return False

    pts = []
    for p in polygon:
        if isinstance(p, dict):
            pts.append((float(p["x"]), float(p["z"])))
        elif isinstance(p, (list, tuple)):
            pts.append((float(p[0]), float(p[1])))

    n = len(pts)
    inside = False
    p1x, p1z = pts[0]
    for i in range(n + 1):
        p2x, p2z = pts[i % n]
        if min(p1z, p2z) < z <= max(p1z, p2z):
            if x <= max(p1x, p2x):
                if p1z != p2z:
                    xinters = (z - p1z) * (p2x - p1x) / (p2z - p1z) + p1x
                if p1x == p2x or x <= xinters:
                    inside = not inside
        p1x, p1z = p2x, p2z
    return inside

def bolge_kontrol(x, z, postal, bolgeler):
    """
    Oyuncunun (x, z) koordinatlarının tam olarak hangi Safezone poligonu içinde olduğunu belirler.
    NOT: Posta kodları yüzlerce metrelik geniş sokakları kapsadığı için Safezone tespitinde
    kullanılmaz; yalnızca poligon (X, Z) koordinat kontrolü esastır.
    """
    if not isinstance(x, (int, float)) or not isinstance(z, (int, float)):
        return None

    for b_id, b_info in bolgeler.items():
        # 1. Kesin Poligon Kontrolü (4 Köşe Noktası)
        points = b_info.get("points")
        if points and len(points) >= 3:
            if point_in_polygon(float(x), float(z), points):
                return b_info.get("name", b_id)
            continue

        # 2. Yedek: Sadece points yoksa katı bounds kontrolü (tampon payı olmadan)
        bounds = b_info.get("bounds")
        if bounds:
            min_x = bounds.get("min_x")
            max_x = bounds.get("max_x")
            min_z = bounds.get("min_z")
            max_z = bounds.get("max_z")
            if min_x is not None and max_x is not None and min_z is not None and max_z is not None:
                if min_x <= x <= max_x and min_z <= z <= max_z:
                    return b_info.get("name", b_id)

    return None

class LiveRadar(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.session = None  # Kalıcı ClientSession (Socket sızıntılarını önler)
        self.son_konumlar = {}  # Katil takibi ve son bilinen konumlar
        self.aktif_oyuncular = {}  # Anlık çevrimiçi oyuncular ve konumları
        self.current_players_count = 0  # Güncel oyuncu sayısı
        self.last_radar_state = None  # Dirty-checking için son durum önbelleği

        # Kalıcı dashboard mesaj kimliği
        dashboard_data = load_json(DASHBOARD_FILE, {})
        self.dashboard_msg_id = dashboard_data.get("message_id")

        # İşlenen kill logları
        kill_data = load_json(KILLER_FILE, {"islenen_killer": [], "gunluk_safezone_ihlalleri": {}})
        self.islenen_killer = set(kill_data.get("islenen_killer", []))
        self._son_taze_cekimi = 0.0
        self.aktif_guncelleme_ts = 0.0

        # 1. Arkaplan anlık konum döngüsü (3 saniye: Panellerin anında yanıt vermesi için)
        self.arkaplan_konum_loop.start()
        # 2. Discord gösterge döngüsü (15 saniye: KULLANICI TALEBİYLE SÜRESİ KESİNLİKLE AYNI KALIR)
        self.discord_dashboard_loop.start()

    def cog_unload(self):
        self.arkaplan_konum_loop.cancel()
        self.discord_dashboard_loop.cancel()
        if self.session and not self.session.closed:
            self.bot.loop.create_task(self.session.close())

    async def get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        return self.session

    def olustur_dashboard_embed(self, aktif_oyuncular: dict, total_count: any, bolgeler: dict) -> discord.Embed:
        tz_tr = timezone(timedelta(hours=3))
        now_tr = datetime.now(tz_tr)
        zaman_str = now_tr.strftime("%H:%M:%S")
        ts_unix = int(now_tr.timestamp())

        oyuncu_sayisi = len(aktif_oyuncular)
        renk = discord.Color.green() if oyuncu_sayisi > 0 else discord.Color.dark_theme()

        embed = discord.Embed(
            title="📡 PİYADE RP • CANLI OYUNCU RADARI & TERMİNALİ",
            color=renk,
            timestamp=now_tr
        )

        embed.description = (
            f"**👥 Çevrimiçi Oyuncular:** `{oyuncu_sayisi}` / `{total_count}`\n"
            f"**⏱️ Son Tarama:** `{zaman_str}` (<t:{ts_unix}:R>)\n"
            f"**🛡️ Safezone Koruması:** `Aktif (Otomatik İhlal Tespiti)`\n"
            "──────────────────────────────────────────"
        )

        if not aktif_oyuncular:
            embed.add_field(
                name="🔍 Şehir Durumu",
                value="*Şu anda ER:LC sunucusunda aktif oyuncu bulunmamaktadır.*",
                inline=False
            )
        else:
            # Oyuncuları listele (Görsel ve düzenli gruplama)
            # En fazla 24 oyuncuyu ayrı alan veya bloklar halinde göster
            oyuncu_listesi = list(aktif_oyuncular.items())
            
            # Sayfa aşımını önlemek için bloklar halinde ekle
            chunk_size = 6
            for i in range(0, len(oyuncu_listesi), chunk_size):
                chunk = oyuncu_listesi[i:i + chunk_size]
                satirlar = []
                for isim, loc in chunk:
                    bolge = bolge_kontrol(loc["x"], loc["z"], loc["postal"], bolgeler)
                    bolge_metin = f"🛡️ **{bolge}**" if bolge else f"🛣️ {loc['street']} (No: {loc['building']})"
                    satir = (
                        f"🟢 **{isim}** [Posta: `{loc['postal']}`]\n"
                        f"└ 📍 `X: {loc['x']} | Z: {loc['z']}` • {bolge_metin}"
                    )
                    satirlar.append(satir)
                
                embed.add_field(
                    name=f"📋 Oyuncular ({i + 1} - {min(i + chunk_size, len(oyuncu_listesi))})",
                    value="\n\n".join(satirlar),
                    inline=False
                )

        embed.set_footer(text="Piyade RP Canlı Radar • Tek Panel Dashboard Modu")
        return embed

    @tasks.loop(seconds=3)
    async def arkaplan_konum_loop(self):
        """
        ER:LC API'sinden oyuncu konumlarını arkaplanda anlık (her 3 saniyede bir) çeker.
        Panellerin (ATM, Silahçı vb.) beklemeden anında yanıt vermesini sağlar.
        """
        if not self.bot.is_ready():
            return

        api_key = os.getenv("ERLC_API_KEY")
        if not api_key:
            return
        if kalan_bekleme() > 0:
            return

        # 1. ER:LC API Verisini Çek
        try:
            session = await self.get_session()
            headers = {'Server-Key': api_key}
            async with session.get('https://api.erlc.gg/v2/server?Players=true&KillLogs=true', headers=headers, timeout=5) as resp:
                if resp.status == 429:
                    sn = blok_kaydet(resp.headers)
                    print(f"[RADAR] ER:LC API 429 Rate Limit. {sn}s bekleniyor...", flush=True)
                    return
                elif resp.status != 200:
                    return

                data = await resp.json()
                players = data.get("Players", [])
                kill_logs = data.get("KillLogs", [])
                self.current_players_count = data.get("CurrentPlayers", len(players))
        except Exception:
            return

        # 2. Oyuncu Konumlarını Ayrıştır ve Hafızayı Güncelle
        yeni_aktif = {}
        for p in players:
            player_str = p.get("Player", "")
            if not player_str:
                continue

            parts = player_str.split(":", 1)
            isim = parts[0].strip()
            r_id = parts[1].strip() if len(parts) > 1 else ""
            loc = p.get("Location", {})
            x = loc.get("LocationX", 0)
            y = loc.get("LocationY", loc.get("Y", "-"))
            z = loc.get("LocationZ", 0)
            posta_kodu = loc.get("PostalCode", "-")
            sokak = loc.get("StreetName", "-")
            bina = loc.get("BuildingNumber", "-")
            takim_ham = p.get("Team") if p.get("Team") is not None else p.get("team")
            takim = str(takim_ham).strip() if takim_ham is not None and str(takim_ham).strip() else None

            yeni_aktif[isim] = {
                "roblox_id": r_id,
                "x": round(x, 1) if isinstance(x, (int, float)) else x,
                "y": round(y, 1) if isinstance(y, (int, float)) else y,
                "z": round(z, 1) if isinstance(z, (int, float)) else z,
                "postal": posta_kodu,
                "street": sokak,
                "building": bina,
                "team": takim,
            }

        # Aktif oyuncuları ve son konumları anlık güncelle
        self.aktif_oyuncular = yeni_aktif
        self.aktif_guncelleme_ts = time.time()
        self.son_konumlar.update(yeni_aktif)

        # 3. Kill Loglarını ve Safezone / E.S.K İhlallerini Anında İşle
        if kill_logs:
            bolgeler_data = load_json(BOLGELER_FILE, TANIMLI_BOLGELER) or TANIMLI_BOLGELER
            await self._process_kill_logs(kill_logs, bolgeler_data)

    async def get_taze_oyuncu_konumlari(self) -> dict:
        """
        İlk yardım ve ATM gibi hassas mesafe kontrolleri için en taze oyuncu konumlarını döndürür.
        Eğer son API çağrısından sonra 1.5 saniyeden fazla zaman geçtiyse anlık olarak
        ER:LC REST API'sinden taze veri çeker; aksi halde mevcut aktif_oyuncular önbelleğini kullanır.
        """
        api_key = os.getenv("ERLC_API_KEY", "").strip("'\" \r\n\t")
        now = time.time()
        if api_key and kalan_bekleme() <= 0 and (now - getattr(self, "_son_taze_cekimi", 0.0) >= 1.5):
            self._son_taze_cekimi = now
            try:
                session = await self.get_session()
                headers = {'Server-Key': api_key}
                async with session.get(
                    'https://api.erlc.gg/v2/server?Players=true',
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=2.5)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        players = data.get("Players", [])
                        yeni_aktif = {}
                        for p in players:
                            player_str = p.get("Player", "")
                            if not player_str:
                                continue
                            parts = player_str.split(":", 1)
                            isim = parts[0].strip()
                            r_id = parts[1].strip() if len(parts) > 1 else ""
                            loc = p.get("Location", {})
                            x = loc.get("LocationX", 0)
                            y = loc.get("LocationY", loc.get("Y", "-"))
                            z = loc.get("LocationZ", 0)
                            posta_kodu = loc.get("PostalCode", "-")
                            sokak = loc.get("StreetName", "-")
                            bina = loc.get("BuildingNumber", "-")
                            takim_ham = p.get("Team") if p.get("Team") is not None else p.get("team")
                            takim = str(takim_ham).strip() if takim_ham is not None and str(takim_ham).strip() else None
                            yeni_aktif[isim] = {
                                "roblox_id": r_id,
                                "x": round(x, 1) if isinstance(x, (int, float)) else x,
                                "y": round(y, 1) if isinstance(y, (int, float)) else y,
                                "z": round(z, 1) if isinstance(z, (int, float)) else z,
                                "postal": posta_kodu,
                                "street": sokak,
                                "building": bina,
                                "team": takim,
                            }
                        if yeni_aktif:
                            self.aktif_oyuncular = yeni_aktif
                            self.aktif_guncelleme_ts = time.time()
                            self.son_konumlar.update(yeni_aktif)
                    elif resp.status == 429:
                        blok_kaydet(resp.headers)
            except Exception:
                pass
        if time.time() - self.aktif_guncelleme_ts > 20:
            return {}
        return self.aktif_oyuncular or {}

    @tasks.loop(seconds=15)
    async def discord_dashboard_loop(self):
        """
        Discord üzerindeki radar gösterge mesajını günceller.
        SÜRE KULLANICI TALEBİ GEREĞİ TAM OLARAK 15 SANİYEDİR (DEĞİŞTİRİLMEZ).
        """
        if not self.bot.is_ready():
            return

        kanal = self.bot.get_channel(RADAR_KANAL_ID)
        if not kanal:
            try:
                kanal = await self.bot.fetch_channel(RADAR_KANAL_ID)
            except Exception:
                return

        aktif_oyuncular = self.aktif_oyuncular
        current_players_count = self.current_players_count or len(aktif_oyuncular)
        bolgeler_data = load_json(BOLGELER_FILE, TANIMLI_BOLGELER) or TANIMLI_BOLGELER

        # Dirty Checking: Oyuncu durumunda değişiklik yoksa Discord edit isteği atma (0 Rate Limit!)
        state_repr = tuple(sorted((k, v["x"], v["z"], v["postal"]) for k, v in aktif_oyuncular.items()))

        if state_repr != self.last_radar_state or not self.dashboard_msg_id:
            embed = self.olustur_dashboard_embed(aktif_oyuncular, current_players_count, bolgeler_data)
            dashboard_msg = None

            if self.dashboard_msg_id:
                try:
                    dashboard_msg = await kanal.fetch_message(self.dashboard_msg_id)
                except Exception:
                    dashboard_msg = None

            if dashboard_msg:
                try:
                    await dashboard_msg.edit(embed=embed)
                except Exception as e:
                    print(f"[RADAR HATA] Dashboard düzenlenemedi: {e}", flush=True)
                    dashboard_msg = None

            if not dashboard_msg:
                # Mesaj yoksa kanalı temizleyip sıfır master mesajı gönder
                try:
                    await kanal.purge(limit=20)
                except Exception:
                    pass
                try:
                    new_msg = await kanal.send(embed=embed)
                    self.dashboard_msg_id = new_msg.id
                    save_json_atomic(DASHBOARD_FILE, {"message_id": new_msg.id})
                    print(f"[RADAR BAŞARILI] Yeni Master Dashboard oluşturuldu: {new_msg.id}", flush=True)
                except Exception as e:
                    print(f"[RADAR HATA] Master dashboard gönderilemedi: {e}", flush=True)

            self.last_radar_state = state_repr

    @arkaplan_konum_loop.before_loop
    async def before_arkaplan_konum_loop(self):
        await self.bot.wait_until_ready()

    @discord_dashboard_loop.before_loop
    async def before_discord_dashboard_loop(self):
        await self.bot.wait_until_ready()

    async def _process_kill_logs(self, kill_logs: list, bolgeler_data: dict):
        """Kill loglarını ve Safezone / E.S.K ihlallerini denetler ve log kanalına bildirir."""
        rdm_kanal = self.bot.get_channel(RDM_LOG_KANAL_ID)
        if not rdm_kanal:
            try:
                rdm_kanal = await self.bot.fetch_channel(RDM_LOG_KANAL_ID)
            except Exception:
                rdm_kanal = None

        kill_tracker = load_json(KILLER_FILE, {"islenen_killer": [], "gunluk_safezone_ihlalleri": {}})
        tz_tr = timezone(timedelta(hours=3))
        bugun = datetime.now(tz_tr).strftime("%Y-%m-%d")

        for k in kill_logs:
            ts = k.get("Timestamp", 0)
            killer_raw = str(k.get("Killer", "Bilinmiyor:0"))
            victim_raw = str(k.get("Killed", "Bilinmiyor:0"))
            kill_id = f"{killer_raw}_{victim_raw}_{ts}"

            if kill_id in self.islenen_killer:
                continue

            self.islenen_killer.add(kill_id)

            killer_name = killer_raw.split(':')[0]
            killer_id = killer_raw.split(':')[1] if ':' in killer_raw else "0"
            victim_name = victim_raw.split(':')[0]
            victim_id = victim_raw.split(':')[1] if ':' in victim_raw else "0"

            pos_info = self.son_konumlar.get(killer_name, {})
            self.bot.dispatch("erlc_kill_log", k, pos_info)
            x_val = pos_info.get("x", "-")
            z_val = pos_info.get("z", "-")
            postal = pos_info.get("postal", "-")
            street = pos_info.get("street", "-")
            bina = pos_info.get("building", "-")
            raw_silah = k.get("Weapon")
            if raw_silah and str(raw_silah).strip().lower() not in ["none", "null", ""]:
                silah = str(raw_silah).strip()
                atesli_silah_mi = True
            else:
                silah = "Bilinmiyor (Ateşli Silah Değil / Araç vb.)"
                atesli_silah_mi = False

            # 4.A - E.S.K İhlali Denetimi (Envantersiz Silah Kullanımı)
            if atesli_silah_mi and ESK_ESKI_BLOK_AKTIF:
                esk_kanal = self.bot.get_channel(ESK_LOG_KANAL_ID)
                if not esk_kanal:
                    try:
                        esk_kanal = await self.bot.fetch_channel(ESK_LOG_KANAL_ID)
                    except Exception:
                        esk_kanal = None

                killer_disc_id = roblox_to_discord(killer_id, killer_name)
                victim_disc_id = roblox_to_discord(victim_id, victim_name)

                envanter_data = load_json(ENVANTER_FILE, {})
                has_weapon = False

                if killer_disc_id:
                    user_inv = envanter_data.get("users", {}).get(str(killer_disc_id), {}).get("inventory", {})
                    for inv_item, count in user_inv.items():
                        if count > 0:
                            if inv_item.lower() in silah.lower() or silah.lower() in inv_item.lower():
                                has_weapon = True
                                break

                if not has_weapon:
                    if esk_kanal:
                        killer_mention = f"<@{killer_disc_id}>" if killer_disc_id else "*Kayıtsız / Eşleşmedi*"
                        victim_mention = f"<@{victim_disc_id}>" if victim_disc_id else "*Kayıtsız / Eşleşmedi*"

                        esk_embed = discord.Embed(
                            title="🚨 E.S.K İHLALİ (ENVANTERSİZ SİLAH KULLANIMI)",
                            description=(
                                f"**{killer_name}**, Discord envanterinde kayıtlı olmayan **`{silah}`** ile cinayet/saldırı gerçekleştirdi!\n"
                                "Sunucu kuralları gereği envanter kaydı bulunmayan ateşli silahların kullanımı kesinlikle yasaktır."
                            ),
                            color=discord.Color.dark_red(),
                            timestamp=datetime.fromtimestamp(ts, tz=timezone.utc) if ts else datetime.now(tz_tr)
                        )
                        esk_embed.add_field(name="👤 Saldırgan (Katil)", value=f"**{killer_name}** `(ID: {killer_id})`\nDiscord: {killer_mention}", inline=True)
                        esk_embed.add_field(name="🎯 Mağdur (Kurban)", value=f"**{victim_name}** `(ID: {victim_id})`\nDiscord: {victim_mention}", inline=True)
                        esk_embed.add_field(name="🔫 Kullanılan Silah", value=f"`{silah}`", inline=True)
                        esk_embed.add_field(name="🎒 Envanter Durumu", value=f"❌ Saldırganın envanterinde **`{silah}`** BULUNMUYOR!", inline=False)

                        konum_str = f"📍 X: `{x_val}` | Z: `{z_val}` (Posta: `{postal}` • {street})"
                        esk_embed.add_field(name="📍 Olay Yeri", value=konum_str, inline=False)
                        esk_embed.set_footer(text="Piyade RP • Otomatik E.S.K Denetim Sistemi")

                        try:
                            await esk_kanal.send(embed=esk_embed)
                            print(f"[E.S.K İHLALİ] {killer_name} -> {victim_name} ({silah}) logu iletildi.", flush=True)
                        except Exception as e:
                            print(f"[E.S.K HATA] Log iletilemedi: {e}", flush=True)

            # 4.B - Safezone İhlali Denetimi
            safezone = bolge_kontrol(x_val, z_val, postal, bolgeler_data)
            if not safezone:
                continue

            gunluk_sozluk = kill_tracker.setdefault("gunluk_safezone_ihlalleri", {}).setdefault(bugun, {})
            ihlal_sayi = gunluk_sozluk.get(killer_name, 0) + 1
            gunluk_sozluk[killer_name] = ihlal_sayi

            embed = discord.Embed(
                title="🚨 SAFEZONE İHLALİ TESPİT EDİLDİ",
                description=f"**{killer_name}**, korumalı bölge olan **{safezone}** sınırları içerisinde saldırı/cinayet gerçekleştirdi!",
                color=discord.Color.red(),
                timestamp=datetime.fromtimestamp(ts, tz=timezone.utc) if ts else datetime.now(tz_tr)
            )
            embed.add_field(name="👤 İhlal Eden (Saldırgan)", value=f"**{killer_name}** `(ID: {killer_id})`", inline=True)
            embed.add_field(name="🎯 Mağdur (Kurban)", value=f"**{victim_name}** `(ID: {victim_id})`", inline=True)
            embed.add_field(name="🔫 Kullanılan Silah", value=f"`{silah}`", inline=True)

            konum_metni = (
                f"**🛡️ İhlal Bölgesi:** `{safezone}`\n"
                f"**📍 Koordinatlar:** X: `{x_val}` | Z: `{z_val}`\n"
                f"**📮 Posta Kodu:** `{postal}`\n"
                f"**🛣️ Cadde / Bina:** `{street}` (No: `{bina}`)"
            )
            embed.add_field(name="📍 Olay Yeri Detayları", value=konum_metni, inline=False)
            embed.add_field(name="📊 Günlük Safezone İhlali", value=f"Bugün **{ihlal_sayi}.** kez tekrarladı", inline=True)
            embed.set_footer(text="ER-LC Piyadeleri • Safezone Güvenlik Takip Sistemi")

            if rdm_kanal:
                try:
                    await rdm_kanal.send(embed=embed)
                    print(f"[SAFEZONE İHLALİ] {killer_name} -> {victim_name} ({safezone}) logu iletildi.", flush=True)
                except Exception as e:
                    print(f"[SAFEZONE HATA] Log iletilemedi: {e}", flush=True)

        kill_tracker["islenen_killer"] = list(self.islenen_killer)[-200:]
        save_json_atomic(KILLER_FILE, kill_tracker)

async def setup(bot: commands.Bot):
    await bot.add_cog(LiveRadar(bot))
