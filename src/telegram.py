"""Envío de avisos y vídeos al móvil con un bot de Telegram."""
import requests


class Telegram:
    def __init__(self, token, chat_id=None):
        self.base = f"https://api.telegram.org/bot{token.strip()}"
        self.chat_id = chat_id or self._discover_chat()

    def _discover_chat(self):
        """Busca el chat de quien escribió al bot (hay que escribirle 'hola' antes)."""
        r = requests.get(f"{self.base}/getUpdates", timeout=20).json()
        if not r.get("ok"):
            raise RuntimeError(f"Telegram rechaza el token ({r.get('description')}). Revisa el secreto TELEGRAM_BOT_TOKEN.")
        for upd in reversed(r.get("result", [])):
            msg = upd.get("message") or upd.get("edited_message")
            if msg:
                return msg["chat"]["id"]
        raise RuntimeError("No encuentro tu chat: escribe 'hola' a tu bot de Telegram y vuelve a probar.")

    def text(self, msg):
        requests.post(
            f"{self.base}/sendMessage",
            data={"chat_id": self.chat_id, "text": msg, "disable_web_page_preview": True},
            timeout=30,
        )

    def video(self, path, caption):
        with open(path, "rb") as f:
            r = requests.post(
                f"{self.base}/sendVideo",
                data={"chat_id": self.chat_id, "caption": caption[:1000], "supports_streaming": True},
                files={"video": f},
                timeout=300,
            )
        if not r.ok:
            print("Telegram error:", r.text[:300])
        return r.ok
