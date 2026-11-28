import time

_blocked_until = 0.0


def kalan_bekleme() -> float:
    return max(0.0, _blocked_until - time.time())


def blok_kaydet(headers=None, varsayilan: float = 5.0) -> float:
    global _blocked_until
    sn = varsayilan
    try:
        ra = headers.get("Retry-After") if headers is not None else None
        if ra is None and headers is not None:
            ra = headers.get("retry-after")
        if ra is not None:
            sn = float(ra)
    except (TypeError, ValueError):
        sn = varsayilan
    sn = max(1.0, min(sn, 3600.0))
    _blocked_until = max(_blocked_until, time.time() + sn)
    return sn
