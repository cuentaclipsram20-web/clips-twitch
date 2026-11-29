"""Descarga, transcripción, subtítulos y paso a vertical 9:16."""
import json
import subprocess
from pathlib import Path

W, H = 1080, 1920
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
         "-show_entries", "stream=width,height", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"]


def transcribe(path, lang, model_name):
    global _model
    from faster_whisper import WhisperModel

    if _model is None:
        _model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = _model.transcribe(str(path), language=lang, word_timestamps=True, vad_filter=True)
    return [(w.start, w.end, w.word.strip()) for seg in segments for w in (seg.words or []) if w.word.strip()]


def _ts(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def write_ass(words, path, per_line=3):
    """Subtítulos estilo TikTok: 3 palabras por línea, la que suena en amarillo."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,DejaVu Sans,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,3,2,60,60,560,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    groups = [words[i:i + per_line] for i in range(0, len(words), per_line)]
    for g in groups:
        texts = [w[2].upper().replace("{", "").replace("}", "") for w in g]
        for j, (start, end, _) in enumerate(g):
            end = g[j + 1][0] if j + 1 < len(g) else end
            parts = [
                "{\\c&H00E5FF&}" + t + "{\\c&HFFFFFF&}" if k == j else t
                for k, t in enumerate(texts)
            ]
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{' '.join(parts)}")
    Path(path).write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def vertical(src, dst, max_duration, facecam=None, ass=None):
    """Pasa el vídeo a 1080x1920.

    - Sin facecam: el vídeo centrado, algo ampliado, sobre un fondo desenfocado.
    - Con facecam [x, y, ancho, alto] en fracciones de la pantalla: la cámara
      arriba y el juego (recorte central) abajo.
    """
    w, h = probe(src)
    if facecam:
        fx, fy, fw, fh = facecam
        top_h, bot_h = 640, H - 640
        gw = min(w, int(h * W / bot_h)) // 2 * 2
        graph = (
            f"[0:v]split[a][b];"
            f"[a]crop={int(fw * w)}:{int(fh * h)}:{int(fx * w)}:{int(fy * h)},"
            f"scale={W}:{top_h}:force_original_aspect_ratio=increase,crop={W}:{top_h}[top];"
            f"[b]crop={gw}:{h}:(iw-{gw})/2:0,scale={W}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={W}:{bot_h}[bot];[top][bot]vstack[v0]"
        )
    else:
        graph = (
            f"[0:v]split[a][b];"
            f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=25:2,eq=brightness=-0.08[bg];"
            f"[b]scale={int(W * 1.25)}:-2,crop={W}:ih[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]"
        )
    if ass:
        esc = str(ass).replace("\\", "/").replace(":", "\\:")
        graph += f";[v0]subtitles='{esc}'[v]"
    else:
        graph += ";[v0]null[v]"
    run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-t", str(max_duration),
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-r", "30",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dst),
    ])
    return dst
