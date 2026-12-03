"""Adaptadores de fonte. Cada um baixa e interpreta uma página; erros sobem para o chamador."""
import json
from datetime import datetime

import requests
from bs4 import BeautifulSoup

USER_AGENT = "monitor-ofertas/1.0 (+uso pessoal; le so paginas publicas, 1 req/fonte/execucao)"
NAVEGADOR_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 monitor-ofertas/1.0"
)


def sessao():
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9"})
    return s


# ---------- camada 1: canais públicos do Telegram (t.me/s/<canal>) ----------

def baixar_canal(canal: str, s: requests.Session) -> str:
    r = s.get(f"https://t.me/s/{canal}", timeout=20)
    r.raise_for_status()
    if "tgme_widget_message" not in r.text:
        raise RuntimeError("página sem posts (canal sem prévia pública ou HTML mudou)")
    return r.text


def parse_canal(html: str, canal: str):
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    for msg in soup.select(".tgme_widget_message[data-post]"):
        corpo = msg.select_one(".tgme_widget_message_text")
        if not corpo:
            continue
        for br in corpo.find_all("br"):
            br.replace_with("\n")
        tempo = msg.select_one("time[datetime]")
        posts.append({
            "id": msg["data-post"],
            "canal": canal,
            "quando": datetime.fromisoformat(tempo["datetime"]) if tempo else None,
            "texto": corpo.get_text(""),
            "links": [a["href"] for a in corpo.select("a[href]") if a["href"].startswith("http")],
            "url": f"https://t.me/{msg['data-post']}",
        })
    return posts


# ---------- camada 2: busca no Buscapé (ofertas de centenas de lojas, com o nome da loja) ----------

BUSCAPE = "https://www.buscape.com.br"


def baixar_busca_buscape(termo: str, s: requests.Session) -> str:
    r = s.get(f"{BUSCAPE}/search", params={"q": termo}, timeout=25, headers={"User-Agent": NAVEGADOR_UA})
    r.raise_for_status()
    return r.text


def parse_busca_buscape(html: str):
    """Lê os resultados da busca do Buscapé (dados do __NEXT_DATA__).
    Cada resultado é uma oferta de uma loja ou um produto com o menor preço entre várias lojas."""
    soup = BeautifulSoup(html, "html.parser")
    tag = soup.select_one("script#__NEXT_DATA__")
    if not tag:
        raise RuntimeError("busca do Buscapé sem __NEXT_DATA__ (bloqueio ou layout mudou)")
    dados = json.loads(tag.string or tag.get_text())
    hits = (((dados.get("props") or {}).get("initialReduxState") or {}).get("hits") or {}).get("hits")
    if hits is None:
        raise RuntimeError("busca do Buscapé sem a lista de resultados (layout mudou)")
    resultados = []
    for h in hits:
        preco = _num(h.get("price"))
        if not preco or not h.get("name"):
            continue
        loja = h.get("merchantName") or (h.get("bestOffer") or {}).get("merchantName")
        if h.get("type") == "offer" and h.get("url"):
            link = BUSCAPE + h["url"]
        elif h.get("seoUrl"):
            link = f"{BUSCAPE}/{h.get('categorySeoUrl')}/{h['seoUrl']}"
        else:
            continue
        lojas = h.get("storeCount") or 0
        cb = ((h.get("cashback") or {}).get("formula") or {}).get("cashbackRate")
        resultados.append({
            "id": h.get("objectId") or link,
            "nome": h["name"].strip(),
            "preco": preco,
            "loja_nome": loja or (f"menor preço entre {lojas} lojas" if lojas else "loja não informada"),
            "link": link,
            "cashback_pct": round(float(cb) * 100, 2) if cb else None,
        })
    return resultados


def ofertas_produto_buscape(html: str):
    """Ofertas de cada loja na página de um produto do Buscapé (com o nome, que traz a voltagem)."""
    soup = BeautifulSoup(html, "html.parser")
    tag = soup.select_one("script#__NEXT_DATA__")
    if not tag:
        raise RuntimeError("página de produto do Buscapé sem __NEXT_DATA__")
    st = (json.loads(tag.string or tag.get_text()).get("props") or {}).get("initialReduxState") or {}
    lista = (st.get("offers") or {}).get("offerList") or []
    return [{"nome": o.get("name") or "", "preco": _num(o.get("price")), "loja_nome": o.get("sellerName") or ""}
            for o in lista if _num(o.get("price"))]


# ---------- camada 3: páginas de produto (lojas e comparadores) ----------

def baixar_pagina(url: str, s: requests.Session) -> str:
    r = s.get(url, timeout=25, headers={"User-Agent": NAVEGADOR_UA})
    r.raise_for_status()
    return r.text


def _num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def _produtos_ld(dado):
    if isinstance(dado, list):
        for d in dado:
            yield from _produtos_ld(d)
    elif isinstance(dado, dict):
        tipo = dado.get("@type")
        tipos = tipo if isinstance(tipo, list) else [tipo]
        if "Product" in tipos or "ProductGroup" in tipos:
            yield dado
        for k in ("@graph", "mainEntity", "itemListElement", "item"):
            if k in dado:
                yield from _produtos_ld(dado[k])


def parse_pagina(html: str):
    """Lê o preço de uma página de produto via JSON-LD (schema.org) ou metatags.
    Retorna {"preco", "nome", "disponivel"} ou None."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            dado = json.loads(tag.string or tag.get_text() or "")
        except json.JSONDecodeError:
            continue
        for prod in _produtos_ld(dado):
            ofertas = prod.get("offers") or []
            ofertas = ofertas if isinstance(ofertas, list) else [ofertas]
            precos, disponivel = [], False
            for o in ofertas:
                if not isinstance(o, dict):
                    continue
                if "OutOfStock" not in str(o.get("availability", "")):
                    disponivel = True
                p = _num(o.get("lowPrice")) or _num(o.get("price"))
                if p is None and isinstance(o.get("priceSpecification"), dict):
                    p = _num(o["priceSpecification"].get("price"))
                if p:
                    precos.append(p)
            if precos:
                return {"preco": min(precos), "nome": prod.get("name", ""), "disponivel": disponivel}
    for sel in ('meta[property="product:price:amount"]', 'meta[property="og:price:amount"]',
                'meta[itemprop="price"]', '[itemprop="price"][content]'):
        tag = soup.select_one(sel)
        if tag and _num(tag.get("content")):
            titulo = soup.select_one('meta[property="og:title"]')
            return {"preco": _num(tag["content"]), "nome": titulo.get("content", "") if titulo else "",
                    "disponivel": True}
    return None
