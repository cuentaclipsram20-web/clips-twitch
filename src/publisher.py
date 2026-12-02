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


def next_slot(state, cfg):
    """Siguiente hueco libre: como pronto ahora + 10 min, y separado del anterior."""
    gap = timedelta(hours=float(cfg.get("horas_entre_publicaciones", 2)))
    now = datetime.now(timezone.utc) + timedelta(minutes=10)
    last = state.get("ultima_publicacion")
    slot = now if not last else max(now, datetime.fromisoformat(last) + gap)
    # no publicar de madrugada (de 2:00 a 9:00 hora de España): se pasa a las 9:00
    local = slot.astimezone(ZoneInfo(TZ))
    if 2 <= local.hour < 9:
        local = local.replace(hour=9, minute=0, second=0, microsecond=0)
        slot = local.astimezone(timezone.utc)
    return slot


def publish(path, caption, state, cfg):
    """Sube el vídeo y lo programa en TikTok. Devuelve la hora (España) o None si la cola está llena."""
    slot = next_slot(state, cfg)
    if slot - datetime.now(timezone.utc) > timedelta(hours=float(cfg.get("cola_maxima_horas", 36))):
        return None
    account = state.get("zernio_tiktok_id") or tiktok_account()
    state["zernio_tiktok_id"] = account
    url = upload(path)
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
    state["ultima_publicacion"] = slot.isoformat()
    return local
