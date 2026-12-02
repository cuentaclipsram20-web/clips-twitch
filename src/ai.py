"""Usa una IA con visión para puntuar momentos y escribir el gancho de cada clip.

- GEMINI_API_KEY    -> Gemini Flash de Google (plan gratuito, sin tarjeta).
- ANTHROPIC_API_KEY -> Claude (de pago, por uso).
Sin ninguna clave se usa un modo más simple (visitas y título del clip de Twitch).
"""
import base64
import json
import os
import re
import time

import requests

API = "https://api.anthropic.com/v1/messages"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_MODEL = "gemini-flash-lite-latest"


def _key(name):
    return os.environ.get(name, "").strip()


def provider():
    if _key("GEMINI_API_KEY"):
        return "gemini"
    if _key("ANTHROPIC_API_KEY"):
        return "claude"
    return None


def enabled():
    return provider() is not None


def _parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0))


def _call_gemini(content, max_tokens):
    parts = []
    for c in content:
        if c["type"] == "text":
            parts.append({"text": c["text"]})
        else:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": c["source"]["data"]}})
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": max_tokens * 4}}
    primary = os.environ.get("GEMINI_MODEL", "").strip() or GEMINI_MODEL
    # Si el modelo principal está saturado, se prueba con el Lite (suele tener menos demanda).
    for model in dict.fromkeys([primary, "gemini-flash-lite-latest", "gemini-flash-latest"]):
        for attempt in range(3):
            print(f"Preguntando a Gemini ({model})...", flush=True)
            try:
                r = requests.post(GEMINI.format(model=model), params={"key": _key("GEMINI_API_KEY")},
                                  json=body, timeout=60)
            except requests.RequestException as e:
                print(f"Gemini no responde ({type(e).__name__}) -> espero 10s", flush=True)
                time.sleep(10)
                continue
            if r.status_code in (429, 500, 503):
                wait = 10 * (attempt + 1)
                print(f"Gemini {r.status_code}: {r.text[:160]} -> espero {wait}s", flush=True)
                time.sleep(wait)
                continue
            if r.status_code == 404:
                print(f"Gemini: el modelo {model} no existe, pruebo otro", flush=True)
                break
            if not r.ok:
                raise RuntimeError(f"API de Gemini: {r.status_code} {r.text[:300]}")
            cand = r.json()["candidates"][0]
            text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
            time.sleep(4)  # no pasar de ~15 peticiones por minuto
            return _parse(text)
    raise RuntimeError("API de Gemini saturada o sin cuota ahora mismo")


def _call(model, content, max_tokens=600):
    if provider() == "gemini":
        return _call_gemini(content, max_tokens)
    r = requests.post(
        API,
        headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"].strip(),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]},
        timeout=120,
    )
    if not r.ok:
        raise RuntimeError(f"API de Claude: {r.status_code} {r.text[:300]}")
    text = "".join(b.get("text", "") for b in r.json()["content"])
    return _parse(text)


def _frames_content(frames):
    out = []
    for t, path in frames:
        out.append({"type": "text", "text": f"Fotograma en el segundo {t:.0f}:"})
        out.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg",
                       "data": base64.b64encode(open(path, "rb").read()).decode()},
        })
    return out


def _transcript(words):
    if not words:
        return "(sin voz o no se entiende)"
    lines, cur, start = [], [], words[0][0]
    for s, e, w in words:
        cur.append(w)
        if len(cur) >= 12:
            lines.append(f"[{start:.0f}s] {' '.join(cur)}")
            cur, start = [], e
    if cur:
        lines.append(f"[{start:.0f}s] {' '.join(cur)}")
    return "\n".join(lines)


JUDGE = """Eres editor de clips virales de streamers de Twitch para TikTok, Reels y Shorts en España.
Tienes que decidir si este momento engancharía a alguien que lo ve en el feed sin contexto.

Streamer: {streamer}
Juego o categoría: {game}
Título que le puso un espectador en Twitch: "{title}" ({views} visitas)
Duración del vídeo: {dur:.0f} s

Transcripción de lo que dice el streamer (con segundos):
{transcript}

Mensajes del chat en ese momento:
{chat}

Puntúa del 1 al 10 según lo "dopamínico" que es:
- 9-10: algo pasa claramente y se entiende en 2-3 s (fail épico, susto, rage, jugada increíble, frase muy graciosa, reacción exagerada, situación absurda).
- 6-8: tiene gracia pero necesita algo de contexto o tarda en arrancar.
- 1-5: no pasa nada, conversación sin remate, solo se entiende viendo el directo.
Elige también el tramo que mejor funciona (corta el tiempo muerto del principio y deja 1-2 s después del remate). Entre 8 y 59 segundos.

Revisa también, fotograma a fotograma, si hay desnudos. Solo cuenta como problema:
- DESNUDO REAL: pechos femeninos al descubierto (pezones visibles) o genitales al descubierto (pene o vagina), de personas reales o de personajes de videojuegos, dibujos o skins.
  NO es problema y NO debes marcarlo: bikinis, bañadores, ropa interior, lencería, escotes, ropa ajustada, culos o cuerpos con ropa, ni nada que esté tapado aunque se intuya la forma.
Cualquier otra cosa (violencia, sangre, insultos, palabrotas, polémicas, etc.) NO cuenta como problema.
Marca solo lo que se vea claramente en los fotogramas; no lo supongas.

Responde SOLO con JSON:
{{"puntuacion": 1-10, "que_pasa": "qué ocurre en una frase", "motivo": "por qué engancha o no, breve", "inicio": segundo, "fin": segundo, "riesgo": "vacío si no hay nada; si lo hay, qué es en pocas palabras"}}"""


HOOK = """Escribe el GANCHO para un clip vertical de {streamer} que se mostrará en grande los primeros 3 segundos y servirá de portada.

Qué pasa en el clip: {que_pasa}
Título de Twitch: "{title}"
Transcripción:
{transcript}

Reglas del gancho:
- Máximo 10 palabras, en español de España, natural, como lo escribiría un clipper bueno de TikTok.
- Que resuma lo que pasa con gracia: sarcástico, exagerado o intrigante. Que den ganas de quedarse a verlo.
- Sin hashtags. Como mucho 1 emoji al final.
- Ejemplos del tono: "Illojuan y su puntería de cirujano 🎯", "Nadie esperaba este final", "El susto que le quitó 5 años de vida", "Lo peor no es el fallo, es la excusa".

Responde SOLO con JSON:
{{"gancho": "...", "descripcion": "texto corto para la publicación (1 frase)", "hashtags": ["sin almohadilla", "..."]}}"""


def judge(model, streamer, game, title, views, dur, words, chat, frames):
    content = [{"type": "text", "text": JUDGE.format(
        streamer=streamer, game=game or "desconocido", title=title or "(sin título)",
        views=views, dur=dur, transcript=_transcript(words),
        chat="\n".join(chat[:40]) or "(no disponible)",
    )}] + _frames_content(frames)
    res = _call(model, content, 400)
    res["puntuacion"] = float(res.get("puntuacion", 0))
    return res


def hook(model, streamer, title, words, que_pasa, frames):
    content = [{"type": "text", "text": HOOK.format(
        streamer=streamer, title=title or "", transcript=_transcript(words), que_pasa=que_pasa,
    )}] + _frames_content(frames[:3])
    return _call(model, content, 300)


def fallback_hook(title):
    """Sin API: usa el título del clip de Twitch, recortado a 10 palabras."""
    words = re.sub(r"\s+", " ", title or "").strip().split(" ")
    return " ".join(words[:10]) if words and words[0] else ""
