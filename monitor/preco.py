"""Preço final = anunciado − cupons − desconto do pagamento + frete. Cashback fica à parte."""
from datetime import date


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
    return round(min(d, base), 2)


def _rotulo(regra: dict, prefixo: str) -> str:
    if regra.get("tipo", "percentual") == "valor":
        r = f"{prefixo} {regra.get('codigo') or regra.get('nome')} ({brl(float(regra['valor']))})"
    else:
        r = f"{prefixo} {regra.get('codigo') or regra.get('nome')} ({regra['valor']:g}%"
        r += f", teto {brl(float(regra['teto']))})" if regra.get("teto") else ")"
    return r.replace("  ", " ")


def _valida(regra: dict, item_id: str | None, base: float, hoje: date) -> bool:
    if regra.get("ativo") is False:
        return False
    validade = regra.get("validade")
    if validade and date.fromisoformat(str(validade)) < hoje:
        return False
    if regra.get("itens") and item_id not in regra["itens"]:
        return False
    return base >= float(regra.get("minimo", 0))


def calcular(preco: float, loja: str | None, cupons_cfg: dict, oferta: dict | None = None,
             item_id: str | None = None, hoje: date | None = None) -> dict:
    hoje = hoje or date.today()
    oferta = oferta or {}
    cfg = (cupons_cfg.get("lojas") or {}).get(loja or "", {}) or {}
    passos, condicoes = [], list(oferta.get("condicoes", []))
    atual = preco

    # 1) cupons. Se o post já cita um cupom, o preço dele normalmente já tem esse cupom aplicado:
    #    só somamos cupons marcados como cumulativos.
    cupons_post = oferta.get("cupons", [])
    if cupons_post:
        passos.append((f"cupom {', '.join(cupons_post)} (já no preço do post)", 0.0))
    candidatos = [c for c in cfg.get("cupons", []) or []
                  if _valida(c, item_id, atual, hoje) and c.get("codigo") not in cupons_post]
    cumulativos = [c for c in candidatos if c.get("cumulativo")]
    exclusivos = [] if cupons_post else [c for c in candidatos if not c.get("cumulativo")]

    def aplica(lista, base):
        out, b = [], base
        for c in lista:
            d = _desconto(c, b)
            out.append((c, d))
            b -= d
        return out, base - b

    op_cum, d_cum = aplica(cumulativos, atual)
    melhor_exc = max(((c, _desconto(c, atual)) for c in exclusivos), key=lambda x: x[1], default=None)
    escolhidos = [melhor_exc] if melhor_exc and melhor_exc[1] > d_cum else op_cum
    for c, d in escolhidos:
        if d > 0:
            passos.append((_rotulo(c, "cupom"), -d))
            atual -= d
            condicoes += c.get("condicoes", []) or []

    # 2) desconto da forma de pagamento (Pix, NuPay, cartão da loja)
    if oferta.get("pagamento") in ("pix", "à vista"):
        passos.append((f"{oferta['pagamento']} (já no preço do post)", 0.0))
    else:
        pags = [p for p in cfg.get("pagamento", []) or [] if _valida(p, item_id, atual, hoje)]
        melhor = max(((p, _desconto(p, atual)) for p in pags), key=lambda x: x[1], default=None)
        if melhor and melhor[1] > 0:
            p, d = melhor
            passos.append((f"{p['valor']:g}% {p['nome']}" if p.get("tipo", "percentual") != "valor"
                           else f"{p['nome']} ({brl(float(p['valor']))})", -d))
            atual -= d
            condicoes += p.get("condicoes", []) or []

    # 3) frete
    frete = None
    if oferta.get("frete_gratis"):
        frete = 0.0
    elif cfg.get("frete") is not None:
        frete = float(cfg["frete"])
        if frete:
            passos.append(("frete", frete))
            atual += frete

    # 4) cashback (linha separada, não entra no preço final)
    cashbacks = []
    if oferta.get("cashback"):
        cb = oferta["cashback"]
        cashbacks.append({"nome": cb.get("nome", "cashback do post"), "percentual": cb["percentual"],
                          "valor": round(atual * cb["percentual"] / 100, 2), "prazo": None})
    for cb in cfg.get("cashback", []) or []:
        if _valida(cb, item_id, atual, hoje):
            v = atual * float(cb["percentual"]) / 100
            if cb.get("teto"):
                v = min(v, float(cb["teto"]))
            cashbacks.append({"nome": cb["nome"], "percentual": float(cb["percentual"]),
                              "valor": round(v, 2), "prazo": cb.get("prazo")})
            condicoes += cb.get("condicoes", []) or []

    return {
        "anunciado": preco,
        "final": round(atual, 2),
        "passos": passos,
        "frete": frete,
        "cashback": cashbacks,
        "condicoes": list(dict.fromkeys(condicoes)),
    }
