# -*- coding: utf-8 -*-
"""
Yeni/güncellenen tüm ER:LC cog modüllerinin hatasız import edildiğini ve
her birinde `async def setup(bot)` fonksiyonunun bulunduğunu doğrular.
"""

import importlib
import inspect

import pytest

COG_MODULLERI = [
    "cogs.ilkyardim",
    "cogs.gasp",
    "cogs.kayit_duzenle",
    "cogs.silah_kontrol",
    "cogs.erlc_komutlar",
    "cogs.erlc_teshis",
]


@pytest.mark.parametrize("modul_adi", COG_MODULLERI)
def test_cog_import_ve_async_setup(modul_adi: str):
    modul = importlib.import_module(modul_adi)
    setup_fn = getattr(modul, "setup", None)
    assert setup_fn is not None, f"{modul_adi} içinde setup(bot) bulunamadı"
    assert inspect.iscoroutinefunction(setup_fn), f"{modul_adi}.setup async değil"
    imza = inspect.signature(setup_fn)
    assert len(imza.parameters) == 1, f"{modul_adi}.setup tek 'bot' parametresi almalı"


def test_ornek_ping_komutu_kaldirilmis():
    from utils.erlc_router import KOMUTLAR

    assert "ping" not in KOMUTLAR
