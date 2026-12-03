"""Otimizador do preço final.

Preço final = anunciado − cupons − extras (assinatura, Programe e Poupe...) − desconto do pagamento
              − saldo/moedas + frete. O cashback fica numa linha separada.
Monta todas as combinações válidas (respeitando acúmulo, mínimo, teto, validade) e escolhe a mais barata.
"""
from datetime import date
from itertools import product


def brl(v: float) -> str:
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return "R$ " + (s[:-3] if s.endswith(",00") else s)


def _desconto(regra: dict, base: float) -> float:
    if regra.get("tipo", "percentual") == "valor":
        d = float(regra["valor"])
    else:
        d = base * float(regra["valor"]) / 100
    if regra.get("teto"):
        d = min(d, float(regra["teto"]))
    return round(max(0.0, min(d, base)), 2)


def _rotulo(regra: dict, prefixo: str) -> str:
    nome = regra.get("codigo") or regra.get("nome") or ""
    if regra.get("tipo", "percentual") == "valor":
        r = f"{prefixo} {nome} ({brl(float(regra['valor']))})"
    else:
        r = f"{prefixo} {nome} ({float(regra['valor']):g}%"
        r += f", teto {brl(float(regra['teto']))})" if regra.get("teto") else ")"
    return " ".join(r.split())


def _valida(regra: dict, item_id: str | None, base: float, hoje: date) -> bool:
    if regra.get("ativo") is False:
        return False
    validade = regra.get("validade")
    if validade and date.fromisoformat(str(validade)) < hoje:
        return False
    if regra.get("itens") and item_id not in regra["itens"]:
        return False
    return base >= float(regra.get("minimo", 0))


def _simular(preco, cupons, extras, pagamento, saldos, cfg, oferta, item_id, hoje):
    """Aplica uma combinação. Retorna None se alguma regra não vale nessa combinação."""
    passos, condicoes, atual = [], [], preco
    for c in cupons:
        if not _valida(c, item_id, atual, hoje):
            return None
        d = _desconto(c, atual)
        passos.append((_rotulo(c, "cupom"), -d))
        atual -= d
        condicoes += c.get("condicoes", []) or []
    for x in extras:
        if not _valida(x, item_id, atual, hoje):
            continue
        d = _desconto(x, atual)
        if d > 0:
            passos.append((_rotulo(x, ""), -d))
            atual -= d
            condicoes += x.get("condicoes", []) or []
    if pagamento is not None:
        if not _valida(pagamento, item_id, atual, hoje):
            return None
        if any(c.get("acumula_pagamento") is False for c in cupons):
            return None
        d = _desconto(pagamento, atual)
        rot = (f"{float(pagamento['valor']):g}% {pagamento['nome']}" if pagamento.get("tipo", "percentual") != "valor"
               else f"{pagamento['nome']} ({brl(float(pagamento['valor']))})")
        passos.append((rot, -d))
        atual -= d
        condicoes += pagamento.get("condicoes", []) or []
    for sd in saldos:
        if not _valida(sd, item_id, atual, hoje):
            continue
        d = _desconto(sd, atual)
        if d > 0:
            passos.append((_rotulo(sd, "saldo"), -d))
            atual -= d
            condicoes += sd.get("condicoes", []) or []
    frete = None
    if oferta.get("frete_gratis"):
        frete = 0.0
    elif cfg.get("frete") is not None:
        frete = float(cfg["frete"])
        acima = cfg.get("frete_gratis_acima")
        if acima is not None and atual >= float(acima):
            frete = 0.0
        if frete:
            passos.append(("frete", frete))
            atual += frete
    return {"final": round(atual, 2), "passos": passos, "condicoes": condicoes, "frete": frete}


def calcular(preco: float, loja: str | None, cupons_cfg: dict, oferta: dict | None = None,
             item_id: str | None = None, hoje: date | None = None) -> dict:
    hoje = hoje or date.today()
    oferta = oferta or {}
    cfg = (cupons_cfg.get("lojas") or {}).get(loja or "", {}) or {}
    cupons_post = oferta.get("cupons", [])
    ja_pago = oferta.get("pagamento") in ("pix", "à vista")

    # Se o post já cita um cupom, o preço dele já tem esse cupom: só entram cupons cumulativos.
    todos = [c for c in cfg.get("cupons", []) or [] if c.get("codigo") not in cupons_post]
    cumulativos = [c for c in todos if c.get("cumulativo")]
    exclusivos = [] if cupons_post else [c for c in todos if not c.get("cumulativo")]
    opcoes_cupom = [[]] + [[c] for c in exclusivos] + ([cumulativos] if cumulativos else [])
    # Pix/à vista no post: o desconto de pagamento já está no preço.
    opcoes_pag = [None] if ja_pago else [None] + list(cfg.get("pagamento", []) or [])
    extras = cfg.get("extras", []) or []
    saldos = cfg.get("saldo", []) or []

    resultados = []
    for cups, pag in product(opcoes_cupom, opcoes_pag):
        for usa_extras in ([True, False] if extras else [False]):
            r = _simular(preco, cups, extras if usa_extras else [], pag, saldos, cfg, oferta, item_id, hoje)
            if r:
                resultados.append(r)
    melhor = min(resultados, key=lambda r: (r["final"], len(r["condicoes"])))
    sem_cond = min((r for r in resultados if not r["condicoes"]), key=lambda r: r["final"], default=None)

    passos = []
    if cupons_post:
        passos.append((f"cupom {', '.join(cupons_post)} (já no preço do post)", 0.0))
    de_cupom = [p for p in melhor["passos"] if p[0].startswith("cupom ")]
    passos += de_cupom
    if ja_pago:
        passos.append((f"{oferta['pagamento']} (já no preço do post)", 0.0))
    passos += [p for p in melhor["passos"] if not p[0].startswith("cupom ")]
    condicoes = list(oferta.get("condicoes", [])) + melhor["condicoes"]

    # Cashback: o melhor portal (Méliuz, Inter Shop...) + o da loja/post. Linha separada.
    cashbacks, final = [], melhor["final"]
    if oferta.get("cashback") and oferta["cashback"].get("percentual"):
        cb = oferta["cashback"]
        cashbacks.append({"nome": cb.get("nome", "cashback do post"), "percentual": float(cb["percentual"]),
                          "valor": round(final * float(cb["percentual"]) / 100, 2), "prazo": cb.get("prazo")})
    validos = [cb for cb in cfg.get("cashback", []) or [] if _valida(cb, item_id, final, hoje)]
    portais = [cb for cb in validos if cb.get("grupo") == "portal"]
    escolhidos = [cb for cb in validos if cb.get("grupo") != "portal"]
    if portais:
        escolhidos.append(max(portais, key=lambda cb: float(cb["percentual"])))
    for cb in escolhidos:
        v = final * float(cb["percentual"]) / 100
        if cb.get("teto"):
            v = min(v, float(cb["teto"]))
        cashbacks.append({"nome": cb["nome"], "percentual": float(cb["percentual"]),
                          "valor": round(v, 2), "prazo": cb.get("prazo")})
        condicoes += cb.get("condicoes", []) or []

    return {
        "anunciado": preco,
        "final": final,
        "passos": passos,
        "frete": melhor["frete"],
        "cashback": cashbacks,
        "liquido": round(final - sum(c["valor"] for c in cashbacks), 2) if cashbacks else None,
        "condicoes": list(dict.fromkeys(condicoes)),
        "sem_condicoes": sem_cond["final"] if sem_cond and sem_cond["final"] > final + 0.5 else None,
    }
