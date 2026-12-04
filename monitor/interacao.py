"""Alertas com botões, repetição até o "✅ Vi", comandos do bot e "vigiar o que comprei" (7 dias)."""
import hashlib
import html
import re
from datetime import datetime, timedelta, timezone

from . import preco, texto

BRT = timezone(timedelta(hours=-3))
REPETIR_A_CADA = timedelta(minutes=14)   # o cron roda a cada 10 min: na prática, a cada ~20 min
MAX_REPETICOES = 3
PRAZO_COMPRA = timedelta(days=7)


def agora():
    return datetime.now(timezone.utc)


def novo_id(*partes) -> str:
    return hashlib.sha1("|".join(map(str, partes)).encode()).hexdigest()[:10]


# ---------------- registro dos alertas ----------------

def alertar(estado, notif, msg: str, *, chave: str, tipo: str = "lista", destino: str = "lista",
            ativo_ate: datetime | None = None, dados: dict | None = None, repetir: bool = True) -> bool:
    """Manda um alerta com botões e guarda o que precisa para repetir e para o "🛒 Comprei"."""
    aid = novo_id(chave, agora().isoformat())
    fixar = destino == "lista"
    r = notif.enviar(msg, destino=destino, botoes=tipo, aid=aid, fixar=fixar)
    if not r:
        return False
    estado.setdefault("alertas", {})[aid] = {
        "chave": chave, "tipo": tipo, "destino": destino, "msg": msg,
        "ids": [r] if isinstance(r, int) and not isinstance(r, bool) else [],
        "enviado": agora().isoformat(), "ultimo": agora().isoformat(), "rep": 0,
        "status": "pendente" if (repetir and destino == "lista") else "enviado",
        "ativo_ate": ativo_ate.isoformat() if ativo_ate else None,
        **(dados or {}),
    }
    return True


def renovar(estado, chave: str, ativo_ate: datetime):
    """A mesma oferta apareceu de novo: continua ativa (vale para repetir o alerta)."""
    for a in estado.get("alertas", {}).values():
        if a.get("chave") == chave:
            a["ativo_ate"] = max(a.get("ativo_ate") or "", ativo_ate.isoformat())


def ignorado(estado, chave_produto: str) -> bool:
    ate = estado.get("ignorados", {}).get(chave_produto)
    return bool(ate and ate >= agora().isoformat())


def repetir_pendentes(estado, notif):
    for aid, a in estado.get("alertas", {}).items():
        if a.get("status") != "pendente" or a.get("rep", 0) >= MAX_REPETICOES:
            continue
        if agora() - datetime.fromisoformat(a["ultimo"]) < REPETIR_A_CADA:
            continue
        if a.get("ativo_ate") and a["ativo_ate"] < agora().isoformat():
            a["status"] = "expirado"
            continue
        n = a.get("rep", 0) + 1
        r = notif.enviar(f"🔁 <b>Lembrete {n}/{MAX_REPETICOES}</b> (toque em ✅ Vi para parar)\n" + a["msg"],
                         destino=a.get("destino", "lista"), botoes=a["tipo"], aid=aid, fixar=True)
        if r:
            a["rep"], a["ultimo"] = n, agora().isoformat()
            if isinstance(r, int) and not isinstance(r, bool):
                a.setdefault("ids", []).append(r)


# ---------------- cliques e comandos ----------------

AJUDA = ("🤖 <b>Comandos</b>\n"
         "/comprei &lt;link ou nome&gt; &lt;preço pago&gt; — vigio o preço por 7 dias "
         "(prazo de arrependimento)\n"
         "/compras — o que estou vigiando\n"
         "Nos alertas: ✅ Vi para de repetir · ❌ Não quero não avisa mais desta oferta · "
         "🛒 Comprei / ✈️ Já comprei liga a vigília de 7 dias.")


def _preco_txt(s: str) -> float | None:
    s = s.replace("R$", "").strip()
    try:
        return texto.to_float(s)
    except ValueError:
        return None


def registrar_compra(estado, *, nome: str, pago: float, item_id=None, loja=None, link=None, termo=None,
                     tipo="produto", rota=None) -> dict:
    inicio = agora()
    c = {"nome": nome, "pago": pago, "item_id": item_id, "loja": loja, "link": link, "termo": termo,
         "tipo": tipo, "rota": rota, "inicio": inicio.isoformat(), "fim": (inicio + PRAZO_COMPRA).isoformat(),
         "menor": None, "avisos": [], "encerrada": False}
    estado.setdefault("compras", {})[novo_id(nome, inicio.isoformat())] = c
    return c


def _msg_compra(c) -> str:
    fim = datetime.fromisoformat(c["fim"]).astimezone(BRT).strftime("%d/%m")
    limite = preco.brl(limite_queda(c["pago"]))
    if c["tipo"] == "viagem":
        return (f"✈️ Anotado: <b>{html.escape(c['nome'])}</b> comprado por {preco.brl(c['pago'])}. "
                f"Paro os alertas desta rota e, até {fim}, aviso se aparecer por {limite} ou menos. "
                "Passagem e pacote não têm o direito de arrependimento de 7 dias: confira a regra de "
                "remarcação/cancelamento da tarifa.")
    return (f"🛒 Anotado: <b>{html.escape(c['nome'])}</b> por {preco.brl(c['pago'])}. Até {fim} "
            f"(prazo de arrependimento) aviso se o preço final ficar em {limite} ou menos.")


def limite_queda(pago: float) -> float:
    return round(pago - max(30.0, pago * 0.05), 2)


def processar_atualizacoes(estado, notif, cfg_itens: list):
    meta = estado.setdefault("telegram", {})
    ups = notif.atualizacoes(meta.get("offset"))
    permitidos = {str(c).strip() for c in notif.chats.values() if c}
    conta = {"cliques": 0, "aplicados": 0, "outro_chat": 0, "sem_alerta": 0, "mensagens": 0}
    for up in ups:
        meta["offset"] = up["update_id"] + 1
        if "callback_query" in up:
            conta["cliques"] += 1
            q = up["callback_query"]
            chat_id = str(((q.get("message") or {}).get("chat") or {}).get("id")).strip()
            # o clique vale se veio da conversa da LISTA/RADAR ou de quem é o dono da conversa
            de_quem = str((q.get("from") or {}).get("id")).strip()
            if chat_id not in permitidos and de_quem not in permitidos:
                conta["outro_chat"] += 1
                continue
            acao, _, aid = (q.get("data") or "").partition(":")
            a = estado.get("alertas", {}).get(aid)
            msg_id = (q.get("message") or {}).get("message_id")
            if not a:
                conta["sem_alerta"] += 1
                notif.responder_clique(q["id"], "Este alerta já saiu do histórico (mais de 8 dias).")
                continue
            conta["aplicados"] += 1
            notif.responder_clique(q["id"], _clique(estado, notif, a, acao, chat_id, msg_id, aid))
        elif "my_chat_member" in up:
            chat = up["my_chat_member"].get("chat") or {}
            novo = (up["my_chat_member"].get("new_chat_member") or {}).get("status")
            if chat.get("type") in ("group", "supergroup") and novo in ("member", "administrator")                     and str(chat.get("id")) not in permitidos:
                notif.enviar(f"👋 O bot entrou no grupo <b>{html.escape(chat.get('title') or '')}</b>. "
                             f"Para os alertas do RADAR irem para lá, o número do grupo é "
                             f"<code>{chat.get('id')}</code> (segredo TELEGRAM_RADAR_CHAT_ID no GitHub).")
        elif "message" in up:
            m = up["message"]
            conta["mensagens"] += 1
            if str(m.get("chat", {}).get("id")).strip() != str(notif.chat).strip():
                continue
            _comando(estado, notif, (m.get("text") or "").strip(), cfg_itens)
    if ups:
        # sem números de conversa no log: o repositório é público
        print(f"[telegram] {len(ups)} atualizações · cliques {conta['cliques']} (aplicados {conta['aplicados']}, "
              f"de outra conversa {conta['outro_chat']}, alerta fora do histórico {conta['sem_alerta']}) · "
              f"mensagens {conta['mensagens']}")


def _clique(estado, notif, a, acao, chat_id, msg_id, aid) -> str:
    for mid in a.get("ids", []):
        notif.desafixar(chat_id, mid)
    viagem = a["tipo"] == "viagem"
    if acao == "vi":
        a["status"] = "visto"
        notif.trocar_botoes(chat_id, msg_id, "depois_vi_viagem" if viagem else "depois_vi", aid)
        return "✅ Ok, parei de repetir."
    if acao == "nq":
        a["status"] = "ignorado"
        if a.get("chave_produto"):
            estado.setdefault("ignorados", {})[a["chave_produto"]] = (agora() + timedelta(days=7)).isoformat()
        notif.trocar_botoes(chat_id, msg_id, None, None)
        return "❌ Ok, não aviso mais desta oferta."
    if acao in ("cp", "jc"):
        a["status"] = "comprado"
        c = registrar_compra(estado, nome=a.get("nome", "produto"), pago=float(a.get("preco") or 0),
                             item_id=a.get("item_id"), loja=a.get("loja"), link=a.get("link"),
                             termo=a.get("termo"), tipo="viagem" if acao == "jc" else "produto",
                             rota=a.get("rota"))
        if acao == "jc" and a.get("rota"):
            estado.setdefault("viagens_compradas", {})[a["rota"]] = agora().isoformat()
        notif.trocar_botoes(chat_id, msg_id, None, None)
        notif.enviar(_msg_compra(c))
        return "Anotado!"
    return ""


def _comando(estado, notif, txt: str, cfg_itens: list):
    if not txt.startswith("/"):
        return
    cmd, _, resto = txt.partition(" ")
    cmd = cmd.split("@")[0].lower()
    if cmd in ("/start", "/ajuda", "/help"):
        notif.enviar(AJUDA)
    elif cmd == "/compras":
        ativas = [c for c in estado.get("compras", {}).values() if not c.get("encerrada")]
        if not ativas:
            notif.enviar("Nenhuma compra sendo vigiada agora.")
        else:
            notif.enviar("🛒 <b>Vigiando</b>\n" + "\n".join(
                f"• {html.escape(c['nome'])}: pago {preco.brl(c['pago'])}, aviso a partir de "
                f"{preco.brl(limite_queda(c['pago']))}, até "
                f"{datetime.fromisoformat(c['fim']).astimezone(BRT).strftime('%d/%m')}"
                + (f" · menor visto {preco.brl(c['menor']['preco'])}" if c.get("menor") else "")
                for c in ativas))
    elif cmd == "/comprei":
        m = re.match(r"(.+?)\s+(?:R\$\s*)?(\d[\d.,]*)\s*$", resto.strip())
        pago = _preco_txt(m[2]) if m else None
        if not m or not pago:
            notif.enviar("Não entendi. Use: /comprei &lt;link ou nome do produto&gt; &lt;preço pago&gt;\n"
                         "Ex.: /comprei Air Fryer Philips XL 549,90")
            return
        alvo = m[1].strip()
        link = alvo if alvo.startswith("http") else None
        nome = alvo if not link else (texto.NOMES_LOJA.get(texto.loja_canonica(alvo) or "", "") + " " + alvo)[:80]
        item = next((i for i in cfg_itens if not link and _casa_nome(i, alvo)), None)
        c = registrar_compra(estado, nome=item["nome"] if item else nome.strip(), pago=pago,
                             item_id=item["id"] if item else None, link=link,
                             loja=texto.loja_canonica(link) if link else None, termo=None if link else alvo)
        aviso = ("" if not link else "\nComo mandou só o link, vigio a página da loja (se ela deixar ler). "
                 "Para vigiar em todas as lojas, mande também o nome: /comprei &lt;nome&gt; &lt;preço&gt;")
        notif.enviar(_msg_compra(c) + aviso)


def _casa_nome(item, nome):
    from . import itens
    return itens.casa(item, nome)


# ---------------- vigília das compras ----------------

def compras_ativas(estado):
    for cid, c in estado.get("compras", {}).items():
        if not c.get("encerrada"):
            yield cid, c


def checar_compra(estado, notif, c, final: float, fonte: str, link: str, detalhe: str = ""):
    """Uma oferta do mesmo produto apareceu. Avisa se caiu R$ 30 ou 5% (o que for maior)."""
    if c.get("encerrada") or final <= 0:
        return
    if not c.get("menor") or final < c["menor"]["preco"]:
        c["menor"] = {"preco": final, "fonte": fonte, "link": link}
    if final > limite_queda(c["pago"]):
        return
    chave = f"{final:.0f}|{link}"
    if chave in c.get("avisos", []):
        return
    fim = datetime.fromisoformat(c["fim"])
    dias = max(0, (fim - agora()).days)
    e = html.escape
    linhas = [f"📉 <b>Caiu depois da sua compra: {e(c['nome'])}</b>",
              f"Agora: <b>{preco.brl(final)}</b> ({e(fonte)}) · você pagou {preco.brl(c['pago'])} · "
              f"diferença {preco.brl(c['pago'] - final)}"]
    if detalhe:
        linhas.append(detalhe)
    if c["tipo"] == "viagem":
        linhas.append("Passagem/pacote não tem o arrependimento de 7 dias do CDC: confira a regra de "
                      "remarcação ou cancelamento da sua tarifa antes de comprar de novo.")
    else:
        linhas.append(f"Faltam {dias} dia(s) do prazo de arrependimento (art. 49 do CDC). A devolução depende "
                      "da loja aceitar no prazo; o frete de volta costuma ser grátis no arrependimento, mas confira.")
    linhas.append(f"<a href=\"{e(link, quote=True)}\">ver oferta</a>")
    if notif.enviar("\n".join(linhas)):
        c.setdefault("avisos", []).append(chave)


def encerrar_compras(estado, notif):
    for _, c in compras_ativas(estado):
        if agora() >= datetime.fromisoformat(c["fim"]) - timedelta(hours=12):
            menor = f"Menor preço visto: {preco.brl(c['menor']['preco'])}." if c.get("menor") else \
                "Não vi nenhuma oferta dele no período."
            if notif.enviar(f"⏳ Prazo de arrependimento de <b>{html.escape(c['nome'])}</b> termina hoje. {menor}"):
                c["encerrada"] = True


def limpar(estado):
    corte = (agora() - timedelta(days=8)).isoformat()
    estado["alertas"] = {k: v for k, v in estado.get("alertas", {}).items() if v.get("enviado", "") >= corte}
    estado["ignorados"] = {k: v for k, v in estado.get("ignorados", {}).items() if v >= agora().isoformat()}
    corte_c = (agora() - timedelta(days=30)).isoformat()
    estado["compras"] = {k: v for k, v in estado.get("compras", {}).items()
                         if not v.get("encerrada") or v.get("fim", "") >= corte_c}
