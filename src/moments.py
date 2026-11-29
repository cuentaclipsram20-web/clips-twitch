"""Elección de los mejores momentos de un directo."""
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


def chat_peaks(samples, keywords, n, min_gap=90, before=35, after=10):
    """Busca picos de chat (mucho mensaje + risas/hype + palabras de tendencia).

    El chat reacciona unos segundos después de lo que pasa, por eso el
    momento empieza `before` segundos antes del pico.
    """
    if not samples:
        return []
    kw = [k.lower() for k in keywords]
    dens = [d for _, d, _ in samples]
    hype = [
        sum(bool(HYPE.search(t)) for t in texts) / len(texts) if texts else 0.0
        for _, _, texts in samples
    ]
    kwhits = [
        sum(any(k in t.lower() for k in kw) for t in texts) / len(texts) if texts and kw else 0.0
        for _, _, texts in samples
    ]
    score = [a + 1.5 * b + c for a, b, c in zip(_z(dens), _z(hype), _z(kwhits))]
    order = sorted(range(len(samples)), key=lambda i: score[i], reverse=True)
    chosen = []
    for i in order:
        t = samples[i][0]
        if score[i] < 1.0 or len(chosen) >= n:
            break
        if all(abs(t - c["peak"]) >= min_gap for c in chosen):
            chosen.append({
                "kind": "chat",
                "peak": t,
                "start": max(0, t - before),
                "end": t + after,
                "score": round(score[i], 2),
            })
    return chosen


def pick(clips, peaks, max_total, max_duration):
    """Mezcla clips de espectadores (los más vistos) y picos de chat."""
    clips = sorted(clips, key=lambda c: c["view_count"], reverse=True)
    viewer = [
        {
            "kind": "clip",
            "url": c["url"],
            "title": c.get("title", ""),
            "views": c["view_count"],
            "vod_offset": c.get("vod_offset"),
            "duration": min(float(c.get("duration") or 30), max_duration),
        }
        for c in clips
        if c["view_count"] > 0
    ]

    def overlaps(p):
        return any(
            v["vod_offset"] is not None and p["start"] - 30 <= v["vod_offset"] <= p["end"] + 30
            for v in viewer[:max_total]
        )

    peaks = [p for p in peaks if not overlaps(p)]
    n_chat = min(len(peaks), 2 if viewer else max_total)
    n_clips = min(len(viewer), max_total - n_chat)
    n_chat = min(len(peaks), max_total - n_clips)
    return viewer[:n_clips] + peaks[:n_chat]
