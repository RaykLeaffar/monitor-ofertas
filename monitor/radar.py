"""⚡ RADAR: avalia todo post dos canais que não é da LISTA e só avisa o que é raro de verdade."""
import html
import json
import re
from datetime import datetime, timedelta, timezone
from statistics import median

from bs4 import BeautifulSoup

from . import fontes, interacao, itens, preco, texto

STOP = {"de", "da", "do", "das", "dos", "com", "para", "por", "e", "em", "a", "o", "as", "os", "um", "uma",
        "no", "na", "kit", "novo", "nova", "original", "oferta", "promocao", "frete", "gratis", "cor", "preto",
        "branco", "branca", "preta", "cinza", "azul", "unidade", "unidades", "x", "r", "pix", "vista"}


def agora():
    return datetime.now(timezone.utc)


def _tem(termo: str, n: str) -> bool:
    return bool(itens._regex(termo).search(n))


def _algum(lista, n) -> str | None:
    return next((t for t in lista or [] if _tem(t, n)), None)


def tokens(s: str) -> set:
    n = re.sub(r"[^a-z0-9 ]", " ", texto.norm(s))
    return {t for t in n.split() if (len(t) > 1 or t.isdigit()) and t not in STOP}


def codigos(toks: set) -> set:
    """Códigos de modelo (letras e números juntos, ex.: 42ezvca12m5, s24, rtx4060)."""
    return {t for t in toks if re.search(r"\d", t) and re.search(r"[a-z]", t) and len(t) >= 3}


GENERICOS = {"casual", "original", "unissex", "hi", "wall", "split", "inverter", "frio", "quente", "bivolt",
             "110v", "127v", "220v", "voltagem", "lancamento", "oficial", "garantia", "btus", "btu", "esportivo",
             "corrida", "caminhada", "academia", "smart", "digital", "versao", "edicao", "modelo", "linha",
             "tam", "tamanho", "masc", "fem", "led", "wifi", "wi", "fi", "bluetooth", "sem", "fio"}


def similaridade(a: str, b: str) -> float:
    """a = nome do post, b = nome no Buscapé. 0 quando os dois têm palavras próprias que não batem
    (ex.: "Run Swift 3" x "Run Swift 2 Feminino", "Air Max Nuaxis" x "Air Max Excee")."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    ca, cb = codigos(ta), codigos(tb)
    if ca and cb:
        return 1.0 if ca & cb else 0.0  # código de modelo decide
    so_a, so_b = ta - tb - GENERICOS, tb - ta - GENERICOS
    if so_a and so_b:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


# ---------------- classificação ----------------

def categoria(cfg: dict, n: str) -> str | None:
    if _algum(cfg.get("excluir"), n):
        return None
    for cat in ("suplementos", "higiene", "roupas"):  # regras próprias primeiro
        if _algum(cfg["categorias"].get(cat), n):
            return cat
    for cat, termos in cfg["categorias"].items():
        if _algum(termos, n):
            return cat
    return None


UNIDADE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|gr|ml|l|litros?|un|unid\w*|caps\w*|comprimidos)\b")


def quantidade(nome: str) -> tuple[float, str] | None:
    """Quantidade total em kg, ml ou unidades (com "kit com 3", "2 x 900g", "leve 3 pague 2")."""
    n = texto.norm(nome)
    m = UNIDADE_RE.search(n)
    if not m:
        return None
    v, u = float(m[1].replace(",", ".")), m[2]
    if u in ("g", "gr"):
        v, u = v / 1000, "kg"
    elif u.startswith("l"):
        v, u = v * 1000, "ml"
    elif u not in ("kg", "ml"):
        u = "un"
    mult = re.search(r"(?:kit|combo|pack)\s*(?:com\s*)?(\d+)|(\d+)\s*x\s*\d|(\d+)\s*unidades", n)
    if mult:
        v *= int(next(g for g in mult.groups() if g))
    return v, u


def leve_pague(n: str) -> float:
    m = re.search(r"leve\s*(\d+)\s*,?\s*pague\s*(\d+)", n)
    return int(m[2]) / int(m[1]) if m else 1.0


# ---------------- preço normal (Buscapé: mediana dos últimos 40 dias) ----------------

def _mediana_buscape(html_pag: str) -> tuple[float | None, list]:
    soup = BeautifulSoup(html_pag, "html.parser")
    tag = soup.select_one("script#__NEXT_DATA__")
    if not tag:
        return None, []
    d = json.loads(tag.string or tag.get_text())
    st = (d.get("props") or {}).get("initialReduxState") or {}
    med = None
    for v in (st.get("priceTip") or {}).values():
        med = ((v or {}).get("priceTip") or {}).get("median_price") or med
    dias = []
    for v in ((st.get("priceHistory") or {}).get("priceHistory") or {}).values():
        dias += [x.get("price") for x in (v or {}).get("days", []) if x.get("price")]
    return (float(med) if med else (median(dias) if len(dias) >= 10 else None)), dias


def preco_normal(estado, nome: str, sess, cache_dias=3) -> dict | None:
    """Procura o produto no Buscapé e lê a mediana de 40 dias da página dele. Usa cache de 3 dias."""
    chave = " ".join(sorted(tokens(nome)))[:120]
    cache = estado.setdefault("radar_normal", {})
    c = cache.get(chave)
    if c and c["quando"] >= (agora() - timedelta(days=cache_dias)).isoformat():
        return c.get("dado")
    dado = None
    termo = " ".join(list(dict.fromkeys(re.sub(r"[^\w\s-]", " ", nome).split()))[:9])
    hits = fontes.parse_busca_buscape(fontes.baixar_busca_buscape(termo, sess))
    produtos_hits = [h for h in hits if "/lead?" not in h["link"]]
    melhor = max(produtos_hits, key=lambda h: similaridade(nome, h["nome"]), default=None)
    if melhor and similaridade(nome, melhor["nome"]) >= 0.6:
        med, dias = _mediana_buscape(fontes.baixar_pagina(melhor["link"], sess))
        if med:
            dado = {"normal": round(med, 2), "fonte": "mediana de 40 dias do Buscapé", "nome": melhor["nome"],
                    "link": melhor["link"], "atual": melhor["preco"], "min40": min(dias) if dias else None}
    cache[chave] = {"quando": agora().isoformat(), "dado": dado}
    return dado


def normal_proprio(estado, chave: str, por_unidade=False) -> float | None:
    """Mediana do que o próprio monitor já viu (pelo menos 5 registros em 7+ dias)."""
    h = estado.get("radar_hist", {}).get(chave) or []
    if len(h) < 5 or h[-1][0] < (h[0][0] if h else "") or \
            datetime.fromisoformat(h[-1][0]) - datetime.fromisoformat(h[0][0]) < timedelta(days=7):
        return None
    return median(p for _, p in h)


def registrar_hist(estado, chave: str, valor: float):
    h = estado.setdefault("radar_hist", {}).setdefault(chave, [])
    h.append([agora().isoformat(timespec="minutes"), round(valor, 4)])
    del h[:-60]


# ---------------- nota ----------------

def pontos_desconto(d: float) -> float:
    if d <= 0.20:
        return 0.0
    if d <= 0.40:
        return (d - 0.20) / 0.20 * 30
    return min(40.0, 30 + (d - 0.40) / 0.15 * 10)


def pontos_economia(v: float) -> float:
    if v <= 0:
        return 0.0
    if v <= 300:
        return v / 300 * 10
    return min(20.0, 10 + (v - 300) / 500 * 10)


def pontos_raridade(cfg, n: str) -> tuple[float, str | None]:
    forte = _algum(cfg.get("raridade", {}).get("forte"), n)
    if forte:
        return 25.0, forte
    media = _algum(cfg.get("raridade", {}).get("media"), n)
    return (12.0, media) if media else (0.0, None)


def assinatura(nome: str, final: float) -> str:
    t = sorted(tokens(nome))[:8]
    return " ".join(t) + f"|{round(final / 20) * 20:.0f}"


def confirmacoes(estado, assin: str, canal: str) -> int:
    reg = estado.setdefault("radar_vistos", {})
    corte = (agora() - timedelta(hours=24)).isoformat()
    canais = {c: q for c, q in (reg.get(assin) or {}).items() if q >= corte}
    canais[canal] = agora().isoformat()
    reg[assin] = canais
    return len(canais)


def tamanhos_ok(cfg_roupas, n: str) -> str:
    """'ok', 'sem_info' ou 'nao' (lista tamanhos e o seu não está)."""
    m = re.search(r"tamanhos?\s*:?\s*([a-z0-9 ,/e-]{1,60})", n)
    if not m:
        return "sem_info"
    disp = set(re.findall(r"\b(pp|p|m|gg|g|xg|\d{2})\b", m[1]))
    meus = set()
    for v in (cfg_roupas.get("tamanhos") or {}).values():
        meus |= {str(x) for x in v}
    return "ok" if disp & meus else "nao"


# ---------------- avaliação de um post ----------------

def avaliar_post(estado, cfg, cupons_cfg, notif, post, oferta, sess, orcamento: list, registrar_quase) -> None:
    n = texto.norm(post["texto"])
    if not oferta.get("preco") or oferta.get("_casou"):
        return  # sem preço, ou já foi para a LISTA (prioridade da LISTA)
    cat = categoria(cfg, n)
    if not cat:
        return
    regras = cfg.get(cat) if cat in ("suplementos", "roupas", "higiene") else None
    loja = oferta.get("loja")
    if loja not in set(cfg.get("lojas_confiaveis", [])):
        return
    if regras and regras.get("lojas") and loja not in regras["lojas"]:
        return
    nome = texto.nome_produto(post["texto"]) or oferta.get("titulo") or ""
    calc = preco.calcular(oferta["preco"], loja, cupons_cfg, oferta)
    final = calc["final"] * leve_pague(n)
    minimo = (regras or {}).get("preco_minimo", cfg.get("preco_minimo", 150))
    if final < minimo:
        return
    motivos, avisos = [], []

    # regras próprias: marca conhecida, perfume só em lojas confiáveis, tamanho
    if cat == "suplementos":
        if not (_algum(regras.get("marcas"), n) and re.search(r"\b(creatina|whey)\b", n)):
            return
    if cat == "roupas":
        if not _algum(regras.get("marcas"), n):
            return
        t = tamanhos_ok(regras, n)
        if t == "nao":
            return
        if t == "sem_info":
            avisos.append("conferir tamanho (camiseta G, calça 42/44, tênis 41)")
    if cat == "higiene":
        eh_perfume = bool(re.search(r"\b(perfume|eau de|edp|edt|colonia)\b", n))
        if eh_perfume:
            if not _algum(regras.get("perfume_marcas"), n):
                return
            if loja not in set(regras.get("perfume_lojas", [])) and loja != "amazon":
                return
            if loja == "amazon":
                avisos.append("perfume: só comprar se for vendido e entregue pela Amazon (falsificação)")
        elif not _algum(regras.get("marcas"), n):
            return
        if "programe e poupe" in n or "recorrencia" in n:
            avisos.append("preço com Programe e Poupe (dá para cancelar a recorrência depois)")
    if "queima" in n or "validade" in n:
        m = re.search(r"validade[^\n]{0,30}", post["texto"], re.I)
        avisos.append(m[0] if m else "queima de estoque: confira a validade")
    if loja in set(cfg.get("marketplaces", [])):
        avisos.append("conferir se o vendedor é a loja oficial/a própria loja")

    # pré-filtro barato antes de gastar acessos ao Buscapé
    rar, termo_rar = pontos_raridade(cfg, n)
    de = texto.preco_antigo(post["texto"])
    pista = (de and de > 0 and 1 - oferta["preco"] / de >= 0.30) or rar > 0 or regras is not None
    assin = assinatura(nome, final)
    conf = confirmacoes(estado, assin, post["canal"])
    if not pista and conf < 2:
        return
    if orcamento[0] <= 0:
        return
    orcamento[0] -= 1

    # preço normal
    qtd = quantidade(nome) if regras else None
    chave_hist = f"{cat}|{' '.join(sorted(tokens(nome)))[:100]}"
    try:
        ref = preco_normal(estado, nome, sess)
    except Exception as erro:  # noqa: BLE001 - o radar não derruba a execução
        print(f"[radar] Buscapé falhou para '{nome[:50]}': {type(erro).__name__}")
        ref = None
    normal, fonte_normal = None, None
    if ref:
        normal, fonte_normal = ref["normal"], ref["fonte"]
        qtd_ref = quantidade(ref["nome"]) if qtd else None
        if qtd and qtd_ref and qtd_ref[1] == qtd[1] and qtd_ref[0] > 0:
            normal = normal * qtd[0] / qtd_ref[0]  # compara pelo preço por kg/ml/unidade
    unit = final / qtd[0] if qtd and qtd[0] else None
    registrar_hist(estado, chave_hist, unit if unit else final)
    if normal is None:
        proprio = normal_proprio(estado, chave_hist)
        if proprio:
            normal = proprio * qtd[0] if (unit and qtd) else proprio
            fonte_normal = "mediana do histórico do monitor"
    if normal is None:
        return  # sem preço normal confiável não dá nota

    d = 1 - final / normal
    economia = normal - final
    if economia <= 0:
        return
    if ref and ref.get("atual") and ref["atual"] <= final * 1.03:
        conf = max(conf, 2)
    p_desc, p_econ = pontos_desconto(d), pontos_economia(economia)
    p_conf = 15.0 if conf >= 2 else 0.0
    nota = round(p_desc + p_econ + rar + p_conf)
    motivos.append(f"{d * 100:.0f}% abaixo do normal ({p_desc:.0f} pts)")
    motivos.append(f"economia de {preco.brl(economia)} ({p_econ:.0f} pts)")
    if rar:
        motivos.append(f"\"{termo_rar}\" ({rar:.0f} pts)")
    if p_conf:
        motivos.append("confirmada em 2+ fontes (15 pts)")

    # regras próprias decidem pelo desconto mínimo, não pela nota
    if regras:
        dispara = d * 100 >= regras.get("desconto_minimo", 40)
        if cat == "roupas" and re.search(r"(60|70|80)\s*%\s*off.*(site todo|loja toda|outlet)|outlet.*(60|70|80)\s*%", n):
            dispara = True
            motivos.append("queima/outlet com 60%+ no site todo")
        nota = max(nota, cfg.get("nota_alerta", 70)) if dispara else min(nota, cfg.get("nota_alerta", 70) - 1)

    item = {"nome": nome, "nota": nota, "final": round(final, 2), "normal": round(normal, 2), "loja": loja,
            "link": next(iter(post["links"]), post["url"]), "post": post["url"], "canal": post["canal"],
            "data": agora().isoformat(), "motivo": "; ".join(motivos)}
    print(f"[radar] nota {nota}: {nome[:60]} {preco.brl(final)} (normal {preco.brl(normal)})")
    if nota < cfg.get("nota_resumo", 55):
        return
    if nota < cfg.get("nota_alerta", 70):
        estado.setdefault("radar_quase", []).append(item)
        return
    chave = f"radar|{assin}|{loja}"
    if interacao.ignorado(estado, chave):
        return
    anterior = estado.setdefault("radar_alertados", {}).get(chave)
    if anterior and anterior["quando"] >= (agora() - timedelta(hours=24)).isoformat() and \
            final >= anterior["final"] - 0.5:
        return  # mesma oferta em 24 h: só reenvia se o preço cair
    msg = formatar(item, calc, oferta, fonte_normal, ref, unit, qtd, avisos, d, economia)
    dados = {"nome": nome, "preco": round(final, 2), "loja": loja, "link": item["link"], "termo": nome,
             "chave_produto": chave}
    if interacao.alertar(estado, notif, msg, chave=chave, tipo="radar", destino="radar", repetir=False,
                         dados=dados):
        estado["radar_alertados"][chave] = {"quando": agora().isoformat(), "final": final}


def formatar(item, calc, oferta, fonte_normal, ref, unit, qtd, avisos, d, economia) -> str:
    e = html.escape
    linhas = [f"⚡ <b>RADAR · nota {item['nota']}</b>",
              f"<b>{e(item['nome'])}</b>",
              f"<b>{preco.brl(item['final'])}</b> final · normal {preco.brl(item['normal'])} "
              f"({e(fonte_normal)}) · economia {preco.brl(economia)} ({d * 100:.0f}%)"]
    if unit and qtd:
        u = {"kg": "kg", "ml": "ml", "un": "unidade"}[qtd[1]]
        fator = 100 if qtd[1] == "ml" else 1
        linhas.append(f"Preço por {'100 ml' if fator == 100 else u}: {preco.brl(unit * fator)}")
    passos = " ".join(f"{'−' if v < 0 else '+'} {e(t)}" if v else f"· {e(t)}" for t, v in calc["passos"])
    linhas.append(f"{e(oferta.get('loja_nome') or '')}: {preco.brl(calc['anunciado'])} {passos}".rstrip())
    if calc["condicoes"]:
        linhas.append("Condições: " + e("; ".join(calc["condicoes"])))
    for cb in calc["cashback"]:
        linhas.append(f"+ {e(cb['nome'])} {cb['percentual']:g}% (~{preco.brl(cb['valor'])})")
    linhas.append("Por que a nota: " + e(item["motivo"]))
    if any(t in item["motivo"] for t in ("erro de preco", "bug", "preco bugado", "tarifa erro")):
        linhas.append("⚠️ Erro de preço: a loja pode cancelar o pedido. Vale comprar rápido, sem contar com a entrega.")
    for a in avisos:
        linhas.append("⚠️ " + e(a))
    fim = f"Fonte: @{e(item['canal'])} · <a href=\"{e(item['post'], quote=True)}\">post</a> · " \
          f"<a href=\"{e(item['link'], quote=True)}\">oferta</a>"
    if ref and ref.get("link"):
        fim += f" · <a href=\"{e(ref['link'], quote=True)}\">histórico</a>"
    linhas.append(fim)
    return "\n".join(linhas)


def rodar(estado, cfg, cupons_cfg, notif, posts, sess, registrar_quase):
    if not cfg:
        return
    orcamento = [int(cfg.get("consultas_por_execucao", 4))]
    for post in posts:
        try:
            avaliar_post(estado, cfg, cupons_cfg, notif, post, post["_oferta"], sess, orcamento, registrar_quase)
        except Exception as erro:  # noqa: BLE001
            print(f"[radar] erro no post {post.get('id')}: {type(erro).__name__}: {erro}")
    corte = (agora() - timedelta(days=8)).isoformat()
    estado["radar_quase"] = [q for q in estado.get("radar_quase", []) if q["data"] >= corte][-300:]
    estado["radar_alertados"] = {k: v for k, v in estado.get("radar_alertados", {}).items() if v["quando"] >= corte}
    estado["radar_normal"] = {k: v for k, v in estado.get("radar_normal", {}).items() if v["quando"] >= corte}
    corte24 = (agora() - timedelta(hours=24)).isoformat()
    estado["radar_vistos"] = {k: v for k, v in estado.get("radar_vistos", {}).items()
                              if any(q >= corte24 for q in v.values())}
    if len(estado.get("radar_hist", {})) > 2000:
        mais_novos = sorted(estado["radar_hist"].items(), key=lambda kv: kv[1][-1][0])[-1500:]
        estado["radar_hist"] = dict(mais_novos)
