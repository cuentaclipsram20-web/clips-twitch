"""Búsqueda de candidatos: clips de espectadores y picos de chat."""
import re
import statistics

HYPE = re.compile(
    r"(ja){2,}|j[aj]{3,}|kekw|lul|omegalul|xd+\b|lmao|pog|wtf|\bclip\b|no{3,}|😂|🤣|💀|🔥",
    re.IGNORECASE,
)


def _z(values):
    if len(values) < 2:
        return [0.0] * len(values)
    mu = statistics.mean(values)
    sd = statistics.pstdev(values) or 1.0
    return [(v - mu) / sd for v in values]


def chat_peaks(samples, keywords, n, min_gap=90, before=45, after=15):
    """Picos de chat (mucho mensaje + risas/hype + palabras de tendencia).

    El chat reacciona unos segundos después de lo que pasa, por eso la ventana
    empieza `before` segundos antes del pico. Luego Claude recorta el tramo bueno.
    """
    if not samples:
        return []
    kw = [k.lower() for k in keywords]
    dens = [d for _, d, _ in samples]
    hype = [sum(bool(HYPE.search(t)) for t in tx) / len(tx) if tx else 0.0 for _, _, tx in samples]
    kwh = [sum(any(k in t.lower() for k in kw) for t in tx) / len(tx) if tx and kw else 0.0
           for _, _, tx in samples]
    score = [a + 1.5 * b + c for a, b, c in zip(_z(dens), _z(hype), _z(kwh))]
    chosen = []
    for i in sorted(range(len(samples)), key=lambda i: score[i], reverse=True):
        t = samples[i][0]
        if score[i] < 1.0 or len(chosen) >= n:
            break
        if all(abs(t - c["peak"]) >= min_gap for c in chosen):
            chosen.append({"kind": "chat", "peak": t, "start": max(0, t - before), "end": t + after,
                           "score": round(score[i], 2), "title": "", "views": 0})
    return chosen


def candidates(clips, peaks, n_clips):
    """Los clips de espectadores más vistos (sin repetir el mismo momento) + picos de chat."""
    viewer = []
    for c in sorted(clips, key=lambda c: c["view_count"], reverse=True):
        off = c.get("vod_offset")
        if off is not None and any(v["vod_offset"] is not None and abs(v["vod_offset"] - off) < 25
                                   for v in viewer):
            continue  # varios espectadores clipearon lo mismo
        viewer.append({"kind": "clip", "url": c["url"], "title": c.get("title", ""),
                       "views": c["view_count"], "vod_offset": off,
                       "duration": float(c.get("duration") or 30)})
        if len(viewer) >= n_clips:
            break
    covered = [v["vod_offset"] for v in viewer if v["vod_offset"] is not None]
    peaks = [p for p in peaks if not any(p["start"] - 20 <= o <= p["end"] + 20 for o in covered)]
    return viewer + peaks


def chat_near(samples, t0, t1):
    """Mensajes del chat entre t0 y t1 (segundos del VOD)."""
    out = []
    for t, _, texts in samples:
        if t0 - 20 <= t <= t1:
            out.extend(texts)
    return out[:60]
