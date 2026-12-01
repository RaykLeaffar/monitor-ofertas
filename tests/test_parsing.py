"""Parsing com HTML real salvo dos canais em 01/12/2026 (tests/fixtures)."""
from pathlib import Path

import pytest

from monitor import fontes, texto

FIX = Path(__file__).parent / "fixtures"
CANAIS = ["cupons_desconto", "pelandobr", "achadosdotb", "pechinchou", "gurudaspromos"]


def posts(canal):
    return {p["id"]: p for p in fontes.parse_canal((FIX / f"{canal}.html").read_text(encoding="utf-8"), canal)}


@pytest.mark.parametrize("canal", CANAIS)
def test_canal_tem_posts_com_id_data_e_texto(canal):
    ps = posts(canal)
    assert len(ps) >= 15
    for pid, p in ps.items():
        assert pid.startswith(canal + "/")
        assert p["quando"] is not None and p["quando"].tzinfo is not None
        assert p["texto"].strip()


@pytest.mark.parametrize("canal", CANAIS)
def test_quase_todo_post_tem_preco(canal):
    ps = posts(canal).values()
    com_preco = [p for p in ps if texto.extrair_preco(p["texto"])[0]]
    assert len(com_preco) / len(ps) >= 0.85


@pytest.mark.parametrize("pid, preco, pagamento, loja, cupons", [
    # Promobit: "Por R$ X na Loja"
    ("cupons_desconto/84979", 109.00, None, "magalu", []),
    ("cupons_desconto/84969", 4448.80, None, "magalu", []),
    # Pelando: 💰 R$ X · 📍 Loja
    ("pelandobr/103889", 139.96, None, "mercadolivre", []),
    ("pelandobr/103873", 89.00, None, "kabum", []),
    # Achados do TB: "De R$ A / R$ B" e cupom em outra linha
    ("achadosdotb/13142", 199.00, None, "magalu", []),
    ("achadosdotb/13144", 458.00, None, "mercadolivre", ["HOMETECH"]),
    ("achadosdotb/13129", 3099.00, "parcelado", None, ["25IMPERDIVEL"]),
    # Pechinchou: "Custa mais de R$ 3500" antes do preço real; Pix/Parcelado na mesma linha
    ("pechinchou/243404", 2649.00, "parcelado", "mercadolivre", ["HOMETECH"]),
    ("pechinchou/243401", 288.00, "pix", "amazon", []),
    ("pechinchou/243386", 2559.00, "pix", "magalu", []),
    ("pechinchou/243390", 23.00, "à vista", "mercadolivre", []),  # ignora "R$1,53 CADA"
    # Guru: "De: R$ 5,099" (vírgula como milhar) e "Por: 66,98" sem R$
    ("gurudaspromos/53084", 4498.61, None, "mercadolivre", ["HOMETECH"]),
    ("gurudaspromos/53085", 1019.98, None, "magalu", []),
    ("gurudaspromos/53087", 66.98, None, "mercadolivre", []),
])
def test_ofertas_reais(pid, preco, pagamento, loja, cupons):
    p = posts(pid.split("/")[0])[pid]
    o = texto.extrair_oferta(p["texto"], p["links"])
    assert o["preco"] == pytest.approx(preco)
    assert o["pagamento"] == pagamento
    assert o["loja"] == loja
    assert o["cupons"] == cupons


def test_condicoes_reais():
    p = posts("pechinchou")["pechinchou/243398"]
    assert any("Meli+" in c for c in texto.extrair_condicoes(p["texto"]))
    p = posts("pechinchou")["pechinchou/243402"]
    assert any("cupom na página" in c for c in texto.extrair_condicoes(p["texto"]))
    p = posts("pechinchou")["pechinchou/243401"]
    assert texto.frete_gratis(p["texto"])


@pytest.mark.parametrize("s, v", [
    ("4.498,61", 4498.61), ("1699,90", 1699.90), ("5,099", 5099), ("2.649", 2649),
    ("288", 288), ("66,98", 66.98), ("3449", 3449), ("39.90", 39.90), ("1.234.567,8", 1234567.8),
])
def test_numeros_brasileiros(s, v):
    assert texto.to_float(s) == pytest.approx(v)


@pytest.mark.parametrize("post, preco, pagamento, loja", [
    # formatos citados no briefing
    ("PlayStation 5 Digital\n💰\nR$ 3449\n📍\nMercado Livre\n➡️\nhttps://pelando.promo/x", 3449, None, "mercadolivre"),
    ("Console PS5 Digital\nPor R$ 3.599 à vista (KaBuM)\nCashback de 5% no Inter Shop", 3599, "à vista", "kabum"),
    ("PS5 Digital\nR$ 3.799 no cartão\nR$ 3.609 no Pix\nMagalu", 3609, "pix", None),
    ("PS5 Digital 10x de R$ 399 ou R$ 3.690", 3690, None, None),
    ("PS5 Digital com R$ 500 OFF\nPor R$ 3.799", 3799, None, None),
])
def test_formatos_do_briefing(post, preco, pagamento, loja):
    o = texto.extrair_oferta(post, [])
    assert o["preco"] == pytest.approx(preco)
    assert o["pagamento"] == pagamento
    if loja:
        assert o["loja"] == loja


def test_cashback():
    cb = texto.extrair_cashback("Por R$ 3.599 à vista (KaBuM)\nCashback de 5% no Inter Shop")
    assert cb["percentual"] == 5


def test_pagina_json_ld():
    html = """<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"Product","name":"Console PlayStation 5 Digital",
     "offers":{"@type":"AggregateOffer","lowPrice":"3799.90","highPrice":"4599","availability":"https://schema.org/InStock"}}
    </script></head></html>"""
    d = fontes.parse_pagina(html)
    assert d == {"preco": 3799.90, "nome": "Console PlayStation 5 Digital", "disponivel": True}


def test_pagina_metatag_e_sem_preco():
    html = '<meta property="product:price:amount" content="1749.00"><meta property="og:title" content="JBL Boombox 4">'
    assert fontes.parse_pagina(html)["preco"] == 1749.0
    assert fontes.parse_pagina("<html>bloqueado</html>") is None
