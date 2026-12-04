"""✈️🚢🧳 Viagens fora da curva, milhas e prazos-limite. Lê os posts dos canais já baixados."""
import html
import re
from datetime import date, datetime, timedelta, timezone
from statistics import median

from bs4 import BeautifulSoup

from . import fontes, interacao, itens, preco, texto

BRT = timezone(timedelta(hours=-3))
MESES = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro"]
ABREV = {m[:3]: i + 1 for i, m in enumerate(MESES)}


def agora():
    return datetime.now(timezone.utc)


def _tem(t, n):
    return bool(itens._regex(t).search(n))


def _algum(lista, n):
    return next((t for t in lista or [] if _tem(t, n)), None)


def brl(v, moeda="BRL"):
    if moeda == "EUR":
        return f"€{v:,.0f}".replace(",", ".")
    if moeda == "USD":
        return f"US$ {v:,.0f}".replace(",", ".")
    return preco.brl(v)


# ---------------- leitura do post ----------------

def tipo_post(n: str) -> str | None:
    if re.search(r"\b(compra|comprar|venda)\b.{0,40}\b(milhas|pontos)\b|\bbonus\b.{0,60}\b(compra|transfer)"
                 r"|\btransfer\w*.{0,60}\bbonus|milheiro", n):
        return "milhas_compra"
    if re.search(r"\bcruzeir|\bnavio\b|\bmsc\b|\bcosta (diadema|serena|toscana|favolosa|fascinosa|pacifica)"
                 r"|royal caribbean|norwegian", n):
        return "cruzeiro"
    if re.search(r"\bpacote|all.?inclusive|tudo inclu|aereo \+ hotel|voo \+ hotel|aereo e hotel|voo e hotel"
                 r"|\bresort\b|\bhospedage", n):
        return "pacote"
    if re.search(r"\bvoos?\b|passage(m|ns)|ida e volta|\btrecho\b|\bclasse executiva\b", n):
        return "passagem"
    return None


def rota(lista, n):
    especificas = [r for r in lista if not r.get("generico")]
    for r in especificas + [r for r in lista if r.get("generico")]:
        # "excluir" tira falsos destinos: Porto Seguro/Porto Alegre não são Porto (Portugal)
        n_rota = n
        for t in r.get("excluir", []) or []:
            n_rota = itens._regex(t).sub(" ", n_rota)
        if _algum(r["destinos"], n_rota):
            return r
    return None


def so_ida(n: str) -> bool:
    """'Trecho para Porto a partir de R$ 1.230' é preço de só uma perna."""
    if re.search(r"\bida e volta\b", n):
        return False
    return bool(re.search(r"\b(trechos?|so ida|somente ida|apenas ida)\b", n))


def origem(cfg, n) -> tuple[str | None, bool]:
    """(cidade de origem, é do Nordeste/várias cidades?)"""
    m = re.search(r"(?:saindo|partindo|saidas?)\s+(?:de|do|da)\s+([a-z ]{3,30}?)(?:\s+(?:para|por|a partir|em|com|ate|ida|e volta)\b|[,.!:\n]|$)", n) \
        or re.search(r"\b(?:voos?|passagens?)\s+(?:diretos?\s+)?(?:de|do|da)\s+([a-z ]{3,25}?)\s+(?:para|pra|a)\b", n)
    if not m:
        return None, True  # sem origem no post: costuma ser "várias cidades"
    cidade = m[1].strip()
    return cidade, bool(_algum(cfg.get("origens_nordeste"), cidade)) or "nordeste" in n


def valor_post(texto_post: str) -> tuple[float | None, str]:
    n = texto.norm(texto_post)
    moeda = "EUR" if ("€" in texto_post or re.search(r"\beuros?\b", n)) else \
        "USD" if re.search(r"us\$|\bdolares?\b|usd", n) else "BRL"
    m = re.search(r"(?:€|us\$|r\$)\s*(\d{1,3}(?:[.,]\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?)", texto_post, re.I)
    if moeda == "BRL":
        v, _ = texto.extrair_preco(texto_post)
        return v, moeda
    return (texto.to_float(m[1]) if m else None), moeda


def milhas_post(n: str) -> tuple[int | None, str | None]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*mil\s*(?:milhas|pontos|avios)\s*([a-z&\s]{0,20})", n)
    if not m:
        return None, None
    return int(float(m[1].replace(",", ".")) * 1000), m[2]


def noites(n: str) -> int | None:
    m = re.search(r"(\d+)\s*noites", n) or re.search(r"(\d+)\s*diarias", n)
    return int(m[1]) if m else None


def checar_datas(texto_pagina: str, meses_ok, ano: int) -> str:
    """'sim', 'nao' ou '?' para "tem data em abril/agosto de 2027?"."""
    n = texto.norm(texto_pagina)
    alvos = {MESES.index(m) + 1 for m in meses_ok}
    vistos = set()
    for m in re.finditer(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", n):
        a = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        if a == ano and 1 <= int(m[2]) <= 12:
            vistos.add(int(m[2]))
    for m in re.finditer(rf"\b({'|'.join(MESES)}|{'|'.join(ABREV)})\w*\s*(?:de\s*|/)?\s*({ano}|{str(ano)[2:]})\b", n):
        vistos.add(ABREV[m[1][:3]])
    for m in re.finditer(rf"(?:de|entre)\s+({'|'.join(MESES)})\s+(?:a|e|ate)\s+({'|'.join(MESES)})\s+de\s+{ano}", n):
        i, f = MESES.index(m[1]) + 1, MESES.index(m[2]) + 1
        vistos |= set(range(i, f + 1)) if i <= f else set(range(i, 13)) | set(range(1, f + 1))
    m = re.search(rf"(?:ate|até)\s+({'|'.join(MESES)})\s+de\s+{ano}", n)
    if m:
        vistos |= set(range(1, MESES.index(m[1]) + 2))
    if re.search(rf"(ate|para) (o fim de |o final de )?{ano + 1}|ano todo de {ano}|todo o ano de {ano}", n):
        vistos |= set(range(1, 13))
    if not vistos:
        return "?"
    return "sim" if vistos & alvos else "nao"


def datas_da_materia(estado, link: str, sess, cfg) -> str:
    cache = estado.setdefault("viagens_materias", {})
    if link in cache and cache[link].get("datas") not in (None, "?") or (link in cache and "texto" not in cache[link]):
        return cache[link]["datas"]
    try:
        pag = fontes.baixar_pagina(link, sess)
        txt = BeautifulSoup(pag, "html.parser").get_text(" ")
        r = checar_datas(txt, cfg.get("meses", []), cfg.get("ano", 2027))
    except Exception as erro:  # noqa: BLE001
        print(f"[viagens] matéria não abriu ({type(erro).__name__})")
        r = "?"
    cache[link] = {"datas": r, "quando": agora().isoformat()}
    return r


# ---------------- histórico por rota ----------------

def registrar(estado, rid, valor, link, nome):
    h = estado.setdefault("viagens", {}).setdefault(rid, {"hist": []})
    reg = {"valor": valor, "link": link, "quando": agora().isoformat(timespec="minutes"), "nome": nome}
    if not h.get("melhor") or valor < h["melhor"]["valor"]:
        h["melhor"] = reg
    h["ultimo"] = reg
    hoje = agora().date().isoformat()
    if h["hist"] and h["hist"][-1][0] == hoje:
        h["hist"][-1][1] = min(h["hist"][-1][1], valor)
    else:
        h["hist"].append([hoje, valor])
    h["hist"] = h["hist"][-200:]


def gatilho_historico(estado, rid, valor, desconto=35) -> str | None:
    h = (estado.get("viagens", {}).get(rid) or {}).get("hist") or []
    if len(h) < 2 or date.fromisoformat(h[-1][0]) - date.fromisoformat(h[0][0]) < timedelta(days=60):
        return None
    corte = (agora().date() - timedelta(days=90)).isoformat()
    med = median(v for d, v in h if d >= corte)
    if valor <= med * (1 - desconto / 100):
        return f"{(1 - valor / med) * 100:.0f}% abaixo da mediana de 90 dias do monitor ({preco.brl(med)})"
    return None


# ---------------- avaliação ----------------

def avaliar_post(estado, cfg, notif, post, sess, registrar_quase):
    n = texto.norm(post["texto"])
    tipo = tipo_post(n)
    if not tipo:
        return
    if tipo == "milhas_compra":
        return avaliar_milhas(estado, cfg, notif, post, n, sess)
    if tipo == "pacote" and _algum(cfg.get("pacotes_proibidos"), n):
        return  # pacote com data flexível/a definir: modelo que já gerou muitos cancelamentos
    lista = {"passagem": cfg.get("passagens"), "cruzeiro": cfg.get("cruzeiros"), "pacote": cfg.get("pacotes")}[tipo]
    r = rota(lista or [], n)
    if not r:
        return
    if r.get("exige") and not _algum(r["exige"], n):
        return
    if r["id"] in estado.get("viagens_compradas", {}):
        modo_comprado = True
    else:
        modo_comprado = False
    valor, moeda = valor_post(post["texto"])
    mil, prog_txt = milhas_post(n)
    linhas_extra, conta_milhas = [], None
    if tipo == "passagem" and mil and not valor:
        conta_milhas = custo_milhas(estado, cfg, r, mil, prog_txt or n, n)
        if not conta_milhas:
            return
        valor = conta_milhas["total"]
        linhas_extra.append(conta_milhas["linha"])
    if not valor:
        return
    nts = noites(n)
    cidade, do_nordeste = origem(cfg, n)
    if tipo == "passagem":
        if so_ida(n) and not conta_milhas:
            valor *= 2
            linhas_extra.append("preço era por trecho: dobrei para ida e volta")
        if not do_nordeste:
            extra = float(cfg.get("trecho_recife_estimado", 600))
            valor += extra
            linhas_extra.append(f"saída de {cidade.title()}: somei ~{preco.brl(extra)} do trecho Recife ↔ {cidade.title()}")
        comparavel, teto, normal = valor, r.get("teto"), r.get("normal")
    elif tipo == "cruzeiro":
        if not nts or nts < 3:
            return
        if moeda != r.get("moeda", "BRL"):
            return  # moeda diferente da do teto: sem câmbio confiável, fica de fora
        comparavel = valor / nts
        teto, normal = r.get("teto_noite"), r.get("normal_noite")
        linhas_extra.append(f"{brl(valor, moeda)} por pessoa ÷ {nts} noites = {brl(comparavel, moeda)}/noite")
        if r.get("regiao_voo"):
            voo = ((estado.get("viagens", {}).get(r["regiao_voo"]) or {}).get("melhor") or {}).get("valor")
            if voo:
                linhas_extra.append(f"+ voo: melhor passagem vista para a região {preco.brl(voo)} por pessoa")
        if re.search(r"(3|terceir)\w*\s*(e|&)\s*(4|quart)\w*\s*h[oó]?spede\w*\s*gr[aá]?tis|"
                     r"(3|terceir)\w*\s*(e|&)\s*(4|quart)\w*\s*passageir\w*\s*gratis", n):
            linhas_extra.append("🎉 <b>3º e 4º hóspedes grátis</b>: com 4 adultos numa cabine quádrupla o preço por "
                                "pessoa cai muito")
        elif re.search(r"(2|segund)\w*\s*(pessoa|hospede|passageiro)\s*gratis", n):
            linhas_extra.append("🎉 <b>2ª pessoa grátis</b>")
    else:  # pacote
        comparavel, teto, normal = valor, r.get("teto"), r.get("normal")
        inclui = [t for t, p in [("voo", r"\b(aereo|voo|passage)"), ("hotel", r"hotel|hospedagem|resort"),
                                 ("café", r"cafe da manha"), ("all inclusive", r"all.?inclusive|tudo inclu"),
                                 ("traslado", r"traslado|transfer\b"), ("seguro", r"seguro")] if re.search(p, n)]
        linhas_extra.append("Inclui: " + (", ".join(inclui) or "conferir") + (f" · {nts} noites" if nts else ""))
        if _algum(cfg.get("compra_coletiva"), n):
            linhas_extra.append("⚠️ compra coletiva: conferir reputação no Reclame Aqui antes de comprar")

    registrar(estado, r["id"], comparavel, post["url"], r["nome"])
    for _, c in interacao.compras_ativas(estado):
        if c.get("tipo") == "viagem" and c.get("rota") == r["id"]:
            interacao.checar_compra(estado, notif, c, comparavel, f"@{post['canal']}", next(iter(post["links"]), post["url"]))
    if modo_comprado:
        return

    motivo = None
    if teto and comparavel <= teto:
        motivo = f"≤ teto de {brl(teto, r.get('moeda', 'BRL'))}"
    rara = _algum(cfg.get("palavras_raras"), n)
    if not motivo and rara and normal and comparavel <= normal * 0.75:
        motivo = f"\"{rara}\" e {(1 - comparavel / normal) * 100:.0f}% abaixo do normal"
    if not motivo:
        motivo = gatilho_historico(estado, r["id"], comparavel, r.get("calibrar_desconto", 35))
    if not motivo:
        if teto and comparavel <= teto * 1.10:
            registrar_quase("viagem", r["nome"], comparavel, teto, f"@{post['canal']}", post["url"])
        return

    link = next(iter(post["links"]), post["url"])
    datas = datas_da_materia(estado, link, sess, cfg)
    if datas == "nao":
        print(f"[viagens] {r['nome']}: datas fora de abril/agosto 2027, sem alerta")
        return
    chave = f"viagem|{post['id']}|{r['id']}"
    if estado.get("alertados", {}).get(chave) or interacao.ignorado(estado, f"viagem|{r['id']}|{comparavel:.0f}"):
        return
    msg = formatar(cfg, r, tipo, comparavel, moeda if tipo == "cruzeiro" else "BRL", motivo, linhas_extra, datas,
                   post, link, teto, nts)
    dados = {"nome": r["nome"], "preco": comparavel, "rota": r["id"], "link": link,
             "chave_produto": f"viagem|{r['id']}|{comparavel:.0f}"}
    if interacao.alertar(estado, notif, msg, chave=chave, tipo="viagem",
                         ativo_ate=(post["quando"] or agora()) + timedelta(hours=6), dados=dados):
        estado.setdefault("alertados", {})[chave] = agora().isoformat()


def custo_milhas(estado, cfg, r, mil, prog_txt, n):
    m = cfg.get("milhas", {})
    prog = next((k for k, p in m.get("programas", {}).items() if _algum(p["termos"], texto.norm(prog_txt) + " " + n)), None)
    if not prog:
        return None
    p = m["programas"][prog]
    melhor = (estado.get("milheiro", {}).get(prog) or {})
    if melhor and melhor.get("quando", "") >= (agora() - timedelta(days=30)).isoformat():
        milheiro, de_onde = melhor["custo"], f"melhor compra vista em 30 dias ({melhor['quando'][:10]})"
    else:
        # sem promoção de compra vista: o custo real é o preço cheio (o alvo é só um desejo)
        milheiro = float(m.get("preco_base_milheiro", 70))
        de_onde = "preço cheio, sem promoção de compra de milhas nos últimos 30 dias"
    ida_volta = mil * 2 if so_ida(n) else mil
    regiao = "america-sul" if r["id"] in ("buenos-aires", "santiago", "montevideu", "colombia", "peru-america-sul",
                                          "america-sul-campanha") else "internacional"
    taxas = float(m.get("taxas_estimadas", {}).get(regiao, 450))
    dinheiro = ida_volta / 1000 * milheiro
    total = dinheiro + taxas
    linha = (f"{ida_volta / 1000:g} mil milhas {p['nome']} × {preco.brl(milheiro)} = {preco.brl(dinheiro)} "
             f"+ ~{preco.brl(taxas)} de taxas = <b>{preco.brl(total)}</b> por pessoa "
             f"(milheiro: {de_onde})")
    melhor_dinheiro = ((estado.get("viagens", {}).get(r["id"]) or {}).get("melhor") or {}).get("valor")
    if melhor_dinheiro:
        linha += f", contra {preco.brl(melhor_dinheiro)} em dinheiro"
        if total <= melhor_dinheiro * (1 - m.get("passagem_desconto_minimo", 20) / 100):
            linha += " ✅"
    return {"total": total, "linha": linha}


def materia(estado, link, sess) -> str:
    """Texto normalizado da matéria do post (cache de 30 dias, só o trecho útil)."""
    cache = estado.setdefault("viagens_materias", {})
    c = cache.get(link)
    if c and "texto" in c:
        return c["texto"]
    try:
        soup = BeautifulSoup(fontes.baixar_pagina(link, sess), "html.parser")
        for lixo in soup.select("aside, nav, footer, header, script, style, [class*=related], [class*=sidebar], "
                                "[class*=widget], [class*=relacionad], [class*=recomend]"):
            lixo.decompose()
        corpo = soup.find("article") or soup.find("main") or soup
        txt = texto.norm(corpo.get_text(" "))
    except Exception as erro:  # noqa: BLE001
        print(f"[viagens] matéria não abriu ({type(erro).__name__})")
        txt = ""
    trechos = " | ".join(m.group(0) for m in re.finditer(r"[^.!?|]{0,120}milheiro[^.!?|]{0,80}", txt))[:2000]
    cache[link] = {"datas": (c or {}).get("datas", "?"), "texto": trechos, "quando": agora().isoformat()}
    return trechos


def avaliar_milhas(estado, cfg, notif, post, n, sess=None):
    m = cfg.get("milhas", {})
    achados = [k for k, p in m.get("programas", {}).items() if _algum(p["termos"], n)]
    if re.search(r"transfer", n) and len(achados) > 1 and "livelo" in achados:
        achados.remove("livelo")
    prog = achados[0] if achados else None
    if not prog:
        return
    p = m["programas"][prog]
    base = float(m.get("preco_base_milheiro", 70))
    # a matéria costuma trazer o milheiro exato ("milheiro sai a R$ 14,70")
    link = next(iter(post["links"]), None)
    if link and sess is not None and not re.search(r"milheiro (?:a partir de |por |a )?r\$", n):
        valores = []
        for trecho in materia(estado, link, sess).split(" | "):
            if not _algum(p["termos"], trecho):
                continue  # o valor tem de ser do mesmo programa (a página cita outras promoções)
            valores += [texto.to_float(x) for x in re.findall(
                r"milheiro (?:sai|fica|custa|chega|cai|a partir de|por|de)?\s*(?:a|por|para)?\s*(?:apenas\s*)?r\$\s*(\d{1,3}(?:,\d{1,2})?)",
                trecho)]
        valores = [v for v in valores if 5 <= v <= 80]
        if valores:
            n = n + f" milheiro a partir de r$ {min(valores):.2f}".replace(".", ",")
    explicito = re.search(r"milheiro (?:a partir de |por |a )?r\$\s*(\d+(?:,\d{1,2})?)", n)
    bonus = [int(x) for x in re.findall(r"(\d{2,3})\s*%\s*(?:de\s*)?bonus", n)]
    transf = bool(re.search(r"transfer", n))
    if explicito:
        custo = texto.to_float(explicito[1])
        conta = f"milheiro informado no post: {preco.brl(custo)}"
    elif bonus:
        b = max(bonus)
        if transf:
            if prog == "livelo" or "livelo" not in n:
                return  # só sei o custo de origem da Livelo; PicPay, Esfera etc. ficam de fora
            livelo = (estado.get("milheiro", {}).get("livelo") or {})
            base_t = livelo.get("custo") if livelo.get("quando", "") >= (agora() - timedelta(days=30)).isoformat() else base
            custo = base_t / (1 + b / 100)
            conta = (f"{preco.brl(base_t)} o milheiro de origem ÷ (1 + {b}% de bônus na transferência) = "
                     f"{preco.brl(custo)}")
        else:
            custo = base / (1 + b / 100)
            conta = f"{preco.brl(base)} (preço cheio) ÷ (1 + {b}% de bônus) = {preco.brl(custo)}"
        if re.search(r"\bate\s+\d{2,3}\s*%", n):
            conta += " · \"até\": o bônus máximo costuma exigir clube/assinatura"
    else:
        return
    reg = estado.setdefault("milheiro", {})
    antigo = reg.get(prog)
    if not antigo or custo < antigo["custo"] or antigo.get("quando", "") < (agora() - timedelta(days=30)).isoformat():
        reg[prog] = {"custo": round(custo, 2), "quando": agora().isoformat(), "link": post["url"]}
    alvo = p.get("alvo")
    if not alvo or custo > alvo:
        return
    chave = f"milhas|{post['id']}"
    if estado.get("alertados", {}).get(chave):
        return
    e = html.escape
    msg = "\n".join([
        f"✈️💳 <b>Milheiro barato: {e(p['nome'])} a {preco.brl(custo)}</b> (alvo {preco.brl(alvo)})",
        e(conta),
        f"<i>{e(texto.nome_produto(post['texto']) or post['texto'][:140])}</i>",
        "Para 4 pessoas, multiplique as milhas da emissão por 4.",
        f"Fonte: @{e(post['canal'])} · <a href=\"{e(post['url'], quote=True)}\">post</a>",
    ])
    if interacao.alertar(estado, notif, msg, chave=chave, tipo="viagem", repetir=False,
                         dados={"nome": f"milhas {p['nome']}", "preco": custo}):
        estado.setdefault("alertados", {})[chave] = agora().isoformat()


def formatar(cfg, r, tipo, valor, moeda, motivo, extras, datas, post, link, teto, nts):
    e = html.escape
    pessoas = int(cfg.get("pessoas", 4))
    icone = {"passagem": "✈️", "cruzeiro": "🚢", "pacote": "🧳"}[tipo]
    unidade = "/noite por pessoa" if tipo == "cruzeiro" else " por pessoa"
    excep = r.get("excepcional") and valor <= r["excepcional"]
    linhas = [f"{icone} {'💎 <b>EXCEPCIONAL</b> ' if excep else ''}<b>{e(r['nome'])} — {brl(valor, moeda)}{unidade}</b>"
              + (f" (teto {brl(teto, moeda)})" if teto else ""),
              f"Gatilho: {e(motivo)}"]
    linhas += extras
    if tipo == "cruzeiro" and nts:
        total = valor * nts * pessoas
        linhas.append(f"Total para {pessoas}: ~{brl(total, moeda)} ({nts} noites, 2 cabines)")
    else:
        linhas.append(f"Total para {pessoas}: ~{brl(valor * pessoas, moeda)}")
    if r.get("recorde"):
        linhas.append(f"📉 Recorde conhecido: {e(r['recorde'])}")
    linhas.append({"sim": "📅 A matéria cita datas em abril/agosto de 2027 ✅",
                   "?": "📅 Conferir se há datas em abril ou agosto de 2027"}.get(datas, ""))
    quartos = {"passagem": "4 lugares", "cruzeiro": "2 cabines", "pacote": "2 quartos"}[tipo]
    linhas.append(f"👥 Conferir {quartos} nas datas.")
    linhas.append(f"<i>{e(texto.nome_produto(post['texto']) or post['texto'][:140])}</i>")
    linhas.append(f"Fonte: @{e(post['canal'])} · <a href=\"{e(post['url'], quote=True)}\">post</a> · "
                  f"<a href=\"{e(link, quote=True)}\">matéria/oferta</a>")
    return "\n".join(l for l in linhas if l)


# ---------------- prazos-limite ----------------

def prazos(estado, cfg, notif):
    hoje = datetime.now(BRT).date()
    feitos = estado.setdefault("prazos_enviados", [])
    for p in cfg.get("prazos", []) or []:
        lembrete = date.fromisoformat(str(p["lembrete"]))
        limite = date.fromisoformat(str(p["data"]))
        k_l, k_r = f"lembrete|{p['data']}", f"relatorio|{p['data']}"
        if hoje >= lembrete and hoje < limite and k_l not in feitos:
            if notif.enviar(f"⏰ Faltam {(limite - hoje).days} dias para o prazo de {limite.strftime('%d/%m/%Y')} "
                            f"(viagem de {html.escape(p['viagem'])}). No dia mando o melhor preço visto de cada "
                            "rota, cruzeiro e pacote.", fixar=True):
                feitos.append(k_l)
        if hoje >= limite and k_r not in feitos:
            if notif.enviar(relatorio(estado, cfg, p), fixar=True):
                feitos.append(k_r)


def regua(valor, normal):
    if not normal:
        return "sem referência"
    if valor < normal * 0.9:
        return "abaixo do normal"
    if valor <= normal * 1.1:
        return "normal"
    return "caro"


def relatorio(estado, cfg, p) -> str:
    e = html.escape
    pessoas = int(cfg.get("pessoas", 4))
    linhas = [f"📋 <b>Prazo da viagem de {e(p['viagem'])}</b>: melhor preço visto desde o início do monitor"]
    for grupo, rotulo in (("passagens", "✈️ Passagens"), ("cruzeiros", "🚢 Cruzeiros (por noite)"),
                          ("pacotes", "🧳 Pacotes")):
        linhas.append(f"\n<b>{rotulo}</b>")
        for r in cfg.get(grupo, []) or []:
            h = estado.get("viagens", {}).get(r["id"]) or {}
            normal = r.get("normal") or r.get("normal_noite")
            moeda = r.get("moeda", "BRL")
            if not h.get("melhor"):
                linhas.append(f"• {e(r['nome'])}: nenhuma oferta vista")
                continue
            m, u = h["melhor"], h["ultimo"]
            comprado = " · ✈️ já comprado" if r["id"] in estado.get("viagens_compradas", {}) else ""
            linhas.append(f"• {e(r['nome'])}: melhor {brl(m['valor'], moeda)} em {m['quando'][8:10]}/{m['quando'][5:7]} "
                          f"(<a href=\"{e(m['link'], quote=True)}\">link</a>) · último {brl(u['valor'], moeda)} em "
                          f"{u['quando'][8:10]}/{u['quando'][5:7]} · total p/ {pessoas}: {brl(m['valor'] * pessoas, moeda)} · "
                          f"{regua(m['valor'], normal)}{comprado}")
    linhas.append("\nO monitor continua buscando até alguém tocar em ✈️ Já comprei num alerta.")
    return "\n".join(linhas)


def rodar(estado, cfg, notif, posts, sess, registrar_quase):
    if not cfg:
        return
    for post in posts:
        try:
            avaliar_post(estado, cfg, notif, post, sess, registrar_quase)
        except Exception as erro:  # noqa: BLE001
            print(f"[viagens] erro no post {post.get('id')}: {type(erro).__name__}: {erro}")
    prazos(estado, cfg, notif)
    corte = (agora() - timedelta(days=30)).isoformat()
    estado["viagens_materias"] = {k: v for k, v in estado.get("viagens_materias", {}).items() if v["quando"] >= corte}
