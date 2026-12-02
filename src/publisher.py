"""Publicación automática en TikTok a través de Zernio (app ya aprobada por TikTok).

Necesita el secreto ZERNIO_API_KEY y una cuenta de TikTok conectada en zernio.com.
Las publicaciones se reparten en el tiempo para no subir todo de golpe.
"""
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

API = "https://zernio.com/api/v1"
TZ = "Europe/Madrid"


def enabled(cfg):
    return cfg.get("publicar_tiktok", False) and bool(os.environ.get("ZERNIO_API_KEY", "").strip())


def _h():
    return {"Authorization": f"Bearer {os.environ['ZERNIO_API_KEY'].strip()}"}


def _check(r, what):
    if not r.ok:
        raise RuntimeError(f"Zernio ({what}): {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


def tiktok_account():
    data = _check(requests.get(f"{API}/accounts", headers=_h(), timeout=30), "cuentas")
    accounts = data if isinstance(data, list) else data.get("accounts") or data.get("data") or []
    for a in accounts:
        if str(a.get("platform", "")).lower() == "tiktok":
            return a["_id"]
    raise RuntimeError("No hay ninguna cuenta de TikTok conectada en Zernio")


def upload(path):
    size = os.path.getsize(path)
    pre = _check(requests.post(f"{API}/media/presign", headers=_h(), timeout=30,
                               json={"filename": os.path.basename(path), "contentType": "video/mp4",
                                     "size": size}), "presign")
    with open(path, "rb") as f:
        r = requests.put(pre["uploadUrl"], data=f, headers={"Content-Type": "video/mp4"}, timeout=600)
    if not r.ok:
        raise RuntimeError(f"Subida del vídeo: {r.status_code} {r.text[:200]}")
    return pre["publicUrl"]


def _cola(state):
    """Horas (UTC) ya programadas. Se guardan las de las últimas 24 h para el límite diario."""
    now = datetime.now(timezone.utc)
    times = sorted(datetime.fromisoformat(t) for t in state.get("cola", []))
    times = [t for t in times if t > now - timedelta(hours=24)]
    state["cola"] = [t.isoformat() for t in times]
    return times


def _allowed(t, cfg):
    start, end = cfg.get("sin_publicar_entre", [2, 9])
    h = t.astimezone(ZoneInfo(TZ)).hour
    return not (start <= h < end)


def _cap_ok(t, taken, cap):
    day = timedelta(hours=24)
    return (sum(t - day < x <= t for x in taken) < cap) and (sum(t <= x < t + day for x in taken) < cap)


def plan_slots(state, cfg, n, deadline):
    """Busca n huecos antes de `deadline`, entre las publicaciones que ya hay.

    Primero prueba con la separación normal; si no caben todos, la va acortando
    (intercalándose entre lo ya programado) hasta la mínima. Devuelve las horas
    ordenadas de antes a después (pueden ser menos de n si no caben).
    """
    if n <= 0:
        return []
    now = datetime.now(timezone.utc)
    existing = _cola(state)
    start = now + timedelta(minutes=10)
    base = int(cfg.get("separacion_minutos", 60))
    minimum = int(cfg.get("separacion_minima_minutos", 20))
    cap = int(cfg.get("max_publicaciones_dia", 15))
    gaps = sorted({base, *[g for g in (45, 30, 20, 15) if minimum <= g < base], minimum}, reverse=True)
    best = []
    for gap in gaps:
        step, placed, t = timedelta(minutes=gap), [], start
        while t <= deadline and len(placed) < n:
            taken = existing + placed
            if _allowed(t, cfg) and all(abs(t - x) >= step for x in taken) and _cap_ok(t, taken, cap):
                placed.append(t)
                t += step
            else:
                t += timedelta(minutes=5)
        if len(placed) > len(best):
            best = placed
        if len(placed) == n:
            break
    return best


def schedule_at(url, caption, state, slot):
    account = state.get("zernio_tiktok_id") or tiktok_account()
    state["zernio_tiktok_id"] = account
    local = slot.astimezone(ZoneInfo(TZ))
    body = {
        "content": caption[:2200],
        "scheduledFor": local.strftime("%Y-%m-%dT%H:%M:%S"),
        "timezone": TZ,
        "platforms": [{"platform": "tiktok", "accountId": account}],
        "mediaItems": [{"url": url, "type": "video"}],
        "tiktokSettings": {
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "allow_comment": True,
            "allow_duet": False,
            "allow_stitch": False,
            "content_preview_confirmed": True,
            "express_consent_given": True,
        },
    }
    _check(requests.post(f"{API}/posts", headers=_h(), json=body, timeout=60), "publicar")
    state.setdefault("cola", []).append(slot.isoformat())
    return local


def schedule(url, caption, state, cfg):
    """Programa un vídeo ya subido en el primer hueco de las próximas 24 h (lo usan las aprobaciones)."""
    slots = plan_slots(state, cfg, 1, datetime.now(timezone.utc) + timedelta(hours=24))
    return schedule_at(url, caption, state, slots[0]) if slots else None
