"""Casamento de itens de produtos.yaml, cálculo do preço final e execução completa offline."""
import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from monitor import itens, preco, principal

RAIZ = Path(__file__).parent.parent
ITENS = {i["id"]: i for i in yaml.safe_load((RAIZ / "produtos.yaml").read_text(encoding="utf-8"))["itens"]}


@pytest.mark.parametrize("item, txt, p, esperado", [
    ("ps5-digital", "Console PlayStation 5 Digital Edition 1TB", 3400, True),
    ("ps5-digital", "Sony PS5 Slim Edição Digital", 3400, True),
    ("ps5-digital", "Controle DualSense PS5 Digital", 400, False),
    ("ps5-digital", "PS5 Pro Digital", 5000, False),
    ("ps5-digital", "Jogo GTA VI PS5 mídia digital", 300, False),
    ("ps5-digital", "PlayStation 5 com leitor de disco", 3400, False),
    ("ps5-digital", "Console PS5 Digital com processador AMD", 3400, True),  # "pro" não casa "processador"
    ("robo-s40", "Robô Aspirador Xiaomi S40", 800, True),
    ("robo-s40", "Robô Aspirador Xiaomi S40C", 700, False),
    ("robo-s40", "Robô Aspirador Xiaomi S40 Pro", 1200, False),
    ("robo-s40", "Kit escovas para Xiaomi S40", 90, False),
    ("robo-x20-pro", "Robô Aspirador Xiaomi X20 Pro", 3200, True),
    ("robo-x20-pro", "Mop de reposição X20 Pro", 80, False),
    ("lava-loucas-10", "Lava-Louças Brastemp 10 Serviços 220V", 2500, True),
    ("lava-loucas-10", "Lava Louças Electrolux LL10X Inox", 2500, True),
    ("lava-loucas-10", "Lava-Louças Electrolux 10 Serviços 127V", 2500, False),
    ("lava-loucas-10", "Lava-Louças Midea 10 Serviços Bivolt 127V/220V", 2500, True),
    ("lava-loucas-10", "Lava Louças Midea SmartHome 10 Serviços Inox", 2500, True),
    ("lava-loucas-10", "Lava Louças Philco PLL10 10 Serviços 6 Opções de Lavagem 220V", 1997, False),
    ("lava-loucas-10", "Lava Louças Eos 10 Serviços Prata Ell10s 220v", 2438, False),
    ("lava-loucas-10", "Detergente Lava Louças 10 serviços", 50, False),
    ("lava-loucas-14", "Lava-louças Midea 14 serviços DWA14B2 220V", 2300, True),
    ("lava-loucas-14", "Lava-louças 10 serviços", 2300, False),
    ("jbl-boombox-4", "Caixa de Som JBL Boombox 4", 1700, True),
    ("jbl-boombox-4", "Capa para JBL Boombox 4", 150, False),
    ("jbl-boombox-3", "JBL Boombox 3 Bluetooth", 1450, True),
    ("jbl-boombox-3", "JBL Boombox 4", 1450, False),
])
def test_casa(item, txt, p, esperado):
    assert itens.casa(ITENS[item], txt, p) is esperado


CUPONS = {"lojas": {"mercadolivre": {
    "cupons": [
        {"codigo": "TECHVIP", "valor": 12, "teto": 300, "condicoes": ["cupom só no app"]},
        {"codigo": "VELHO", "valor": 50, "validade": "2026-01-01"},
        {"codigo": "SOPS5", "tipo": "valor", "valor": 100, "itens": ["outro-item"]},
    ],
    "pagamento": [{"nome": "Pix", "valor": 5}],
    "cashback": [{"nome": "cashback Méliuz", "percentual": 2, "prazo": "60 dias"}],
}}}


def test_calculo_completo_do_exemplo_do_briefing():
    c = preco.calcular(3799, "mercadolivre", CUPONS, {}, "ps5-digital", date(2026, 12, 1))
    # 3799 − min(12% = 455,88; teto 300) = 3499 − 5% Pix (174,95) = 3324,05
    assert c["final"] == pytest.approx(3324.05)
    assert [d for d, _ in c["passos"]] == ["cupom TECHVIP (12%, teto R$ 300)", "5% Pix"]
    assert c["condicoes"] == ["cupom só no app"]
    assert c["cashback"][0]["valor"] == pytest.approx(66.48)
    assert c["frete"] is None


def test_post_com_cupom_e_pix_nao_desconta_de_novo():
    oferta = {"cupons": ["HOMETECH"], "pagamento": "pix", "frete_gratis": True}
    c = preco.calcular(3449, "mercadolivre", CUPONS, oferta, "ps5-digital", date(2026, 12, 1))
    assert c["final"] == 3449
    assert c["frete"] == 0


def test_cupom_cumulativo_soma_com_o_do_post():
    cfg = {"lojas": {"magalu": {"cupons": [{"codigo": "EXTRA", "tipo": "valor", "valor": 100, "cumulativo": True}]}}}
    c = preco.calcular(2000, "magalu", cfg, {"cupons": ["OUTRO"], "pagamento": "pix"}, "x")
    assert c["final"] == 1900


def test_minimo_e_loja_desconhecida():
    cfg = {"lojas": {"kabum": {"cupons": [{"codigo": "MIN", "valor": 10, "minimo": 5000}], "frete": 30}}}
    assert preco.calcular(3000, "kabum", cfg)["final"] == 3030
    assert preco.calcular(3000, None, cfg)["final"] == 3000


def test_brl():
    assert preco.brl(3449) == "R$ 3.449"
    assert preco.brl(3324.05) == "R$ 3.324,05"


def test_execucao_offline_alerta_uma_vez(tmp_path, capsys):
    """Roda o monitor inteiro com os HTMLs salvos + um post sintético de PS5 abaixo do alvo."""
    fix = tmp_path / "fixtures"
    fix.mkdir()
    real = (Path(__file__).parent / "fixtures" / "pelandobr.html").read_text(encoding="utf-8")
    post = ('<div class="tgme_widget_message" data-post="pelandobr/999999">'
            '<div class="tgme_widget_message_text">Console PlayStation 5 Digital Edition Slim<br/>💰<br/>R$ 3449<br/>'
            '📍<br/>Mercado Livre<br/>➡️<br/><a href="https://pelando.promo/abc">https://pelando.promo/abc</a></div>'
            '<time datetime="2026-12-01T16:42:00+00:00"></time></div>')
    (fix / "pelandobr.html").write_text(real.replace("</body>", post + "</body>"), encoding="utf-8")
    produtos = tmp_path / "produtos.yaml"
    produtos.write_text(yaml.safe_dump({"canais": ["pelandobr", "canal_inexistente"],
                                        "itens": [{**ITENS["ps5-digital"], "buscas": []}]}), encoding="utf-8")
    cupons = tmp_path / "cupons.yaml"
    cupons.write_text(yaml.safe_dump(CUPONS), encoding="utf-8")
    estado = tmp_path / "state.json"
    args = ["--simular", "--fixtures", str(fix), "--produtos", str(produtos), "--cupons", str(cupons),
            "--estado", str(estado)]

    n = principal.main(args)
    alertas = [m for m in n.enviadas if m.startswith("🔥")]
    assert len(alertas) == 1
    a = alertas[0]
    assert "PS5 Digital — R$ 2.991,55 final</b> (alvo R$ 3.500)" in a  # (3449 − 300) − 5% Pix
    assert "cupom TECHVIP (12%, teto R$ 300)" in a and "5% Pix" in a
    assert "cashback Méliuz 2%" in a and "60 dias" in a
    assert "Condições: cupom só no app" in a
    assert "Fonte: @pelandobr · 13:42" in a
    assert 'href="https://pelando.promo/abc">oferta</a>' in a

    st = json.loads(estado.read_text(encoding="utf-8"))
    assert st["precos"]["ps5-digital"]["min"]["preco"] == pytest.approx(2991.55)
    assert st["saude"]["@canal_inexistente"]["falhas"] == 1
    assert "pelandobr/999999" in st["vistos"]["pelandobr"]

    # segunda execução: mesmo post já visto -> nenhum alerta repetido
    n2 = principal.main(args)
    assert not [m for m in n2.enviadas if m.startswith("🔥")]

    # terceira falha seguida do canal inexistente -> aviso de saúde
    n3 = principal.main(args)
    assert any("falhou 3 vezes seguidas" in m for m in n3.enviadas)

    # resumo diário forçado
    n4 = principal.main(args + ["--resumo"])
    resumo = [m for m in n4.enviadas if m.startswith("📊")][0]
    assert "PS5 Digital" in resumo and "R$ 2.991,55" in resumo and "@pelandobr" in resumo


def test_queda_do_telegram_nao_derruba_e_alerta_volta(tmp_path, monkeypatch):
    """Rede cai ao enviar: a execução termina, o estado é salvo e o alerta sai na próxima vez."""
    import requests as rq
    fix = tmp_path / "fixtures"
    fix.mkdir()
    post = ('<div class="tgme_widget_message" data-post="pelandobr/1"><div class="tgme_widget_message_text">'
            'PlayStation 5 Digital<br/>💰<br/>R$ 3199<br/>📍<br/>KaBuM</div>'
            '<time datetime="2026-12-01T16:42:00+00:00"></time></div>')
    (fix / "pelandobr.html").write_text(post, encoding="utf-8")
    produtos = tmp_path / "produtos.yaml"
    produtos.write_text(yaml.safe_dump({"canais": ["pelandobr"], "itens": [{**ITENS["ps5-digital"], "buscas": []}]}), encoding="utf-8")
    cupons = tmp_path / "cupons.yaml"
    cupons.write_text("lojas: {}", encoding="utf-8")
    estado = tmp_path / "state.json"
    args = ["--fixtures", str(fix), "--produtos", str(produtos), "--cupons", str(cupons), "--estado", str(estado)]
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(principal.time, "sleep", lambda s: None)

    def cai(*a, **k):
        raise rq.ConnectionError("Connection reset by peer")
    monkeypatch.setattr(principal.requests, "post", cai)
    principal.main(args)  # não pode levantar exceção
    st = json.loads(estado.read_text(encoding="utf-8"))
    assert "pelandobr/1" not in st["vistos"]["pelandobr"]
    assert not st.get("alertados") and "ultimo_resumo" not in st

    enviadas = []

    class Ok:
        ok, status_code = True, 200
    monkeypatch.setattr(principal.requests, "post", lambda *a, **k: ("text" in k["json"] and enviadas.append(k["json"]["text"])) or Ok())
    principal.main(args)
    assert any(m.startswith("🔥 <b>PS5 Digital — R$ 3.199") for m in enviadas)
    st = json.loads(estado.read_text(encoding="utf-8"))
    assert "pelandobr/1" in st["vistos"]["pelandobr"] and st["alertados"]


def test_busca_buscape_real():
    """Busca salva do Buscapé (01/12/2026): ofertas com loja, preço e cashback."""
    from monitor import fontes
    fix = Path(__file__).parent / "fixtures"
    rs = fontes.parse_busca_buscape((fix / "buscape_robo-x20-pro.html").read_text(encoding="utf-8"))
    x20 = [r for r in rs if itens.casa(ITENS["robo-x20-pro"], r["nome"], r["preco"])]
    assert len(x20) >= 10
    assert all("Max" not in r["nome"] for r in x20)  # o X20 Max fica de fora
    melhor = min(x20, key=lambda r: r["preco"])
    assert melhor["preco"] == pytest.approx(3856.41)
    assert melhor["loja_nome"] == "Magazine Luiza" and melhor["cashback_pct"] == 1.0
    assert melhor["link"].startswith("https://www.buscape.com.br/lead?oid=")

    rs = fontes.parse_busca_buscape((fix / "buscape_lava-loucas-14.html").read_text(encoding="utf-8"))
    midea = [r for r in rs if r["nome"] == "Lava Louças Midea 14 Serviços"][0]
    assert midea["preco"] == pytest.approx(1999.10) and midea["loja_nome"] == "Amazon"
    assert midea["link"] == "https://www.buscape.com.br/lava-loucas/lava-loucas-midea-14-servicos"


def test_busca_buscape_gera_alerta_com_loja_e_cashback(tmp_path):
    fix = Path(__file__).parent / "fixtures"
    produtos = tmp_path / "produtos.yaml"
    produtos.write_text(yaml.safe_dump({"canais": [], "itens": [ITENS["lava-loucas-14"], ITENS["robo-x20-pro"]]}),
                        encoding="utf-8")
    cupons = tmp_path / "cupons.yaml"
    cupons.write_text("lojas: {}", encoding="utf-8")
    args = ["--simular", "--fixtures", str(fix), "--produtos", str(produtos), "--cupons", str(cupons),
            "--estado", str(tmp_path / "state.json")]
    n = principal.main(args)
    alertas = [m for m in n.enviadas if m.startswith("🔥")]
    assert len(alertas) == 1  # só a Midea de R$ 1.999,10; o X20 Pro está acima do alvo
    assert "Lava-louças 14 serviços — R$ 1.999,10 final" in alertas[0]
    assert "Amazon: R$ 1.999,10" in alertas[0] and "Fonte: Buscapé" in alertas[0]
    st = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert st["precos"]["robo-x20-pro"]["min"]["preco"] == pytest.approx(3856.41)
    assert st["saude"]["Buscapé"]["falhas"] == 0
    # cashback do Buscapé aparece na linha separada
    x20 = principal.preco.calcular(3856.41, "magalu", {}, {"cashback": {"nome": "cashback Buscapé", "percentual": 1.0}})
    assert x20["cashback"][0]["nome"] == "cashback Buscapé" and x20["final"] == pytest.approx(3856.41)


def test_linha_historico():
    item = {"referencia": {"preco": 1799, "quando": "14/11/2026", "fonte": "Buscapé, Midea 14 serviços"}}
    assert principal.linha_historico(item, 1999.10, None) == (
        "📉 Menor do último ano: R$ 1.799, 14/11/2026, Buscapé, Midea 14 serviços. Esta oferta está R$ 200,10 acima")
    assert principal.linha_historico(item, 1799, None).startswith("🏆 <b>Igual ao menor preço do último ano</b>")
    assert "Menor preço do último ano!</b> O recorde anterior era R$ 1.799" in principal.linha_historico(item, 1700, None)
    # o monitor viu um preço mais baixo que a referência: vale o dele
    visto = {"preco": 1750, "quando": "2026-12-05T10:00-03:00", "fonte": "Buscapé"}
    assert "R$ 1.750, 05/12/2026, visto pelo monitor, Buscapé" in principal.linha_historico(item, 1999, visto)
    assert principal.linha_historico({}, 1999, None) == "📉 Ainda sem histórico de 1 ano para este item"


def test_alerta_mostra_menor_do_ano(tmp_path):
    fix = Path(__file__).parent / "fixtures"
    produtos = tmp_path / "produtos.yaml"
    produtos.write_text(yaml.safe_dump({"canais": [], "itens": [ITENS["lava-loucas-14"]]}), encoding="utf-8")
    cupons = tmp_path / "cupons.yaml"
    cupons.write_text("lojas: {}", encoding="utf-8")
    n = principal.main(["--simular", "--fixtures", str(fix), "--produtos", str(produtos), "--cupons", str(cupons),
                        "--estado", str(tmp_path / "state.json")])
    alerta = [m for m in n.enviadas if m.startswith("🔥")][0]
    assert "📉 Menor do último ano: R$ 1.799, 14/11/2026, Buscapé, Midea 14 serviços. Esta oferta está R$ 200,10 acima" in alerta
