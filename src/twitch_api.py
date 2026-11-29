"""Acceso a la API oficial de Twitch (Helix) y al chat de los VODs."""
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests

HELIX = "https://api.twitch.tv/helix"
# Client-ID público que usa la web de Twitch; solo para leer el chat de VODs.
GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
GQL_HASH = "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"


class Twitch:
    def __init__(self, client_id, client_secret):
        self.client_id = client_id
        r = requests.post(
            "https://id.twitch.tv/oauth2/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
            timeout=20,
        )
        r.raise_for_status()
        self.token = r.json()["access_token"]

    def _get(self, path, params):
        r = requests.get(
            f"{HELIX}/{path}",
            params=params,
            headers={"Client-Id": self.client_id, "Authorization": f"Bearer {self.token}"},
            timeout=20,
        )
        r.raise_for_status()
        return r.json().get("data", [])

    def users(self, logins):
        return {u["login"].lower(): u for u in self._get("users", [("login", l) for l in logins])}

    def live_streams(self, user_ids):
        params = [("user_id", i) for i in user_ids] + [("first", 100)]
        return {s["user_id"]: s for s in self._get("streams", params)}

    def latest_vod(self, user_id):
        vids = self._get("videos", {"user_id": user_id, "type": "archive", "first": 1})
        return vids[0] if vids else None

    def clips(self, user_id, started_at, ended_at):
        return self._get(
            "clips",
            {"broadcaster_id": user_id, "started_at": started_at, "ended_at": ended_at, "first": 100},
        )


def parse_duration(s):
    """'3h2m10s' -> segundos."""
    total = 0
    for value, unit in re.findall(r"(\d+)([hms])", s or ""):
        total += int(value) * {"h": 3600, "m": 60, "s": 1}[unit]
    return total


def _chat_page(video_id, offset):
    body = [{
        "operationName": "VideoCommentsByOffsetOrCursor",
        "variables": {"videoID": str(video_id), "contentOffsetSeconds": int(offset)},
        "extensions": {"persistedQuery": {"version": 1, "sha256Hash": GQL_HASH}},
    }]
    for attempt in range(3):
        try:
            r = requests.post(
                "https://gql.twitch.tv/gql",
                json=body,
                headers={"Client-Id": GQL_CLIENT_ID},
                timeout=20,
            )
            r.raise_for_status()
            edges = r.json()[0]["data"]["video"]["comments"]["edges"]
            out = []
            for e in edges:
                node = e["node"]
                text = "".join(f.get("text", "") for f in node["message"]["fragments"])
                out.append((node["contentOffsetSeconds"], text))
            return out
        except Exception:
            time.sleep(1 + attempt)
    return None


def sample_chat(video_id, duration, step=20, workers=8):
    """Muestrea el chat cada `step` segundos.

    Devuelve una lista de (t, densidad_msgs_por_segundo, [textos]). Si Twitch
    no deja leer el chat devuelve [] y se usarán solo los clips.
    """
    offsets = list(range(0, max(int(duration), 1), step))
    with ThreadPoolExecutor(workers) as ex:
        pages = list(ex.map(lambda o: _chat_page(video_id, o), offsets))
    if sum(p is not None for p in pages) < len(pages) * 0.5:
        return []
    samples = []
    for t, page in zip(offsets, pages):
        if not page:
            samples.append((t, 0.0, []))
            continue
        span = max(page[-1][0] - page[0][0], 1)
        samples.append((t, len(page) / span, [txt for _, txt in page]))
    return samples
