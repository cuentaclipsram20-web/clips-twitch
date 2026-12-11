"""Extras que corren gratis en GitHub (API de Twitch + Gemini + ffmpeg, sin Claude).

- Muestreo horario de los directos en español más vistos (para detectar streamers en auge).
- Cada día (desde las 11:00): propone por Telegram streamers en auge (botones ✅ / ❌)
  y te manda clips de tendencia de streamers que no sigues (solo a Telegram, no se publican).
- Cada domingo (desde las 17:00): recopilatorio vertical con lo mejor de la semana
  de tus streamers, que se publica en TikTok con las mismas reglas que los clips normales.
"""
import re
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import ai
import publisher
import render

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
TZ = ZoneInfo("Europe/Madrid")


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _today():
    return _now().astimezone(TZ).strftime("%Y-%m-%d")


def _my_logins(cfg):
    return {s["login"].lower() for s in cfg.get("streamers", [])}


# ---------------------------------------------------------------- muestreo

def sample(tw, state, cfg):
    """Cada hora apunta el pico de espectadores de los 100 directos en español más vistos."""
    if not (cfg.get("descubrir", True)):
        return
    auge = state.setdefault("auge", {})
    last = auge.get("ultima_muestra")
    if last and datetime.fromisoformat(last.replace("Z", "+00:00")) > _now() - timedelta(minutes=55):
        return
    streams = tw._get("streams", {"language": "es", "first": 100})
    day = _today()
    seen = auge.setdefault("vistos", {})
    for s in streams:
        v = int(s.get("viewer_count") or 0)
        if v < 300:
            continue
        login = s["user_login"].lower()
        e = seen.setdefault(login, {"id": s["user_id"], "nombre": s.get("user_name", login), "d": {}})
        e["id"], e["juego"] = s["user_id"], s.get("game_name", "")
        e["d"][day] = max(e["d"].get(day, 0), v)
    # solo se guardan los últimos 14 días
    cutoff = (_now().astimezone(TZ) - timedelta(days=14)).strftime("%Y-%m-%d")
    for login in list(seen):
        seen[login]["d"] = {d: v for d, v in seen[login]["d"].items() if d >= cutoff}
        if not seen[login]["d"]:
            del seen[login]
    auge.setdefault("desde", day)
    auge["ultima_muestra"] = _iso(_now())
    print(f"Muestra de directos en español: {len(streams)} directos")


def due(state, cfg, pending, test=""):
    """Añade a la cola las tareas extra que toquen (una vez al día / a la semana)."""
    local = _now().astimezone(TZ)
    types = {j.get("type") for j in pending}
    hechos = state.setdefault("extras", {})
    if test in ("descubrir", "recopilatorio"):
        if test not in types:
            pending.append({"type": test, "login": test, "attempts": 0, "test": True})
        if test == "descubrir":
            hechos["descubrir"] = _today()  # que no se repita hoy otra vez
        print(f"Prueba: lanzo '{test}' ahora")
        return
    if cfg.get("descubrir", True) and local.hour >= 11 and hechos.get("descubrir") != _today() \
            and "descubrir" not in types:
        hechos["descubrir"] = _today()
        pending.append({"type": "descubrir", "login": "descubrir", "attempts": 0})
    week = local.strftime("%G-W%V")
    if cfg.get("recopilatorio", True) and local.weekday() == 6 and local.hour >= 17 \
            and hechos.get("recopilatorio") != week and "recopilatorio" not in types:
        hechos["recopilatorio"] = week
        pending.append({"type": "recopilatorio", "login": "recopilatorio", "attempts": 0})


# ---------------------------------------------------------------- streamers en auge

def rising(state, cfg):
    auge = state.get("auge", {})
    seen = auge.get("vistos", {})
    if not seen:
        return []
    today = _now().astimezone(TZ).date()
    history_days = (today - datetime.strptime(auge.get("desde", _today()), "%Y-%m-%d").date()).days
    recent_from = (today - timedelta(days=2)).isoformat()
    no = auge.get("no", {})
    proposed = auge.get("propuestas", {})
    mine = _my_logins(cfg)
    min_v = int(cfg.get("auge_min_espectadores", 3000))
    out = []
    for login, e in seen.items():
        if login in mine or login in proposed:
            continue
        veto = no.get(login)
        if veto == "siempre" or (veto and veto > (today - timedelta(days=30)).isoformat()):
            continue
        recent = max([v for d, v in e["d"].items() if d >= recent_from] or [0])
        before = max([v for d, v in e["d"].items() if d < recent_from] or [0])
        if recent < min_v:
            continue
        if before:
            if recent < 1.5 * before:
                continue
            why = (f"pico de {recent:,} espectadores en los últimos 3 días "
                   f"(antes, como mucho {before:,})").replace(",", ".").replace("(antes. ", "(antes, ")
        else:
            if history_days < 7:  # aún no hay historial para saber si es nuevo de verdad
                continue
            why = f"ha aparecido de repente con picos de {recent:,} espectadores".replace(",", ".")
        out.append((recent / (before or recent / 3), login, e, why))
    out.sort(reverse=True)
    return out[: int(cfg.get("auge_max_dia", 2))]


def propose_rising(state, cfg, tg):
    found = rising(state, cfg)
    auge = state.setdefault("auge", {})
    for _, login, e, why in found:
        auge.setdefault("propuestas", {})[login] = _iso(_now())
        name = e.get("nombre", login)
        game = f"\nÚltimo juego: {e['juego']}" if e.get("juego") else ""
        tg.text_buttons(
            f"📈 Streamer en auge: {name} (twitch.tv/{login})\n{why}.{game}\n\n"
            f"¿Lo añado a tu lista de streamers?",
            [{"text": "✅ Añadir", "callback_data": f"sa:{login}"},
             {"text": "❌ No", "callback_data": f"sn:{login}"}])
    print(f"Streamers en auge propuestos: {[f[1] for f in found]}")


def handle_streamer_button(action, login, state):
    """Devuelve el texto de respuesta para un botón ✅ / ❌ de streamer en auge."""
    auge = state.setdefault("auge", {})
    if login not in auge.get("propuestas", {}):
        return "Esta propuesta ya no está pendiente"
    auge["propuestas"].pop(login)
    if action == "sa":
        added = add_streamer_to_config(login)
        return (f"✅ {login} añadido a config.yaml: vigilaré sus directos desde ya" if added
                else f"{login} ya estaba en tu lista")
    auge.setdefault("no", {})[login] = "siempre"
    return f"❌ Vale, no te vuelvo a proponer a {login}"


def expire_proposals(state):
    auge = state.get("auge", {})
    limit = _iso(_now() - timedelta(days=7))
    for login in [k for k, v in auge.get("propuestas", {}).items() if v < limit]:
        auge["propuestas"].pop(login)
        auge.setdefault("no", {})[login] = _today()  # se puede volver a proponer en 30 días


def add_streamer_to_config(login):
    """Añade '  - login: X' al final de la lista de streamers, sin tocar el resto del archivo."""
    path = ROOT / "config.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    if any(re.match(rf"^\s*-\s*login:\s*{re.escape(login)}\s*$", l, re.I) for l in lines):
        return False
    start = next(i for i, l in enumerate(lines) if l.startswith("streamers:"))
    last = start
    for i in range(start + 1, len(lines)):
        if re.match(r"^\S", lines[i]):
            break
        if re.match(r"^\s+-\s*login:", lines[i]):
            last = i
    lines.insert(last + 1, f"  - login: {login}\n")
    path.write_text("".join(lines), encoding="utf-8")
    return True


# ---------------------------------------------------------------- piezas comunes

def _evaluate(m, i, work, cfg, tg, ctx):
    """Descarga, transcribe y puntúa un clip de Twitch. Devuelve el candidato o None."""
    raw = work / f"c{i:02d}.mp4"
    render.download(m["url"], raw)
    _, _, dur = render.probe(raw)
    m.update(raw=raw, dur=dur)
    try:
        m["faces"] = render.detect_faces(raw)
    except Exception:
        m["faces"] = None
    m["words"] = render.transcribe(raw, cfg.get("idioma", "es"), cfg.get("modelo_whisper", "small"))
    m["frames"] = render.frames(raw, int(cfg.get("fotogramas_ia", 10)), work)
    j = ai.judge(cfg.get("modelo_juez", ""), m["login"], m.get("game", ""), m["title"],
                 m["views"], dur, m["words"], [], m["frames"])
    print(f"{ctx} {i} ({m['login']}): {j['puntuacion']}/10 · {j.get('que_pasa', '')}")
    m.update(score=j["puntuacion"], que_pasa=j.get("que_pasa", ""), motivo=j.get("motivo", ""),
             riesgo=str(j.get("riesgo") or "").strip(),
             start=float(j.get("inicio", 0)), end=float(j.get("fin", dur)))
    m["start"] = min(max(m["start"], 0.0), max(dur - 5, 0.0))
    m["end"] = min(max(m["end"], m["start"] + 5), dur)
    return m


def _render(m, out, cfg, hook_text, hook_secs):
    layout = render.layout_for(render.clip_facecam(m.get("faces")))
    words = [(s - m["start"], e - m["start"], w) for s, e, w in m["words"]
             if s >= m["start"] and e <= m["end"]]
    ass = out.with_suffix(".ass")
    render.write_ass(words if cfg.get("subtitulos", True) else [], ass, hook=hook_text, hook_secs=hook_secs)
    render.vertical(m["raw"], out, m["start"], m["end"], layout, ass)
    return out


def _shrink(path):
    if path.stat().st_size <= 48 * 1024 * 1024:  # límite de Telegram: 50 MB
        return path
    small = path.with_name(path.stem + "_s.mp4")
    render.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-c:v", "libx264",
                "-crf", "30", "-preset", "veryfast", "-c:a", "copy", str(small)])
    return small


def _clip_items(clips, login, game, limit):
    """Clips de espectadores más vistos de un streamer, sin repetir el mismo momento."""
    out = []
    for c in sorted(clips, key=lambda c: c["view_count"], reverse=True):
        off = c.get("vod_offset")
        if off is not None and any(o["off"] is not None and abs(o["off"] - off) < 25 for o in out):
            continue
        out.append({"url": c["url"], "title": c.get("title", ""), "views": c["view_count"],
                    "off": off, "login": login, "game": game})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- tarea diaria

def descubrir(cfg, tw, tg, state):
    if cfg.get("modelo_gemini"):
        import os
        os.environ.setdefault("GEMINI_MODEL", str(cfg["modelo_gemini"]))
    try:
        propose_rising(state, cfg, tg)
    except Exception:
        traceback.print_exc()
    if cfg.get("tendencia_clips", True):
        trending_clips(cfg, tw, tg, state)


def trending_clips(cfg, tw, tg, state):
    """Clips más vistos de las últimas 24 h de streamers en español que NO están en tu lista."""
    if not ai.enabled():
        print("Clips de tendencia: sin IA no los hago")
        return
    state_seen = state.get("auge", {}).get("vistos", {})
    mine = _my_logins(cfg)
    since = (_now().astimezone(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    others = sorted(((max(v for d, v in e["d"].items() if d >= since), login, e)
                     for login, e in state_seen.items()
                     if login not in mine and any(d >= since for d in e["d"])), reverse=True)[:12]
    if not others:
        print("Clips de tendencia: todavía no hay muestras de directos")
        return
    start, end = _iso(_now() - timedelta(hours=24)), _iso(_now())
    pool = []
    for _, login, e in others:
        try:
            clips = tw.clips(e["id"], start, end)
        except Exception:
            traceback.print_exc()
            continue
        pool.append(_clip_items(clips, e.get("nombre", login), e.get("juego", ""), 2))
    # primero el mejor de cada streamer, luego el segundo
    cands = sorted([p[0] for p in pool if p], key=lambda m: m["views"], reverse=True)
    cands += sorted([p[1] for p in pool if len(p) > 1], key=lambda m: m["views"], reverse=True)
    cands = cands[: int(cfg.get("tendencia_candidatos", 8))]
    if not cands:
        print("Clips de tendencia: no hay clips en las últimas 24 h")
        return
    work = OUT / f"tendencia-{_today()}"
    work.mkdir(parents=True, exist_ok=True)
    scored = []
    for i, m in enumerate(cands, 1):
        try:
            scored.append(_evaluate(m, i, work, cfg, tg, "Tendencia"))
        except Exception:
            traceback.print_exc()
    min_score = cfg.get("puntuacion_minima", 7)
    best = sorted([m for m in scored if m["score"] >= min_score and not m["riesgo"]],
                  key=lambda m: m["score"], reverse=True)[: int(cfg.get("tendencia_max", 3))]
    tg.text(f"🌍 Clips de tendencia de hoy (streamers que no sigues): he revisado {len(scored)}, "
            f"te mando {len(best)}. Son solo para ti: no se publican.")
    for i, m in enumerate(best, 1):
        try:
            try:
                hk = ai.hook(cfg.get("modelo_ganchos", ""), m["login"], m["title"], m["words"],
                             m["que_pasa"], m["frames"])
            except Exception:
                hk = {"gancho": ai.fallback_hook(m["title"]), "descripcion": m["title"], "hashtags": []}
            final = _shrink(_render(m, work / f"tendencia_{i:02d}.mp4", cfg,
                                    hk.get("gancho") if cfg.get("gancho", True) else None,
                                    cfg.get("segundos_gancho", 3)))
            tg.video(final, f"🌍 {m['login']} · {hk.get('gancho', '')}\n\n⭐ {m['score']:g}/10 · {m['motivo']}\n"
                            f"👀 {m['views']} visitas en Twitch\n⏸️ No se publica (clip de tendencia)\n🔗 {m['url']}")
        except Exception:
            traceback.print_exc()


# ---------------------------------------------------------------- recopilatorio semanal

def recopilatorio(cfg, tw, tg, state):
    if cfg.get("modelo_gemini"):
        import os
        os.environ.setdefault("GEMINI_MODEL", str(cfg["modelo_gemini"]))
    if not ai.enabled():
        tg.text("⏸️ Recopilatorio semanal: sin IA no lo hago (no publico nada sin nota).")
        return
    logins = sorted(_my_logins(cfg))
    users = tw.users(logins)
    start, end = _iso(_now() - timedelta(days=7)), _iso(_now())
    cands = []
    for login in logins:
        u = users.get(login)
        if not u:
            continue
        try:
            cands += _clip_items(tw.clips(u["id"], start, end), u.get("display_name", login), "", 2)
        except Exception:
            traceback.print_exc()
    if not cands:
        tg.text("😐 Recopilatorio semanal: no hay clips de tus streamers esta semana.")
        return
    work = OUT / f"recopilatorio-{_today()}"
    work.mkdir(parents=True, exist_ok=True)
    scored = []
    for i, m in enumerate(cands, 1):
        try:
            scored.append(_evaluate(m, i, work, cfg, tg, "Recopilatorio"))
        except Exception:
            traceback.print_exc()

    min_score = cfg.get("puntuacion_minima", 7)
    per_clip = float(cfg.get("recopilatorio_max_por_clip", 30))
    max_total = float(cfg.get("recopilatorio_max_segundos", 170))
    good = sorted([m for m in scored if m["score"] >= min_score and not m["riesgo"]],
                  key=lambda m: (m["score"], m["views"]), reverse=True)
    for m in good:
        m["end"] = min(m["end"], m["start"] + per_clip)
    # primero el mejor de cada streamer, luego los segundos, hasta llenar el tiempo
    firsts, seconds, used = [], [], set()
    for m in good:
        (seconds if m["login"] in used else firsts).append(m)
        used.add(m["login"])
    chosen, total = [], 0.0
    for m in firsts + seconds:
        d = m["end"] - m["start"]
        if total + d <= max_total and len(chosen) < 8:
            chosen.append(m)
            total += d
    if len(chosen) < 3 or total < 45:
        tg.text(f"😐 Recopilatorio semanal: solo {len(chosen)} clips llegan al {min_score}/10 "
                f"({total:.0f} s). Esta semana no lo hago.")
        return
    # el mejor abre, el segundo mejor cierra (para que se vea hasta el final)
    chosen.sort(key=lambda m: m["score"], reverse=True)
    order = [chosen[0]] + chosen[2:] + [chosen[1]]

    parts = []
    for i, m in enumerate(order, 1):
        hook_text = cfg.get("recopilatorio_titulo", "Lo mejor de la semana en Twitch") if i == 1 else m["login"]
        try:
            parts.append(_render(m, work / f"parte_{i:02d}.mp4", cfg, hook_text, 3 if i == 1 else 1.5))
        except Exception:
            traceback.print_exc()
    if len(parts) < 3:
        tg.text("⚠️ Recopilatorio semanal: no he podido montar suficientes partes. Mira el log en GitHub.")
        return
    listing = work / "lista.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    final = work / f"recopilatorio_{_today()}.mp4"
    render.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(final)])
    final = _shrink(final)

    names = list(dict.fromkeys(m["login"] for m in order))
    tags = " ".join(dict.fromkeys("#" + t.lstrip("#").replace(" ", "").lower() for t in
                    ["recopilatorio", "twitch", "clips"] + names + cfg.get("hashtags", [])))
    caption = f"{cfg.get('recopilatorio_titulo', 'Lo mejor de la semana en Twitch')} 🔥\n\nCon {', '.join(names)}\n\n{tags}"
    status, buttons = "", None
    if publisher.enabled(cfg):
        try:
            url = publisher.upload(final)
            if cfg.get("aprobar_antes", False):
                pid = uuid.uuid4().hex[:10]
                state.setdefault("pendientes", {})[pid] = {
                    "url": url, "caption": caption, "login": "recopilatorio", "creado": _iso(_now())}
                buttons = [{"text": "✅ Publicar", "callback_data": f"ok:{pid}"},
                           {"text": "❌ Descartar", "callback_data": f"no:{pid}"}]
                status = "👀 Pendiente de tu aprobación: pulsa un botón\n"
            else:
                when = publisher.schedule(url, caption, state, cfg)
                status = (f"📅 Programado en TikTok: {when.strftime('%d/%m %H:%M')}\n" if when
                          else "⏸️ La cola de TikTok está llena, no lo he programado\n")
        except Exception as e:
            traceback.print_exc()
            status = f"⚠️ No se ha podido programar: {str(e)[:150]}\n"
    lines = "\n".join(f"· {m['login']}: {m['score']:g}/10, {m['que_pasa']}" for m in order)
    tg.video(final, f"🏆 {caption}\n\n{status}{len(order)} clips, {total:.0f} s\n{lines}", buttons)
