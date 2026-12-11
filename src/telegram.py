"""Envío de avisos y vídeos al móvil con un bot de Telegram."""
import json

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

    def text_buttons(self, msg, buttons):
        requests.post(
            f"{self.base}/sendMessage", timeout=30,
            data={"chat_id": self.chat_id, "text": msg, "disable_web_page_preview": True,
                  "reply_markup": json.dumps({"inline_keyboard": [buttons]})},
        )

    def video(self, path, caption, buttons=None):
        data = {"chat_id": self.chat_id, "caption": caption[:1000], "supports_streaming": True}
        if buttons:
            data["reply_markup"] = json.dumps({"inline_keyboard": [buttons]})
        with open(path, "rb") as f:
            r = requests.post(f"{self.base}/sendVideo", data=data, files={"video": f}, timeout=300)
        if not r.ok:
            print("Telegram error:", r.text[:300])
        return r.ok

    def button_presses(self, offset):
        """Botones pulsados desde la última vez. Devuelve (lista, nuevo_offset)."""
        r = requests.get(f"{self.base}/getUpdates", timeout=20,
                         params={"offset": offset, "allowed_updates": json.dumps(["callback_query"])}).json()
        presses, new_offset = [], offset
        for upd in r.get("result", []):
            new_offset = upd["update_id"] + 1
            cq = upd.get("callback_query")
            if cq:
                presses.append(cq)
        return presses, new_offset

    def answer(self, callback_id, text):
        requests.post(f"{self.base}/answerCallbackQuery", timeout=20,
                      data={"callback_query_id": callback_id, "text": text})

    def remove_buttons(self, chat_id, message_id, note):
        requests.post(f"{self.base}/editMessageReplyMarkup", timeout=20,
                      data={"chat_id": chat_id, "message_id": message_id, "reply_markup": json.dumps({})})
        requests.post(f"{self.base}/sendMessage", timeout=20,
                      data={"chat_id": chat_id, "text": note, "reply_to_message_id": message_id})
