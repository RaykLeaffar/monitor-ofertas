"""Envio para o Telegram: destinos (LISTA e RADAR), botões, mensagem fixada e leitura dos cliques."""
import json
import os
import sys
import time

import requests

# Botões de cada tipo de alerta. O callback leva "<ação>:<id do alerta>".
BOTOES = {
    "lista": [("✅ Vi", "vi"), ("❌ Não quero", "nq"), ("🛒 Comprei", "cp")],
    "viagem": [("✅ Vi", "vi"), ("❌ Não quero", "nq"), ("✈️ Já comprei", "jc")],
    "radar": [("🛒 Comprei", "cp"), ("❌ Não quero", "nq")],
    "depois_vi": [("🛒 Comprei", "cp")],
    "depois_vi_viagem": [("✈️ Já comprei", "jc")],
}


def teclado(tipo: str | None, aid: str | None):
    if not tipo or not aid:
        return None
    return {"inline_keyboard": [[{"text": t, "callback_data": f"{a}:{aid}"} for t, a in BOTOES[tipo]]]}


class Notificador:
    def __init__(self, simular: bool):
        # strip(): um espaço ou quebra de linha no segredo fazia todo clique parecer "de outra conversa"
        self.token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() or None
        self.chats = {"lista": (os.environ.get("TELEGRAM_CHAT_ID") or "").strip() or None,
                      "radar": (os.environ.get("TELEGRAM_RADAR_CHAT_ID") or "").strip() or None}
        self.simular = simular or not (self.token and self.chats["lista"])
        self.enviadas = []   # textos, na ordem (usado nos testes e no modo simulação)
        self.envios = []     # detalhes: destino, botões, fixar

    @property
    def chat(self):
        return self.chats["lista"]

    def chat_de(self, destino: str) -> str | None:
        return self.chats.get(destino) or self.chats["lista"]

    def _post(self, metodo: str, payload: dict, tentativas: int = 1):
        """Chama a API do bot. Retorna o JSON de resposta ou None. Nunca levanta exceção."""
        for i in range(tentativas):
            try:
                r = requests.post(f"https://api.telegram.org/bot{self.token}/{metodo}", json=payload, timeout=20)
                if r.ok:
                    try:
                        return r.json()
                    except Exception:  # noqa: BLE001 - resposta sem JSON ainda é sucesso
                        return {"ok": True}
                # esperados: o clique só é lido até 10 min depois, e o mesmo botão tocado várias vezes
                if not any(t in r.text for t in ("query is too old", "message is not modified")):
                    print(f"Telegram recusou {metodo} ({r.status_code}): {r.text[:200]}", file=sys.stderr)
                if r.status_code == 429:
                    espera = r.json().get("parameters", {}).get("retry_after", 5)
                elif r.status_code >= 500:
                    espera = 3 * (i + 1)
                else:
                    return None  # erro de token/chat/HTML: repetir não resolve
            except requests.RequestException as erro:
                # só o tipo do erro: a mensagem do requests pode conter a URL com o token
                print(f"Falha de rede no Telegram ({metodo}, {type(erro).__name__}), tentativa {i + 1}",
                      file=sys.stderr)
                espera = 3 * (i + 1)
            if i + 1 < tentativas:
                time.sleep(min(espera, 30))
        return None

    def enviar(self, msg: str, destino: str = "lista", botoes: str | None = None, aid: str | None = None,
               fixar: bool = False, tentativas: int = 3):
        """Manda a mensagem. Retorna o message_id (ou True) se chegou, False se não chegou."""
        self.enviadas.append(msg)
        self.envios.append({"destino": destino, "msg": msg, "botoes": botoes, "fixar": fixar})
        if self.simular:
            extra = f" [botões: {botoes}]" if botoes else ""
            print(f"----- [simulação: {destino}{extra}] -----\n{msg}\n", flush=True)
            return True
        payload = {"chat_id": self.chat_de(destino), "text": msg, "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        kb = teclado(botoes, aid)
        if kb:
            payload["reply_markup"] = kb
        resp = self._post("sendMessage", payload, tentativas)
        if resp is None:
            return False
        msg_id = (resp.get("result") or {}).get("message_id") if isinstance(resp, dict) else None
        if fixar and msg_id:
            self._post("pinChatMessage", {"chat_id": payload["chat_id"], "message_id": msg_id,
                                          "disable_notification": True})
        return msg_id or True

    # ---- leitura dos cliques e comandos ----

    def atualizacoes(self, offset: int | None) -> list:
        if self.simular:
            return []
        payload = {"timeout": 0, "allowed_updates": ["message", "callback_query", "my_chat_member"]}
        if offset:
            payload["offset"] = offset
        resp = self._post("getUpdates", payload)
        return (resp or {}).get("result", []) if isinstance(resp, dict) else []

    def responder_clique(self, callback_id: str, texto: str):
        if not self.simular:
            self._post("answerCallbackQuery", {"callback_query_id": callback_id, "text": texto})

    def trocar_botoes(self, chat_id, msg_id, tipo: str | None, aid: str | None):
        if self.simular or not msg_id:
            return
        self._post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg_id,
                                              "reply_markup": teclado(tipo, aid) or {"inline_keyboard": []}})

    def desafixar(self, chat_id, msg_id):
        if not self.simular and msg_id:
            self._post("unpinChatMessage", {"chat_id": chat_id, "message_id": msg_id})


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
