# -*- coding: utf-8 -*-
"""
LiveRadar cog'unun taze konum verisine güvenli erişim yardımcısı.
cogs/live_radar.py dosyasına dokunmadan mevcut get_taze_oyuncu_konumlari() metodunu çağırır.

LiveRadar.get_taze_oyuncu_konumlari() DÖNÜŞ BİÇİMİ (cogs/live_radar.py:383-438):
- Veri 20 saniyeden bayatsa veya aktif oyuncu yoksa: {} (boş sözlük)
- Veri taze ve oyuncular varsa: dict[str, dict]
  Anahtar: Roblox kullanıcı adı (str, ER:LC 'Player' alanındaki ':' öncesi ad)
  Değer sözlüğü anahtarları:
    {
        "roblox_id": str,          # ER:LC 'Player' alanındaki ':' sonrası sayısal ID (yoksa "")
        "x": float,                # ER:LC Location.LocationX (1 ondalığa yuvarlanmış)
        "y": float | str,          # ER:LC Location.LocationY veya Location.Y (yoksa "-")
        "z": float,                # ER:LC Location.LocationZ (1 ondalığa yuvarlanmış)
        "postal": str,             # ER:LC Location.PostalCode (yoksa "-")
        "street": str,             # ER:LC Location.StreetName (yoksa "-")
        "building": str,           # ER:LC Location.BuildingNumber (yoksa "-")
    }

KURAL: taze_konumlar(bot) None dönerse komutlar oyuncuya
":pm <Ad> Konum alınamadı, tekrar dene." mesajı göndermeli ve çökmemelidir.
"""

import logging
from typing import Any, Dict, Optional

log = logging.getLogger("erlc.konum")


async def taze_konumlar(bot: object) -> Optional[Dict[str, Dict[str, Any]]]:
    """live_radar.py'ye dokunmadan LiveRadar cog'unun taze konum metodunu çağırır."""
    radar = bot.get_cog("LiveRadar")
    if radar is None:
        return None
    try:
        return await radar.get_taze_oyuncu_konumlari()
    except Exception:
        log.exception("taze konum alınamadı")
        return None
