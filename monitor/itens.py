"""Casa o texto de uma oferta com os itens de produtos.yaml."""
import re
from functools import lru_cache

from .texto import norm


@lru_cache(maxsize=None)
def _regex(termo: str):
    """Palavra inteira por padrão; termo terminado em * casa como prefixo (louca* -> loucas)."""
    t = norm(termo).strip()
    prefixo = t.endswith("*")
    t = t.rstrip("*")
    corpo = r"[\s-]+".join(re.escape(p) for p in re.split(r"[\s-]+", t))
    return re.compile(r"(?<![a-z0-9])" + corpo + ("" if prefixo else r"(?![a-z0-9])"))


def _tem(termo, n):
    return bool(_regex(termo).search(n))


def casa(item: dict, texto: str, preco: float | None = None) -> bool:
    n = norm(texto)
    if any(_tem(t, n) for t in item.get("excluir", [])):
        return False
    grupos = item.get("todas", [])
    por_grupos = bool(grupos) and all(
        any(_tem(t, n) for t in (g if isinstance(g, list) else [g])) for g in grupos
    )
    por_modelo = any(_tem(t, n) for t in item.get("modelos", []))
    if not (por_grupos or por_modelo):
        return False
    if item.get("voltagem") == 220:
        so_127 = re.search(r"(?<![0-9])(127|110)\s*v\b", n) and not re.search(r"220\s*v|bivolt", n)
        if so_127:
            return False
    if preco is not None and preco < item.get("preco_min", 0):
        return False
    return True
