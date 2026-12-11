"""Vigila streamers de Twitch y, cuando acaba un directo, genera clips verticales.

Uso:
  python src/main.py check     -> mira quién está en directo y apunta los directos que han acabado
  python src/main.py process   -> genera y envía los clips de los directos pendientes
                                  (y las tareas extra: tendencias diarias y recopilatorio semanal)
"""
import json
import os
import shutil
import sys
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

sys.stdout.reconfigure(line_buffering=True)  # que el registro de GitHub se vea al momento

import ai
import extras
import moments
import publisher
import render
from telegram import Telegram
from twitch_api import Twitch, parse_duration, sample_chat

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state.json"
OUT = ROOT / "output"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state):
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def set_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{key}={value}\n")
    print(f"{key}={value}")


def config():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    kw_file = ROOT / "keywords.txt"
    cfg["keywords"] = [
        l.strip() for l in kw_file.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.startswith("#")
    ] if kw_file.exists() else []
    return cfg


def twitch():
    return Twitch(os.environ["TWITCH_CLIENT_ID"], os.environ["TWITCH_CLIENT_SECRET"])


def check():
    cfg, state, tw = config(), load_state(), twitch()
    logins = [s["login"].lower() for s in cfg["streamers"]]
    users = tw.users(logins)
    live = tw.live_streams([u["id"] for u in users.values()])
    pending = state.setdefault("pending", [])
    streamers = state.setdefault("streamers", {})

    for login in logins:
        u = users.get(login)
        if not u:
            print(f"Aviso: no encuentro el canal '{login}' en Twitch")
            continue
        st = streamers.setdefault(login, {"live": False})
        s = live.get(u["id"])
        if s:
            if not st["live"]:
                print(f"{login} ha empezado directo: {s.get('title', '')}")
            st.update(live=True, started_at=s["started_at"], user_id=u["id"], game=s.get("game_name", ""))
        elif st["live"]:
            print(f"{login} ha terminado el directo")
            pending.append({
                "login": login, "user_id": u["id"],
                "started_at": st.get("started_at"), "ended_at": now_iso(), "attempts": 0,
                "game": st.get("game", ""),
            })
            st["live"] = False

    test = (os.environ.get("TEST_STREAMER") or "").strip().lower()
    if test:
        u = tw.users([test]).get(test)
        vod = u and tw.latest_vod(u["id"])
        if vod:
            start = vod["created_at"]
            end = datetime.fromisoformat(start.replace("Z", "+00:00")) + timedelta(
                seconds=parse_duration(vod["duration"]))
            pending.append({
                "login": test, "user_id": u["id"], "started_at": start,
                "ended_at": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "attempts": 0, "test": True,
            })
            print(f"Prueba: procesaré el último VOD de {test}")
        else:
            print(f"Prueba: no encuentro VOD de '{test}'")

    try:
        extras.sample(tw, state, cfg)
    except Exception:
        traceback.print_exc()
    try:
        extras.due(state, cfg, pending, (os.environ.get("TEST_EXTRA") or "").strip().lower())
    except Exception:
        traceback.print_exc()

    try:
        approvals(state, cfg)
    except Exception:
        traceback.print_exc()
    save_state(state)
    set_output("work", "true" if pending else "false")


def approvals(state, cfg):
    """Mira si has pulsado ✅ o ❌ en Telegram y programa o descarta esos clips."""
    pend = state.get("pendientes") or {}
    extras.expire_proposals(state)
    proposals = state.get("auge", {}).get("propuestas") or {}
    if (not pend and not proposals) or not state.get("telegram_chat_id") \
            or not os.environ.get("TELEGRAM_BOT_TOKEN"):
        return
    tg = Telegram(os.environ["TELEGRAM_BOT_TOKEN"], state["telegram_chat_id"])
    presses, state["tg_offset"] = tg.button_presses(state.get("tg_offset"))
    for cq in presses:
        msg = cq.get("message") or {}
        if msg.get("chat", {}).get("id") != state["telegram_chat_id"]:
            continue
        action, _, pid = (cq.get("data") or "").partition(":")
        if action in ("sa", "sn"):  # streamer en auge: añadir / no
            note = extras.handle_streamer_button(action, pid, state)
            print(note)
            tg.answer(cq["id"], note[:190])
            tg.remove_buttons(msg["chat"]["id"], msg["message_id"], note)
            continue
        item = pend.pop(pid, None)
        if not item:
            tg.answer(cq["id"], "Este clip ya no está pendiente")
            continue
        if action == "ok":
            try:
                when = publisher.schedule(item["url"], item["caption"], state, cfg)
                note = (f"✅ Programado en TikTok: {when.strftime('%d/%m %H:%M')}" if when
                        else "⏸️ La cola de TikTok está llena, no lo he programado")
            except Exception as e:
                traceback.print_exc()
                note = f"⚠️ No se ha podido programar ({str(e)[:120]}). Súbelo a mano desde aquí."
        else:
            note = "❌ Descartado, no se publicará"
        print(note)
        tg.answer(cq["id"], note[:190])
        tg.remove_buttons(msg["chat"]["id"], msg["message_id"], note)
    # los que lleven más de 2 días sin respuesta se descartan
    limit = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for pid in [k for k, v in pend.items() if v.get("creado", "") < limit]:
        pend.pop(pid)
    state["pendientes"] = pend


def process_job(job, cfg, tw, tg, state):
    login = job["login"]
    scfg = next((s for s in cfg["streamers"] if s["login"].lower() == login), {})
    max_dur = cfg.get("duracion_max", 59)
    min_score = cfg.get("puntuacion_minima", 7)
    use_ai = ai.enabled()
    if cfg.get("modelo_gemini"):
        os.environ.setdefault("GEMINI_MODEL", str(cfg["modelo_gemini"]))

    vod = tw.latest_vod(job["user_id"])

    def ts(s):
        return datetime.fromisoformat(s.replace("Z", "+00:00"))

    vod_ok = bool(vod) and bool(job.get("started_at")) and abs(
        (ts(vod["created_at"]) - ts(job["started_at"])).total_seconds()) < 900
    vod_dur = parse_duration(vod["duration"]) if vod_ok else 0
    if not vod_ok:
        print("No hay VOD de este directo (puede que el streamer no los guarde). Solo uso clips.")

    clips = tw.clips(job["user_id"], job["started_at"], job["ended_at"])
    print(f"{len(clips)} clips de espectadores")
    samples = sample_chat(vod["id"], vod_dur) if vod_ok and cfg.get("usar_chat", True) else []
    print(f"Chat: {len(samples)} muestras")
    peaks = moments.chat_peaks(samples, cfg["keywords"], n=cfg.get("picos_chat", 6))
    cands = moments.candidates(clips, peaks, cfg.get("candidatos", 20) if use_ai else int(cfg.get("max_por_directo", 6)))
    game = job.get("game", "")

    hours = f"{vod_dur // 3600}h{vod_dur % 3600 // 60:02d}" if vod_dur else ""
    tg.text(f"🔴 {login} ha terminado el directo {hours}\n"
            f"Revisando {len(cands)} momentos ({len(clips)} clips de espectadores, {len(peaks)} picos de chat)"
            + ("" if use_ai else "\n(sin IA: elijo por visitas y uso el título como gancho)"))
    if not cands:
        return

    work = OUT / f"{login}-{job['ended_at'][:10]}"
    work.mkdir(parents=True, exist_ok=True)

    # 1) Descargar, transcribir y puntuar cada candidato
    scored = []
    for i, m in enumerate(cands, 1):
        try:
            raw = work / f"c{i:02d}.mp4"
            if m["kind"] == "clip":
                render.download(m["url"], raw)
                m["source"] = m["url"]
                t0 = m["vod_offset"] or 0
            else:
                render.download(vod["url"], raw, m["start"], m["end"])
                t = int(m["start"])
                m["source"] = f"{vod['url']}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s"
                t0 = m["start"]
            _, _, dur = render.probe(raw)
            m.update(raw=raw, dur=dur)
            try:
                m["faces"] = render.detect_faces(raw)
            except Exception:
                m["faces"] = None
            m["words"] = render.transcribe(raw, cfg.get("idioma", "es"), cfg.get("modelo_whisper", "small")) \
                if cfg.get("subtitulos", True) or use_ai else []
            j = None
            if use_ai:
                m["frames"] = render.frames(raw, int(cfg.get("fotogramas_ia", 10)), work)
                chat = moments.chat_near(samples, t0, t0 + dur)
                try:
                    j = ai.judge(cfg.get("modelo_juez", "claude-haiku-5-5"), login, game, m["title"],
                                 m["views"], dur, m["words"], chat, m["frames"])
                except Exception as e:
                    print(f"La IA ha fallado ({e}). Sigo sin IA para este directo.")
                    tg.text(f"⚠️ La IA ha fallado: {str(e)[:200]}\nSigo sin IA (por visitas).")
                    use_ai = False
            if j:
                print(f"Candidato {i}: {j['puntuacion']}/10 · {j.get('que_pasa', '')}")
                m["riesgo"] = str(j.get("riesgo") or "").strip()
                m.update(score=j["puntuacion"], que_pasa=j.get("que_pasa", ""), motivo=j.get("motivo", ""),
                         start=float(j.get("inicio", 0)), end=float(j.get("fin", dur)))
            else:
                m.update(score=10.0, que_pasa="", motivo="", start=0.0, end=dur)
            m["start"] = min(max(m["start"], 0.0), max(dur - 5, 0.0))
            m["end"] = min(max(m["end"], m["start"] + 5), dur, m["start"] + max_dur)
            scored.append(m)
        except Exception:
            traceback.print_exc()

    per_stream = int(cfg.get("max_por_directo", 6))
    if use_ai:
        good = sorted([m for m in scored if m["score"] >= min_score], key=lambda m: m["score"], reverse=True)
        # máximo N por directo, salvo los 10/10, que entran siempre
        best = good[:per_stream] + [m for m in good[per_stream:] if m["score"] >= 10]
    else:
        best = sorted(scored, key=lambda m: m["views"], reverse=True)[:per_stream]
    if not best:
        tg.text(f"😐 Ningún momento de {login} llega al {min_score}/10. Hoy no hay clips buenos.")
        return

    # Cámara del streamer: se decide mirando todos los clips del directo a la vez
    cams = state.setdefault("camaras", {})
    if scfg.get("facecam"):
        cam = {"kind": "cam", "box": scfg["facecam"], "pos": None}
    else:
        cam = render.stream_facecam([m.get("faces") for m in scored], cams.get(login))
        if cam:
            cams[login] = cam
    print(f"Cámara del directo: {cam}")

    # 2) Montar los mejores con gancho, cámara arriba y gameplay abajo
    ready = []
    for i, m in enumerate(best, 1):
        try:
            hk = None
            if use_ai:
                try:
                    hk = ai.hook(cfg.get("modelo_ganchos", "claude-sonnet-5-5"), login, m["title"],
                                 m["words"], m["que_pasa"], m["frames"])
                except Exception as e:
                    print(f"No he podido escribir el gancho con IA: {e}")
            if not hk:
                hk = {"gancho": ai.fallback_hook(m["title"]), "descripcion": m["title"], "hashtags": []}
            clip_cam = cam
            faces = m.get("faces") or {}
            # si en este clip el streamer sale a pantalla completa (Just Chatting), se usa eso
            if faces.get("groups") and max(g[2] for g in faces["groups"]) > 0.14:
                clip_cam = render.clip_facecam(faces)
            elif not clip_cam:
                clip_cam = render.clip_facecam(faces)
            layout = render.layout_for(clip_cam)
            words = [(s - m["start"], e - m["start"], w) for s, e, w in m["words"]
                     if s >= m["start"] and e <= m["end"]]
            ass = work / f"{login}_{i:02d}.ass"
            render.write_ass(words if cfg.get("subtitulos", True) else [], ass,
                             hook=hk.get("gancho") if cfg.get("gancho", True) else None,
                             hook_secs=cfg.get("segundos_gancho", 3))
            final = work / f"{login}_{i:02d}.mp4"
            render.vertical(m["raw"], final, m["start"], m["end"], layout, ass)
            if final.stat().st_size > 48 * 1024 * 1024:  # límite de Telegram: 50 MB
                small = work / f"{login}_{i:02d}_s.mp4"
                render.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(final), "-c:v", "libx264",
                            "-crf", "30", "-preset", "veryfast", "-c:a", "copy", str(small)])
                final = small
            tags = " ".join(dict.fromkeys("#" + t.lstrip("#").replace(" ", "").lower() for t in
                            [login, "twitch", "clips"] + hk.get("hashtags", []) + cfg.get("hashtags", [])))
            m["final"] = final
            m["post_text"] = f"{hk.get('gancho', '')}\n\n{hk.get('descripcion', '')}\n\n{tags}".strip()
            m["score_line"] = f"⭐ {m['score']:g}/10 · {m['motivo']}\n" if use_ai else f"👀 {m['views']} visitas\n"
            ready.append(m)
        except Exception:
            traceback.print_exc()
            tg.text(f"⚠️ No he podido montar el clip {i} de {login}")

    # 3) Programar en TikTok: de mejor a peor, en las 24 h siguientes al final del directo
    status = {id(m): "" for m in ready}
    buttons = {}
    for m in ready:
        if m.get("riesgo"):
            status[id(m)] += f"🚩 Ojo, la IA avisa de: {m['riesgo']}\n"
    if publisher.enabled(cfg):
        if not use_ai:
            for m in ready:
                status[id(m)] += "⏸️ No publicado: sin la nota de la IA no publico nada solo\n"
        else:
            approve = cfg.get("aprobar_antes", False)
            to_publish = []
            for m in ready:
                if approve:
                    to_publish.append(m)  # todos pasan por tus botones
                elif m.get("riesgo"):
                    status[id(m)] += "🚫 No se publica por precaución (aviso de la IA)\n"
                else:
                    to_publish.append(m)
            if approve:
                for m in to_publish:
                    try:
                        url = publisher.upload(m["final"])
                        pid = uuid.uuid4().hex[:10]
                        state.setdefault("pendientes", {})[pid] = {
                            "url": url, "caption": m["post_text"], "login": login, "creado": now_iso()}
                        buttons[id(m)] = [{"text": "✅ Publicar", "callback_data": f"ok:{pid}"},
                                          {"text": "❌ Descartar", "callback_data": f"no:{pid}"}]
                        status[id(m)] += "👀 Pendiente de tu aprobación: pulsa un botón\n"
                    except Exception as e:
                        traceback.print_exc()
                        status[id(m)] += f"⚠️ No se ha podido preparar para TikTok: {str(e)[:150]}\n"
            else:
                ended = datetime.fromisoformat(job["ended_at"].replace("Z", "+00:00"))
                now = datetime.now(timezone.utc)
                hours = float(cfg.get("plazo_horas", 24))
                deadline = ended + timedelta(hours=hours)
                if deadline < now + timedelta(hours=1):  # directos antiguos (pruebas)
                    deadline = now + timedelta(hours=hours)
                slots = publisher.plan_slots(state, cfg, len(to_publish), deadline)
                print(f"Huecos para {len(to_publish)} clips: {[t.isoformat() for t in slots]}")
                for m, slot in zip(to_publish, slots):  # el mejor se queda el primer hueco
                    try:
                        when = publisher.schedule_at(publisher.upload(m["final"]), m["post_text"], state, slot)
                        status[id(m)] += f"📅 Programado en TikTok: {when.strftime('%d/%m %H:%M')}\n"
                    except Exception as e:
                        traceback.print_exc()
                        status[id(m)] += f"⚠️ No se ha podido programar: {str(e)[:150]}\n"
                for m in to_publish[len(slots):]:
                    status[id(m)] += "⏸️ No cabe en las próximas 24 h (cola de TikTok llena)\n"
            save_state(state)

    for m in ready:
        st = status[id(m)]
        print(st.strip())
        if cfg.get("enviar_telegram", True) or id(m) in buttons:
            tg.video(m["final"], f"🎬 {m['post_text']}\n\n{st}{m['score_line']}🔗 {m['source']}", buttons.get(id(m)))
        elif st:
            tg.text(f"🎬 {login}: {m['post_text'][:80]}\n{st}")


def process():
    cfg, state = config(), load_state()
    pending = state.get("pending", [])
    if not pending:
        return
    tw = twitch()
    tg = Telegram(os.environ["TELEGRAM_BOT_TOKEN"], state.get("telegram_chat_id"))
    state["telegram_chat_id"] = tg.chat_id
    remaining = []
    for job in pending:
        try:
            if job.get("type") == "descubrir":
                extras.descubrir(cfg, tw, tg, state)
            elif job.get("type") == "recopilatorio":
                extras.recopilatorio(cfg, tw, tg, state)
            else:
                process_job(job, cfg, tw, tg, state)
        except Exception:
            traceback.print_exc()
            job["attempts"] = job.get("attempts", 0) + 1
            if job["attempts"] < 2:
                remaining.append(job)
            else:
                what = {"descubrir": "la búsqueda diaria de tendencias",
                        "recopilatorio": "el recopilatorio semanal"}.get(job.get("type"),
                                                                         f"el directo de {job['login']}")
                tg.text(f"⚠️ No he podido hacer {what}. Mira el log en GitHub.")
        state["pending"] = remaining + pending[pending.index(job) + 1:]
        save_state(state)
    state["pending"] = remaining
    save_state(state)


if __name__ == "__main__":
    {"check": check, "process": process}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
