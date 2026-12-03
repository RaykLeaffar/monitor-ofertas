"""Extração de preço, loja, cupom e condições do texto de um post de ofertas."""
import re
import unicodedata
from urllib.parse import urlparse

NUM = r"\d{1,3}(?:[.,]\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRECO_RE = re.compile(
    rf"(?P<pre>R\$\s*|\b(?:por|de)\s*:\s*(?:R\$\s*)?)(?P<num>{NUM})", re.IGNORECASE
)

# loja canônica -> nomes como aparecem nos posts / domínios dos links
LOJAS = {
    "mercadolivre": ["mercado livre", "mercadolivre", "meli.la", "mercadolivre.com"],
    "magalu": ["magazine luiza", "magalu", "magazineluiza", "magazinevoce"],
    "amazon": ["amazon", "amzn.to", "amzn"],
    "kabum": ["kabum"],
    "casasbahia": ["casas bahia", "casasbahia"],
    "pontofrio": ["ponto frio", "pontofrio", "ponto"],
    "extra": ["extra"],
    "shopee": ["shopee"],
    "aliexpress": ["aliexpress", "s.click.aliexpress"],
    "fastshop": ["fast shop", "fastshop"],
    "webcontinental": ["webcontinental"],
    "carrefour": ["carrefour"],
    "americanas": ["americanas"],
    "samsung": ["samsung"],
    "jbl": ["jbl"],
    "xiaomi": ["xiaomi", "mi store"],
    "electrolux": ["electrolux"],
    "brastemp": ["brastemp"],
    "midea": ["midea"],
    "playstation": ["playstation store", "playstation direct"],
    "centauro": ["centauro"], "netshoes": ["netshoes"], "dafiti": ["dafiti"], "zattini": ["zattini"],
    "renner": ["renner", "lojas renner"], "riachuelo": ["riachuelo"], "nike": ["nike.com", "loja nike", "nike store"],
    "adidas": ["adidas.com", "loja adidas"], "puma": ["puma.com", "loja puma"], "sephora": ["sephora"],
    "belezanaweb": ["beleza na web", "belezanaweb"], "epoca": ["epoca cosmeticos", "epocacosmeticos"],
    "boticario": ["o boticario", "boticario"], "natura": ["natura"], "drogasil": ["drogasil"],
    "drogaraia": ["droga raia", "drogaraia"], "paguemenos": ["pague menos", "paguemenos"],
    "leroymerlin": ["leroy merlin", "leroymerlin"], "madeiramadeira": ["madeiramadeira", "madeira madeira"],
    "dell": ["dell.com", "loja dell"], "lenovo": ["lenovo.com", "loja lenovo"], "apple": ["apple.com", "apple store"],
    "growth": ["growth supplements", "gsuplementos"], "maxtitanium": ["maxtitanium", "max titanium"],
    "integralmedica": ["integralmedica"], "dux": ["dux nutrition", "duxnutrition"], "probiotica": ["probiotica"],
    "darkness": ["darkness"], "essential": ["essential nutrition"],
}
NOMES_LOJA = {
    "mercadolivre": "Mercado Livre", "magalu": "Magalu", "amazon": "Amazon", "kabum": "KaBuM",
    "casasbahia": "Casas Bahia", "pontofrio": "Ponto", "extra": "Extra", "shopee": "Shopee",
    "aliexpress": "AliExpress", "fastshop": "Fast Shop", "webcontinental": "Webcontinental",
    "carrefour": "Carrefour", "americanas": "Americanas", "samsung": "Samsung", "jbl": "JBL",
    "xiaomi": "Xiaomi", "electrolux": "Electrolux", "brastemp": "Brastemp", "midea": "Midea",
    "playstation": "PlayStation Store", "centauro": "Centauro", "netshoes": "Netshoes", "dafiti": "Dafiti",
    "zattini": "Zattini", "renner": "Renner", "riachuelo": "Riachuelo", "nike": "Nike", "adidas": "Adidas",
    "puma": "Puma", "sephora": "Sephora", "belezanaweb": "Beleza na Web", "epoca": "Época Cosméticos",
    "boticario": "O Boticário", "natura": "Natura", "drogasil": "Drogasil", "drogaraia": "Droga Raia",
    "paguemenos": "Pague Menos", "leroymerlin": "Leroy Merlin", "madeiramadeira": "MadeiraMadeira",
    "dell": "Dell", "lenovo": "Lenovo", "apple": "Apple", "growth": "Growth", "maxtitanium": "Max Titanium",
    "integralmedica": "Integralmedica", "dux": "Dux", "probiotica": "Probiótica", "darkness": "Darkness",
    "essential": "Essential Nutrition",
}

CUPOM_STOP = {"ABAIXO", "AQUI", "PARA", "COM", "NA", "NO", "DE", "DA", "DO", "OFF", "PIX", "APP"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def texto_sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def to_float(s: str) -> float:
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)(?:,(\d{1,2}))?", s)
    if m:
        return float(re.sub(r"[.,]", "", m[1]) + "." + (m[2] or "0"))
    return float(s.replace(",", "."))


def _candidatos(texto: str):
    linhas = texto.split("\n")
    for i, linha in enumerate(linhas):
        prox = linhas[i + 1] if i + 1 < len(linhas) else ""
        for m in PRECO_RE.finditer(linha):
            antes = norm(linha[: m.start()]) + norm(m["pre"])
            depois = norm(linha[m.end():])
            valor = to_float(m["num"])
            antigo = bool(
                re.search(r"\bde\s*:?\s*(r\$)?\s*$", antes) and not re.search(r"partir de\s*:?\s*(r\$)?\s*$", antes)
            ) or bool(re.search(r"\b(mais de|custa|era|antes|economi)", antes))
            ignorar = bool(
                re.search(r"(cupom|desconto|cashback|frete|acima|minimo|compras|teto|limite|ate)\s*(de\s*)?(r\$)?\s*$", antes)
                or re.search(r"\d+\s*x\s*(de\s*)?(r\$)?\s*$", antes)
                or re.match(r"\s*(off|de desconto|de cashback|em compras|de frete|cada|/ ?un|a unidade|por unidade)", depois)
                or valor <= 0
            )
            ctx = antes + " " + depois + " " + norm(prox)
            pag = None
            if re.search(r"\bpix\b", ctx):
                pag = "pix"
            elif re.search(r"a vista", ctx):
                pag = "à vista"
            elif re.search(r"parcelad|\d+\s*x\b", depois + " " + norm(prox)):
                pag = "parcelado"
            yield {"valor": valor, "antigo": antigo, "ignorar": ignorar, "pagamento": pag}


def extrair_preco(texto: str):
    """Retorna (preco, forma_de_pagamento). Prioriza o valor no Pix/à vista."""
    validos = [c for c in _candidatos(texto) if not c["antigo"] and not c["ignorar"]]
    if not validos:
        return None, None
    vista = [c for c in validos if c["pagamento"] in ("pix", "à vista")]
    if vista:
        c = min(vista, key=lambda c: c["valor"])
    else:
        c = validos[0]
    return c["valor"], c["pagamento"]


def preco_antigo(texto: str):
    """Maior preço "de" do post (só usado como pista; nunca como preço normal)."""
    antigos = [c["valor"] for c in _candidatos(texto) if c["antigo"] and not c["ignorar"]]
    return max(antigos) if antigos else None


def nome_produto(texto: str) -> str:
    """A linha que descreve o produto (no Pechinchou é a que começa com "•")."""
    linhas = [l.strip() for l in texto.split("\n") if l.strip()]
    for l in linhas:
        if l.startswith("•"):
            return _limpa(l.lstrip("•⁠ "))[:140]
    for l in linhas:
        lim = _limpa(l)
        if len(lim) > 8 and not re.search(r"(?i)^(r\$|por:|de:|cupom|💰|📍|➡|👉|🛒 http)", l):
            return re.sub(r"(?i)\s+com \d+% de desconto.*$", "", lim)[:140]
    return ""


def loja_canonica(nome: str):
    n = norm(nome)
    for chave, aliases in LOJAS.items():
        for a in aliases:
            if re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", n):
                return chave
    return None


def _limpa(s: str) -> str:
    s = re.sub(r"[^\w\s.,&+%$/-]", "", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip(" .:-")


def extrair_loja(texto: str, links=()):
    """Retorna (chave_canonica_ou_None, nome_exibido)."""
    padroes = [
        r"📍\s*\n?\s*([^\n]+)",
        r"oferta n[ao]s?\s+([^\n:]+):",
        r"\bAchado\s+([^\n]+)",
        r"\bPor R\$\s*[\d.,]+\s+(?:à vista\s+)?n[ao]s?\s+([^\n]+)",
        r"à vista\s*\(([^)\n]+)\)",
        r"\bna loja\s+([^\n]+)",
    ]
    for p in padroes:
        m = re.search(p, texto, re.IGNORECASE)
        if m:
            nome = _limpa(m[1])
            if nome and nome.lower() not in ("promobit", "pelando"):
                return loja_canonica(nome), nome
    for url in links:
        host = urlparse(url).netloc.lower()
        chave = loja_canonica(host.replace("www.", ""))
        if chave:
            return chave, NOMES_LOJA.get(chave, chave)
    return None, None


def extrair_cupons(texto: str):
    cupons = []
    for m in re.finditer(r"(?i:cupo(?:m|ns))\s*:?\s*([A-Z0-9À-Ý][A-Z0-9À-Ý_-]{3,24})(?![\w-])", texto):
        c = texto_sem_acento(m[1])
        if c not in CUPOM_STOP and not c.isdigit() and c not in cupons:
            cupons.append(c)
    return cupons


def extrair_cashback(texto: str):
    n = norm(texto)
    m = re.search(r"cashback[^\n%]{0,40}?(\d+(?:[.,]\d+)?)\s*%", n) or re.search(
        r"(\d+(?:[.,]\d+)?)\s*%\s*(?:de\s+)?(?:volta|cashback)", n
    )
    if not m:
        return None
    linha = next((l for l in texto.split("\n") if "cashback" in norm(l) or "volta" in norm(l)), "")
    return {"percentual": float(m[1].replace(",", ".")), "texto": linha.strip()}


def extrair_condicoes(texto: str):
    n = norm(texto)
    conds = []
    regras = [
        (r"aplicar cupom|ative o cupom|resgat\w* (o )?cupom|cupom na pagina", "aplicar/resgatar cupom na página do produto"),
        (r"\b(no|pelo|so no|somente no|exclusivo (do|no)) app\b|aplicativo", "só no app"),
        (r"\bprime\b", "precisa de Amazon Prime"),
        (r"meli\s*\+|meli plus|nivel 6", "precisa de Meli+/nível no Mercado Livre"),
        (r"primeira compra|novos? (clientes?|usuarios?)|conta nova", "primeira compra / conta nova"),
        (r"\bnupay\b", "pagar com NuPay"),
        (r"cartao (da loja|magalu|mercado pago|submarino|americanas|[a-z]+ ?card)|com o cartao", "cartão específico"),
        (r"\bcupom\b.*\bacima de\b|\bacima de r\$", "valor mínimo de compra"),
    ]
    for p, desc in regras:
        if re.search(p, n):
            conds.append(desc)
    return conds


def frete_gratis(texto: str) -> bool:
    return bool(re.search(r"frete gratis|frete gratuito|frete free", norm(texto)))


def extrair_oferta(texto: str, links=()):
    preco, pagamento = extrair_preco(texto)
    loja, loja_nome = extrair_loja(texto, links)
    titulo = next((l.strip() for l in texto.split("\n") if len(_limpa(l)) > 8), "")
    return {
        "preco": preco,
        "pagamento": pagamento,
        "loja": loja,
        "loja_nome": loja_nome or "loja não identificada",
        "cupons": extrair_cupons(texto),
        "cashback": extrair_cashback(texto),
        "condicoes": extrair_condicoes(texto),
        "frete_gratis": frete_gratis(texto),
        "titulo": titulo[:140],
    }
