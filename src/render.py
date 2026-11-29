"""Descarga, transcripción, detección de la facecam, subtítulos, gancho y paso a vertical."""
import json
import subprocess
from pathlib import Path

W, H = 1080, 1920
TOP_H = 768          # 2/5 de la pantalla: cámara del streamer
BOT_H = H - TOP_H    # 3/5: gameplay
_model = None


def run(cmd):
    print("$", " ".join(str(c) for c in cmd)[:300], flush=True)
    subprocess.run(cmd, check=True)


def download(url, out, start=None, end=None):
    cmd = ["yt-dlp", "-q", "--no-warnings", "-f", "best[height<=1080]/best", "-o", str(out)]
    if start is not None:
        cmd += ["--download-sections", f"*{int(start)}-{int(end)}", "--force-keyframes-at-cuts"]
    run(cmd + [url])
    return out


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    j = json.loads(out)
    s = j["streams"][0]
    return s["width"], s["height"], float(j.get("format", {}).get("duration", 0) or 0)


def transcribe(path, lang, model_name):
    global _model
    from faster_whisper import WhisperModel

    if _model is None:
        _model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = _model.transcribe(str(path), language=lang, word_timestamps=True, vad_filter=True)
    return [(w.start, w.end, w.word.strip()) for seg in segments for w in (seg.words or []) if w.word.strip()]


def frames(path, n, outdir, width=640):
    """Saca n fotogramas repartidos por el vídeo (para que Claude 'vea' el clip)."""
    _, _, dur = probe(path)
    out = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        p = Path(outdir) / f"{Path(path).stem}_f{i}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path),
                        "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(p)], check=True)
        out.append((t, p))
    return out


def detect_facecam(path, samples=14):
    """Busca la cámara del streamer: la cara que sale siempre en el mismo sitio.

    Devuelve ("cam", [x, y, ancho, alto]) en fracciones, ("full", cx) si el
    streamer ocupa casi toda la pantalla (Just Chatting) o (None, None).
    """
    import cv2

    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    dets, w, h = [], 1, 1
    for i in range(samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (i + 0.5) / samples))
        ok, img = cap.read()
        if not ok:
            continue
        h, w = img.shape[:2]
        gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
        m = int(h * 0.06)
        for (x, y, fw, fh) in cascade.detectMultiScale(gray, 1.1, 6, minSize=(m, m)):
            dets.append(((x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h))
    cap.release()
    if not dets:
        return None, None
    # La cámara es estática: nos quedamos con la posición que más se repite.
    best = max(dets, key=lambda d: sum(abs(d[0] - o[0]) < 0.04 and abs(d[1] - o[1]) < 0.06 for o in dets))
    group = [o for o in dets if abs(best[0] - o[0]) < 0.04 and abs(best[1] - o[1]) < 0.06]
    if len(group) < max(3, samples * 0.3):
        return None, None
    cx = sorted(o[0] for o in group)[len(group) // 2]
    cy = sorted(o[1] for o in group)[len(group) // 2]
    fw = sorted(o[2] for o in group)[len(group) // 2]
    fh = sorted(o[3] for o in group)[len(group) // 2]
    if fw > 0.14:
        return "full", float(cx)
    box_w = min(fw * 2.5, 1.0)
    box_h = min(box_w * (w / h) * TOP_H / W, 1.0)
    x0 = min(max(cx - box_w / 2, 0), 1 - box_w)
    y0 = min(max(cy + 0.15 * fh - box_h / 2, 0), 1 - box_h)
    return "cam", [round(float(v), 4) for v in (x0, y0, box_w, box_h)]


def _ts(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _clean(s):
    import re
    s = re.sub(r"[\U00010000-\U0010FFFF\u2600-\u27BF\uFE0F]", "", s)  # los emojis no se ven bien en el vídeo
    return s.replace("{", "").replace("}", "").replace("\n", " ").strip()


def write_ass(words, path, hook=None, hook_secs=3.0, sub_margin=430, per_line=3):
    """Subtítulos estilo TikTok y, opcional, el gancho en grande al principio."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,DejaVu Sans,82,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,3,2,60,60,{sub_margin},1
Style: Hook,DejaVu Sans,70,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,1,0,0,0,100,100,0,0,3,22,0,5,70,70,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if hook:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(hook_secs)},Hook,,0,0,0,,"
                     f"{{\\pos({W // 2},{TOP_H})\\fad(0,250)}}{_clean(hook)}")
    groups = [words[i:i + per_line] for i in range(0, len(words), per_line)]
    for g in groups:
        texts = [_clean(w[2].upper()) for w in g]
        for j, (start, end, _) in enumerate(g):
            end = g[j + 1][0] if j + 1 < len(g) else end
            if hook and end <= hook_secs:
                continue  # mientras sale el gancho no ponemos subtítulos encima
            start = max(start, hook_secs) if hook else start
            parts = [
                "{\\c&H00E5FF&}" + t + "{\\c&HFFFFFF&}" if k == j else t
                for k, t in enumerate(texts)
            ]
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{' '.join(parts)}")
    Path(path).write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def vertical(src, dst, start, end, layout, ass=None):
    """Pasa el tramo [start, end] a 1080x1920.

    layout = ("cam", [x, y, w, h])  -> cámara arriba (2/5) y gameplay abajo (3/5)
    layout = ("full", cx)           -> recorte 9:16 centrado en el streamer
    layout = (None, None)           -> gameplay sobre fondo desenfocado
    """
    w, h, _ = probe(src)
    kind, val = layout
    if kind == "cam":
        fx, fy, fw, fh = val
        gw = min(w, int(h * W / BOT_H)) // 2 * 2
        graph = (
            f"[0:v]split[a][b];"
            f"[a]crop={int(fw * w)}:{int(fh * h)}:{int(fx * w)}:{int(fy * h)},"
            f"scale={W}:{TOP_H}:force_original_aspect_ratio=increase,crop={W}:{TOP_H}[top];"
            f"[b]crop={gw}:{h}:(iw-{gw})/2:0,scale={W}:{BOT_H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{BOT_H}[bot];[top][bot]vstack[v0]"
        )
    elif kind == "full":
        cw = int(h * W / H) // 2 * 2
        x0 = int(min(max(val * w - cw / 2, 0), w - cw))
        graph = f"[0:v]crop={cw}:{h}:{x0}:0,scale={W}:{H}[v0]"
    else:
        graph = (
            f"[0:v]split[a][b];"
            f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=25:2,eq=brightness=-0.1[bg];"
            f"[b]scale=-2:{BOT_H},crop={W}:{BOT_H}[fg];"
            f"[bg][fg]overlay=0:{TOP_H}[v0]"
        )
    if ass:
        esc = str(ass).replace("\\", "/").replace(":", "\\:")
        graph += f";[v0]subtitles='{esc}'[v]"
    else:
        graph += ";[v0]null[v]"
    run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(src),
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dst),
    ])
    return dst
