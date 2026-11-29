"""Vigila streamers de Twitch y, cuando acaba un directo, genera clips verticales.

Uso:
  python src/main.py check     -> mira quién está en directo y apunta los directos que han acabado
  python src/main.py process   -> genera y envía los clips de los directos pendientes
"""
import json
import os
import shutil
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

import moments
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

    save_state(state)
    set_output("work", "true" if pending else "false")


def process_job(job, cfg, tw, tg):
    login = job["login"]
    scfg = next((s for s in cfg["streamers"] if s["login"].lower() == login), {})
    max_clips = cfg.get("max_clips_por_stream", 8)
    max_dur = cfg.get("duracion_max", 59)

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

    peaks = []
    if vod_ok and cfg.get("usar_chat", True):
        samples = sample_chat(vod["id"], vod_dur)
        print(f"Chat: {len(samples)} muestras")
        peaks = moments.chat_peaks(samples, cfg["keywords"], n=max_clips)

    chosen = moments.pick(clips, peaks, max_clips, max_dur)
    hours = f"{vod_dur // 3600}h{vod_dur % 3600 // 60:02d}" if vod_dur else ""
    tg.text(f"🔴 {login} ha terminado el directo {hours}\n"
            f"Preparando {len(chosen)} clips ({len(clips)} clips de espectadores, {len(peaks)} picos de chat)")
    if not chosen:
        return

    work = OUT / f"{login}-{job['ended_at'][:10]}"
    work.mkdir(parents=True, exist_ok=True)
    for i, m in enumerate(chosen, 1):
        try:
            raw = work / f"{i:02d}_raw.mp4"
            if m["kind"] == "clip":
                render.download(m["url"], raw)
                source, info = m["url"], f"👀 {m['views']} vistas en Twitch · {m['title']}"
            else:
                render.download(vod["url"], raw, m["start"], m["end"])
                t = int(m["start"])
                source = f"{vod['url']}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s"
                info = f"💬 Pico de chat (puntuación {m['score']})"
            ass = None
            if cfg.get("subtitulos", True):
                words = render.transcribe(raw, cfg.get("idioma", "es"), cfg.get("modelo_whisper", "small"))
                if words:
                    ass = work / f"{i:02d}.ass"
                    render.write_ass(words, ass)
            final = work / f"{login}_{i:02d}.mp4"
            render.vertical(raw, final, max_dur, scfg.get("facecam"), ass)
            if final.stat().st_size > 48 * 1024 * 1024:  # límite de Telegram: 50 MB
                small = work / f"{login}_{i:02d}_s.mp4"
                render.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(final), "-c:v", "libx264",
                            "-crf", "30", "-preset", "veryfast", "-c:a", "copy", str(small)])
                final = small
            tags = " ".join(f"#{t}" for t in [login, "twitch", "clips", "streamer"] + cfg.get("hashtags", []))
            tg.video(final, f"🎬 {login} · clip {i}/{len(chosen)}\n{info}\n🔗 {source}\n\n{tags}")
            raw.unlink(missing_ok=True)
        except Exception:
            traceback.print_exc()
            tg.text(f"⚠️ No he podido hacer el clip {i} de {login}")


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
            process_job(job, cfg, tw, tg)
        except Exception:
            traceback.print_exc()
            job["attempts"] = job.get("attempts", 0) + 1
            if job["attempts"] < 2:
                remaining.append(job)
            else:
                tg.text(f"⚠️ No he podido procesar el directo de {job['login']}. Mira el log en GitHub.")
        state["pending"] = remaining + pending[pending.index(job) + 1:]
        save_state(state)
    state["pending"] = remaining
    save_state(state)


if __name__ == "__main__":
    {"check": check, "process": process}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
