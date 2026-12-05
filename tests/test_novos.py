"""Testes do briefing de 02/12/2026: otimizador, botões, compras, radar, viagens, milhas, resumos."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from monitor import fontes, interacao, preco, principal, radar, viagens
from monitor.telegram import Notificador

RAIZ = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"
RADAR = yaml.safe_load((RAIZ / "radar.yaml").read_text(encoding="utf-8"))
VIAGENS = yaml.safe_load((RAIZ / "viagens.yaml").read_text(encoding="utf-8"))


def notif():
    return Notificador(simular=True)


# ---------------- otimizador ----------------

CUPONS = {"lojas": {"amazon": {
    "cupons": [{"codigo": "TECH10", "valor": 10, "teto": 200},
               {"codigo": "NOVA", "tipo": "valor", "valor": 300, "condicoes": ["conta nova"]},
               {"codigo": "SOMA", "valor": 2, "cumulativo": True},
               {"codigo": "SEMPIX", "valor": 15, "acumula_pagamento": False}],
    "pagamento": [{"nome": "Pix", "valor": 5}],
    "extras": [{"nome": "Programe e Poupe", "valor": 5, "condicoes": ["Programe e Poupe (cancelável)"]}],
    "saldo": [{"nome": "saldo Amazon", "tipo": "valor", "valor": 20}],
    "cashback": [{"nome": "Méliuz", "percentual": 3, "grupo": "portal", "prazo": "60 dias"},
                 {"nome": "Inter Shop", "percentual": 5, "grupo": "portal"}],
    "frete": 30, "frete_gratis_acima": 99,
}}}


def test_otimizador_escolhe_a_melhor_combinacao():
    c = preco.calcular(2000, "amazon", CUPONS, {}, hoje=date(2026, 12, 3))
    # NOVA (−300) = 1700 → −5% Programe e Poupe = 1615 → −5% Pix = 1534,25 → −20 saldo = 1514,25 (frete grátis)
    assert c["final"] == pytest.approx(1514.25)
    assert "conta nova" in c["condicoes"] and "Programe e Poupe (cancelável)" in c["condicoes"]
    assert c["sem_condicoes"] is not None and c["sem_condicoes"] > c["final"]
    # só o melhor portal de cashback (Inter 5%), não os dois
    assert [cb["nome"] for cb in c["cashback"]] == ["Inter Shop"]
    assert c["liquido"] == pytest.approx(round(1514.25 * 0.95, 2))


def test_cupom_que_nao_acumula_com_pagamento():
    cfg = {"lojas": {"x": {"cupons": [{"codigo": "SEMPIX", "valor": 15, "acumula_pagamento": False}],
                           "pagamento": [{"nome": "Pix", "valor": 10}]}}}
    c = preco.calcular(1000, "x", cfg, {})
    assert c["final"] == pytest.approx(850)  # 15% sem Pix ganha de 10% de Pix sozinho
    assert not any("Pix" in p[0] for p in c["passos"])


def test_frete_gratis_acima_de():
    cfg = {"lojas": {"x": {"frete": 25, "frete_gratis_acima": 199}}}
    assert preco.calcular(150, "x", cfg, {})["final"] == pytest.approx(175)
    assert preco.calcular(250, "x", cfg, {})["final"] == pytest.approx(250)


# ---------------- botões, repetição, compras ----------------

def _alerta(estado, n):
    ok = interacao.alertar(estado, n, "🔥 teste", chave="post|ps5|3199", tipo="lista",
                           ativo_ate=datetime.now(timezone.utc) + timedelta(hours=3),
                           dados={"nome": "PS5 Digital", "preco": 3199, "item_id": "ps5-digital",
                                  "loja": "amazon", "link": "https://x", "chave_produto": "ps5|amazon|3199"})
    assert ok
    return next(iter(estado["alertas"]))


def test_repete_ate_tres_vezes_e_para_no_vi():
    estado, n = {}, notif()
    aid = _alerta(estado, n)
    assert n.envios[0]["fixar"] and n.envios[0]["botoes"] == "lista"
    for i in range(5):
        estado["alertas"][aid]["ultimo"] = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        interacao.repetir_pendentes(estado, n)
    assert len(n.enviadas) == 4 and n.enviadas[-1].startswith("🔁 <b>Lembrete 3/3</b>")

    estado, n = {}, notif()
    aid = _alerta(estado, n)
    interacao._clique(estado, n, estado["alertas"][aid], "vi", "1", 10, aid)
    estado["alertas"][aid]["ultimo"] = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    interacao.repetir_pendentes(estado, n)
    assert len(n.enviadas) == 1


def test_nao_quero_e_comprei():
    estado, n = {}, notif()
    aid = _alerta(estado, n)
    interacao._clique(estado, n, estado["alertas"][aid], "nq", "1", 10, aid)
    assert interacao.ignorado(estado, "ps5|amazon|3199")

    estado, n = {}, notif()
    aid = _alerta(estado, n)
    interacao._clique(estado, n, estado["alertas"][aid], "cp", "1", 10, aid)
    c = next(iter(estado["compras"].values()))
    assert c["pago"] == 3199 and c["item_id"] == "ps5-digital"
    assert "Anotado" in n.enviadas[-1]
    # caiu R$ 100 (> R$ 30 e > 5%? 5% de 3199 = 159,95 → ainda não)
    interacao.checar_compra(estado, n, c, 3099, "Amazon", "https://y")
    assert not n.enviadas[-1].startswith("📉")
    interacao.checar_compra(estado, n, c, 3000, "Amazon", "https://y")
    assert n.enviadas[-1].startswith("📉 <b>Caiu depois da sua compra: PS5 Digital</b>")
    assert "prazo de arrependimento" in n.enviadas[-1]


def test_comando_comprei_e_atualizacoes():
    estado, n = {}, notif()
    interacao._comando(estado, n, "/comprei Air Fryer Philips XL 549,90", [])
    c = next(iter(estado["compras"].values()))
    assert c["pago"] == pytest.approx(549.90) and c["termo"] == "Air Fryer Philips XL"
    interacao._comando(estado, n, "/comprei sem preço", [])
    assert "Não entendi" in n.enviadas[-1]
    # cliques de outro chat são ignorados
    n.chats["lista"] = "42"
    n.simular = False
    aid = "abc"
    estado["alertas"] = {aid: {"tipo": "lista", "ids": [], "status": "pendente"}}
    n.atualizacoes = lambda off: [{"update_id": 7, "callback_query": {"id": "q", "data": f"vi:{aid}",
                                                                     "message": {"chat": {"id": 99}, "message_id": 1}}}]
    n._post = lambda *a, **k: {"ok": True}
    interacao.processar_atualizacoes(estado, n, [])
    assert estado["alertas"][aid]["status"] == "pendente" and estado["telegram"]["offset"] == 8


def test_lista_compara_com_14_servicos_e_excepcional(tmp_path):
    itens_cfg = yaml.safe_load((RAIZ / "produtos.yaml").read_text(encoding="utf-8"))["itens"]
    lava10 = next(i for i in itens_cfg if i["id"] == "lava-loucas-10")
    agora = datetime.now(principal.BRT).isoformat(timespec="minutes")
    estado = {"precos": {"lava-loucas-14": {"ultimos": [{"preco": 2050, "link": "https://l14", "quando": agora,
                                                          "fonte": "Buscapé"}]}}}
    assert "compensa mais" in principal.linha_comparar(estado, lava10, itens_cfg, 1990)
    n = notif()
    oferta = {"preco": 1990, "pagamento": "pix", "loja": "magalu", "loja_nome": "Magalu", "cupons": [],
              "cashback": None, "condicoes": [], "frete_gratis": True, "titulo": "Lava-louças Brastemp 10 serviços",
              "texto_busca": "Lava-louças Brastemp 10 serviços BLF10BB 220V"}
    principal.avaliar(estado, itens_cfg, {}, n, oferta, "@pelandobr", None, "https://t.me/x/1", "x/1")
    assert n.enviadas[0].startswith("💎 <b>EXCEPCIONAL</b> <b>Lava-louças 10 serviços")
    assert "💡 <b>Lava-louças 14 serviços</b> está a R$ 2.050" in n.enviadas[0]


# ---------------- radar ----------------

def test_similaridade_nao_confunde_modelos():
    assert radar.similaridade("Tênis Nike Run Swift 3", "Tênis Nike Feminino Run Swift 2 Casual") == 0
    assert radar.similaridade("Tênis Nike Air Max Nuaxis Masculino", "Tênis Nike Masculino Air Max Excee Casual") == 0
    assert radar.similaridade("Ar Condicionado Midea AI Ecomaster 12000 BTUs 38EZVCC12M5",
                              "Ar-Condicionado Split Hi Wall Midea AI Ecomaster 12000 BTUs Frio Inverter "
                              "42EZVCC12M5 / 38EZVCC12M5") == 1
    assert radar.similaridade("Smart TV Samsung 55 Crystal UHD", "Smart TV Samsung 55\" Crystal UHD 4K") >= 0.6


def test_categorias_e_quantidade():
    n = radar.texto.norm
    assert radar.categoria(RADAR, n("Creatina Monohidratada Growth 250g")) == "suplementos"
    assert radar.categoria(RADAR, n("Perfume Feminino Dior J'adore 100ml")) is None
    assert radar.categoria(RADAR, n("Furadeira de Impacto Bosch 650W")) == "ferramentas"
    assert radar.categoria(RADAR, n("Kit 3 Capinhas iPhone")) is None
    assert radar.quantidade("Whey Protein Max Titanium 2 x 900g") == (1.8, "kg")
    assert radar.quantidade("Enxaguante Listerine 500ml leve 3 pague 2")[0] == pytest.approx(500)
    assert radar.leve_pague("leve 3 pague 2") == pytest.approx(2 / 3)


def test_pontos_da_nota():
    assert radar.pontos_desconto(0.40) == pytest.approx(30)
    assert radar.pontos_desconto(0.55) == pytest.approx(40)
    assert radar.pontos_economia(300) == pytest.approx(10) and radar.pontos_economia(900) == 20
    assert radar.pontos_raridade(RADAR, "menor preco historico hoje")[0] == 25


def _hist(*precos_datas):
    return [{"id": f"c/{i}", "data": d, "preco": p, "qtd": None, "canal": "pelandobr", "url": f"https://t.me/c/{i}",
             "nome": "x"} for i, (p, d) in enumerate(precos_datas)]


def _post_radar(txt, pid="c/99"):
    post = {"id": pid, "canal": "pelandobr", "texto": txt, "links": ["https://magalu.com/x"],
            "url": f"https://t.me/{pid}", "quando": datetime.now(timezone.utc)}
    post["_oferta"] = principal.texto.extrair_oferta(txt, post["links"])
    return post


FOGAO = "Fogão Brastemp 5 Bocas BFS5NCR Inox\n\nDe R$ 2.199 Por R$ 1.100 no Pix\n📍 Magazine Luiza\n⚡ RELÂMPAGO"


def test_radar_alerta_no_menor_preco_do_historico(monkeypatch):
    """Exemplo do briefing: fogão que costuma sair a R$ 2.000 em promoção, agora a R$ 1.100."""
    estado, n = {}, notif()
    monkeypatch.setattr(radar, "historico_canais", lambda *a, **k: _hist(
        (1890, "2025-12-01"), (2050, "2026-03-10"), (1150, "2026-06-20"), (1990, "2026-10-02")))
    radar.rodar(estado, RADAR, {}, n, [_post_radar(FOGAO)], None, None)
    assert n.envios and n.envios[0]["destino"] == "radar"
    msg = n.enviadas[0]
    assert msg.startswith("⚡ <b>RADAR · NOVO MENOR PREÇO do histórico</b>")
    assert "📉 Menor em promoção: R$ 1.150 em 20/06/2026" in msg and "4 promoções em 10 meses" in msg
    radar.rodar(estado, RADAR, {}, n, [_post_radar(FOGAO)], None, None)
    assert len(n.enviadas) == 1  # mesma oferta em 24 h não repete


def test_radar_caso_real_tenis_grand_court(monkeypatch):
    """05/12/2026: R$ 170,91 parecia 72% abaixo do 'normal' (anúncio importado de R$ 618 no Buscapé).
    Nos canais o Grand Court Base saiu a R$ 93-180 no último ano: não é alerta."""
    estado, n = {}, notif()
    monkeypatch.setattr(radar, "historico_canais", lambda *a, **k: _hist(
        (139.99, "2025-11-28"), (123, "2026-03-22"), (145.59, "2026-03-24"), (93, "2026-08-01"),
        (151, "2026-08-08"), (158, "2026-11-09")))
    txt = "Tênis Masculino Adidas Grand Court Base\n\nPor R$ 170,91 na Netshoes\nUse o cupom: PROMOBIT"
    post = _post_radar(txt)
    post["_oferta"]["loja"] = "netshoes"
    radar.rodar(estado, RADAR, {}, n, [post], None, None)
    assert not n.enviadas


def test_radar_sem_historico_nao_alerta(monkeypatch):
    estado, n = {}, notif()
    monkeypatch.setattr(radar, "historico_canais", lambda *a, **k: _hist((1200, "2026-11-20")))
    radar.rodar(estado, RADAR, {}, n, [_post_radar(FOGAO)], None, None)
    assert not n.enviadas
    assert "sem histórico suficiente" in estado["radar_quase"][0]["motivo"]


def test_radar_perto_do_menor_vai_para_o_resumo(monkeypatch):
    estado, n = {}, notif()
    monkeypatch.setattr(radar, "historico_canais", lambda *a, **k: _hist(
        (1010, "2026-01-10"), (1300, "2026-05-01"), (1250, "2026-09-01")))
    radar.rodar(estado, RADAR, {}, n, [_post_radar(FOGAO)], None, None)  # 1.100 = +9% do menor
    assert not n.enviadas and estado["radar_quase"][0]["nota"] == 65


def test_termo_de_busca_do_historico():
    assert radar.termo_busca("Tênis Masculino Adidas Grand Court Base") == "adidas grand court base"


def test_radar_ignora_post_da_lista():
    post = {"id": "c/1", "canal": "x", "texto": "PS5", "links": [], "url": "u", "quando": None,
            "_oferta": {"preco": 3000, "_casou": True}}
    n = notif()
    radar.rodar({}, RADAR, {}, n, [post], None, None)
    assert not n.enviadas


# ---------------- viagens e milhas ----------------

def test_leitura_de_posts_de_viagem():
    n = viagens.texto.norm
    assert viagens.tipo_post(n("Smiles oferece até 375% de bônus na compra de milhas")) == "milhas_compra"
    assert viagens.tipo_post(n("Voos diretos de Fortaleza para Lisboa por 58 mil milhas Latam Pass o trecho")) == "passagem"
    assert viagens.tipo_post(n("Pacotes para Buenos Aires a partir de R$ 1.789 por pessoa")) == "pacote"
    assert viagens.tipo_post(n("Cruzeiro MSC de 3 noites por R$ 1.161")) == "cruzeiro"
    assert viagens.rota(VIAGENS["passagens"], n("voos para lisboa"))["id"] == "europa"
    assert viagens.rota(VIAGENS["passagens"], n("passagens internacionais para toquio"))["id"] == "asia"
    assert viagens.origem(VIAGENS, n("voos diretos de fortaleza para lisboa"))[1] is True
    assert viagens.origem(VIAGENS, n("voos saindo de sao paulo para madri"))[1] is False
    assert viagens.milhas_post(n("por 58 mil milhas latam pass o trecho"))[0] == 58000


def test_datas_da_viagem():
    assert viagens.checar_datas("Datas em abril de 2027", ["abril", "agosto"], 2027) == "sim"
    assert viagens.checar_datas("embarques entre março e junho de 2027", ["abril", "agosto"], 2027) == "sim"
    assert viagens.checar_datas("viagens em 10/08/2027", ["abril", "agosto"], 2027) == "sim"
    assert viagens.checar_datas("datas em maio de 2027 e junho de 2027", ["abril", "agosto"], 2027) == "nao"
    assert viagens.checar_datas("promoção válida hoje", ["abril", "agosto"], 2027) == "?"


def _post(txt, canal="melhoresdestinos", pid="m/1"):
    return {"id": pid, "canal": canal, "texto": txt, "links": ["https://melhores.la/x"], "url": f"https://t.me/{pid}",
            "quando": datetime.now(timezone.utc)}


def test_passagem_europa_abaixo_do_teto(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "sim")
    estado, n = {}, notif()
    viagens.rodar(estado, VIAGENS, n, [_post("Europa 🇪🇺\n\nPassagens de Recife para Lisboa a partir de R$ 1.950 "
                                             "ida e volta com taxas")], None, lambda *a, **k: None)
    msg = n.enviadas[0]
    assert msg.startswith("✈️ 💎 <b>EXCEPCIONAL</b> <b>Recife/Nordeste → Europa — R$ 1.950 por pessoa</b>")
    assert "Total para 4: ~R$ 7.800" in msg and "Conferir 4 lugares" in msg
    assert n.envios[0]["botoes"] == "viagem"


def test_passagem_de_sao_paulo_soma_trecho_e_datas_fora(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "?")
    estado, n = {}, notif()
    viagens.rodar(estado, VIAGENS, n, [_post("Voos saindo de São Paulo para Madri por R$ 2.000 ida e volta")],
                  None, lambda *a, **k: None)
    assert "somei ~R$ 600" in n.enviadas[0] and "R$ 2.600 por pessoa" in n.enviadas[0]
    assert "Conferir se há datas em abril ou agosto" in n.enviadas[0]
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "nao")
    n2 = notif()
    viagens.rodar({}, VIAGENS, n2, [_post("Voos de Recife para Paris por R$ 1.900", pid="m/2")], None,
                  lambda *a, **k: None)
    assert not n2.enviadas


def test_cruzeiro_por_noite_e_terceiro_hospede(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "sim")
    estado, n = {}, notif()
    viagens.rodar(estado, VIAGENS, n, [_post("Cruzeiro MSC de 4 noites saindo de Santos para Buenos Aires por "
                                             "R$ 1.100 por pessoa. 3º e 4º hóspedes grátis!")], None,
                  lambda *a, **k: None)
    msg = n.enviadas[0]
    assert "R$ 275/noite por pessoa" in msg and "3º e 4º hóspedes grátis" in msg


def test_pacote_data_flexivel_nao_alerta(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "sim")
    n = notif()
    viagens.rodar({}, VIAGENS, n, [_post("Pacote Buenos Aires por R$ 900 com data flexível")], None,
                  lambda *a, **k: None)
    assert not n.enviadas


def test_milhas_compra_e_passagem_em_milhas(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "sim")
    estado, n = {}, notif()
    viagens.rodar(estado, VIAGENS, n, [_post("Smiles oferece até 375% de bônus na compra de milhas",
                                             canal="passageirodeprimeira", pid="p/1")], None, lambda *a, **k: None)
    assert n.enviadas[0].startswith("✈️💳 <b>Milheiro barato: Smiles a R$ 14,74</b>")
    assert estado["milheiro"]["smiles"]["custo"] == pytest.approx(14.74)
    # transferência do PicPay: não sei o custo de origem, então não alerta
    viagens.rodar(estado, VIAGENS, n, [_post("Ganhe 25% de bônus no LATAM Pass ao transferir pontos do PicPay",
                                             canal="passageirodeprimeira", pid="p/2")], None, lambda *a, **k: None)
    assert len(n.enviadas) == 1
    # passagem em milhas usa o milheiro mais barato visto
    estado["viagens"] = {"europa": {"melhor": {"valor": 3900}, "hist": []}}
    viagens.rodar(estado, VIAGENS, n, [_post("Voos de Recife para Lisboa por 40 mil milhas Smiles o trecho",
                                             pid="m/3")], None, lambda *a, **k: None)
    msg = n.enviadas[-1]
    assert "80 mil milhas Smiles × R$ 14,74 = R$ 1.179,20 + ~R$ 450 de taxas = <b>R$ 1.629,20</b>" in msg
    assert "contra R$ 3.900 em dinheiro ✅" in msg


def test_fixtures_reais_de_viagem_nao_quebram():
    for canal in ("melhoresdestinos", "passageirodeprimeira"):
        posts = fontes.parse_canal((FIX / f"{canal}.html").read_text(encoding="utf-8"), canal)
        assert len(posts) >= 10
        n = notif()
        viagens.rodar({}, VIAGENS, n, posts, None, lambda *a, **k: None)  # sem rede: matéria fica "?"


def test_relatorio_do_prazo():
    estado = {"viagens": {"europa": {"melhor": {"valor": 2500, "link": "l", "quando": "2026-12-20T10:00"},
                                     "ultimo": {"valor": 3100, "link": "l", "quando": "2027-01-14T10:00"}}}}
    txt = viagens.relatorio(estado, VIAGENS, VIAGENS["prazos"][0])
    assert "melhor R$ 2.500 em 20/12" in txt and "total p/ 4: R$ 10.000" in txt and "abaixo do normal" in txt


# ---------------- resumos ----------------

def test_resumo_semanal(tmp_path):
    hoje = datetime.now(principal.BRT).date().isoformat()
    estado = {"quase": [{"tipo": "item", "nome": "PS5 Digital", "valor": 3700, "teto": 3500, "fonte": "Buscapé",
                         "link": "https://b", "nota": None, "data": hoje}],
              "radar_quase": [{"nome": "Fogão X", "nota": 64, "final": 1300, "normal": 2000, "link": "https://f",
                               "data": datetime.now(timezone.utc).isoformat()}],
              "inicio": "2026-10-01"}
    cfg = {"itens": [{"nome": "PS5 Digital", "alvo": 3500}, {"nome": "JBL Boombox 3", "alvo": 1500}]}
    n = notif()
    principal.resumo_semanal(estado, cfg, n, True)
    msg = n.enviadas[0]
    assert "PS5 Digital: R$ 3.700 (teto R$ 3.500, faltou R$ 200 = 6%)" in msg
    assert "64 · Fogão X" in msg and "JBL Boombox 3: 4 semanas sem nenhum quase alerta" in msg


def test_bot_adicionado_a_grupo_avisa_o_numero():
    estado, n = {}, notif()
    n.chats["lista"] = "42"
    n.atualizacoes = lambda off: [{"update_id": 1, "my_chat_member": {
        "chat": {"id": -1001234, "type": "supergroup", "title": "⚡ Radar"},
        "new_chat_member": {"status": "member"}}}]
    interacao.processar_atualizacoes(estado, n, [])
    assert "<code>-1001234</code>" in n.enviadas[0]


def test_achados_da_varredura(tmp_path):
    arq = tmp_path / "achados.yaml"
    arq.write_text(yaml.safe_dump({"achados": [
        {"id": "a1", "tipo": "item", "item_id": "ps5-digital", "titulo": "PS5 Digital na KaBuM", "preco": 3399,
         "loja": "KaBuM", "link": "https://k", "detalhe": "Pix", "fonte": "site da KaBuM"},
        {"id": "a2", "tipo": "aviso", "titulo": "cupons.yaml atualizado: 3 cupons novos"}]}), encoding="utf-8")
    estado, n = {}, notif()
    cfg = {"itens": [{"id": "ps5-digital", "nome": "PS5 Digital", "alvo": 3500}]}
    principal.rodar_achados(estado, cfg, n, arq)
    assert n.enviadas[0].startswith("🔎 <b>Varredura do Claude</b> · PS5 Digital na KaBuM")
    assert "<b>R$ 3.399</b> (alvo R$ 3.500) · KaBuM" in n.enviadas[0] and n.envios[0]["botoes"] == "lista"
    assert len(n.enviadas) == 2
    principal.rodar_achados(estado, cfg, n, arq)
    assert len(n.enviadas) == 2  # não repete


def test_buscape_produto_com_voltagens_misturadas():
    """BLF10BB (03/12/2026): a oferta mais barata no Buscapé era 110 V; o item pede 220 V."""
    ofertas = fontes.ofertas_produto_buscape((FIX / "buscape_produto_blf10bb.html").read_text(encoding="utf-8"))
    assert ofertas and min(ofertas, key=lambda o: o["preco"])["nome"].endswith("110V")
    itens_cfg = yaml.safe_load((RAIZ / "produtos.yaml").read_text(encoding="utf-8"))["itens"]
    lava10 = next(i for i in itens_cfg if i["id"] == "lava-loucas-10")
    r = {"nome": "Lava-louças Brastemp 10 Serviços BLF10BB", "preco": 1998.8, "loja_nome": "Magazine Luiza",
         "link": "https://www.buscape.com.br/lava-loucas/lava-loucas-10-servicos-brastemp-blf10bb"}
    fix = FIX
    (fix / "buscape_produto_lava-loucas-10.html").write_text(
        (FIX / "buscape_produto_blf10bb.html").read_text(encoding="utf-8"), encoding="utf-8")
    try:
        novo = principal.conferir_voltagem(r, lava10, None, fix)
    finally:
        (fix / "buscape_produto_lava-loucas-10.html").unlink()
    assert novo is None or principal._tensao(novo["nome"]) != "110"
    if novo:
        assert novo["preco"] > 1998.8


def test_clique_funciona_com_segredo_com_quebra_de_linha(monkeypatch):
    """04/12/2026: os cliques eram descartados como 'de outra conversa'."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345\n")
    n = Notificador(simular=False)
    estado = {"alertas": {"abc": {"tipo": "lista", "ids": [], "status": "pendente"}}}
    n.atualizacoes = lambda off: [{"update_id": 9, "callback_query": {
        "id": "q", "data": "vi:abc", "from": {"id": 12345},
        "message": {"chat": {"id": 12345}, "message_id": 3}}}]
    n._post = lambda *a, **k: {"ok": True}
    interacao.processar_atualizacoes(estado, n, [])
    assert estado["alertas"]["abc"]["status"] == "visto"


@pytest.mark.parametrize("txt", [
    "Bom preço!\n\n Passagens para Porto Seguro a partir de R$ 456 saindo de São Paulo ida e volta",
    "Hora de viajar! Trecho para Buenos Aires a partir de 23 mil milhas Smiles + taxas",
    "5 sugestões de voos internacionais a partir de 36 mil milhas Smiles + taxas",
])
def test_posts_reais_que_geraram_alerta_falso(monkeypatch, txt):
    """04/12/2026: Porto Seguro virou Europa; milhas calculadas com o milheiro-alvo sem promoção."""
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "?")
    n = notif()
    viagens.rodar({}, VIAGENS, n, [_post(txt, pid="x/1")], None, lambda *a, **k: None)
    assert not n.enviadas


def test_trecho_e_so_ida(monkeypatch):
    monkeypatch.setattr(viagens, "datas_da_materia", lambda *a: "?")
    n = notif()
    viagens.rodar({}, VIAGENS, n, [_post("Azul oferece trecho para Porto a partir de R$ 1.230 ou 87 mil pontos + taxas",
                                         canal="passageirodeprimeira", pid="p/9")], None, lambda *a, **k: None)
    assert n.enviadas and "R$ 2.460 por pessoa" in n.enviadas[0] and "EXCEPCIONAL" not in n.enviadas[0]
    assert viagens.so_ida(viagens.texto.norm("voos ida e volta por trecho")) is False


def test_similaridade_medidas_e_genero():
    s = radar.similaridade
    assert s("NIVEA SUN Protetor Solar Protect & Hidrata FPS 70 200ml",
             "NIVEA SUN Protetor Solar Protect & Hidrata FPS 30 200ml") == 0
    assert s("Tênis Masculino Adidas Grand Court Base", "Tênis Adidas Grand Court Base") >= 0.6
    assert s("Tênis Masculino Adidas Grand Court Base", "Tênis Feminino Adidas Grand Court Base") == 0
