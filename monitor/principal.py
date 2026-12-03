"""Uma execução do monitor: lê as fontes, calcula o preço final, alerta, salva o estado."""
import argparse
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

from . import fontes, interacao, itens, preco, radar, texto, viagens
from .telegram import Notificador  # noqa: F401 (usado pelos testes e pelo main)

BRT = timezone(timedelta(hours=-3))  # Brasil sem horário de verão desde 2019
RAIZ = Path(__file__).resolve().parent.parent
LIMITE_FALHAS = 3
IDADE_MAX_POST = timedelta(hours=6)


# ---------------- estado ----------------

def carregar_estado(caminho: Path) -> dict:
    if caminho.exists():
        return json.loads(caminho.read_text(encoding="utf-8"))
    return {}


def salvar_estado(estado: dict, caminho: Path):
    for canal, ids in estado.get("vistos", {}).items():
        estado["vistos"][canal] = ids[-300:]
    corte = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    estado["alertados"] = {k: v for k, v in estado.get("alertados", {}).items() if v >= corte}
    for loja, cups in list(estado.get("cupons_vistos", {}).items()):
        estado["cupons_vistos"][loja] = {c: q for c, q in cups.items() if q >= corte}
    corte35 = (datetime.now(BRT).date() - timedelta(days=35)).isoformat()
    estado["quase"] = [q for q in estado.get("quase", []) if q["data"] >= corte35]
    estado["contagem_alertas"] = {k: [x for x in v if x[:10] >= corte35]
                                  for k, v in estado.get("contagem_alertas", {}).items()}
    caminho.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


# ---------------- Telegram ----------------

def formatar_alerta(item: dict, calc: dict, oferta: dict, fonte: str, quando: datetime | None, link: str,
                    link_oferta: str | None = None, historico: str | None = None, extras: list | None = None) -> str:
    e = html.escape
    excepcional = item.get("excepcional") and calc["final"] <= float(item["excepcional"])
    icone = "💎 <b>EXCEPCIONAL</b> " if excepcional else "🔥 "
    linhas = [f"{icone}<b>{e(item['nome'])} — {preco.brl(calc['final'])} final</b> (alvo {preco.brl(item['alvo'])})"]
    passos = " ".join(
        f"{'−' if v < 0 else '+'} {e(d)}" if v else f"· {e(d)}" for d, v in calc["passos"]
    )
    linhas.append(f"{e(oferta['loja_nome'])}: {preco.brl(calc['anunciado'])} {passos}".rstrip())
    if calc["frete"] is None:
        linhas.append("Frete: não informado (confira no carrinho)")
    elif calc["frete"] == 0:
        linhas.append("Frete: grátis")
    for cb in calc["cashback"]:
        prazo = f", em {e(str(cb['prazo']))}" if cb.get("prazo") else ""
        linhas.append(f"+ {e(cb['nome'])} {cb['percentual']:g}% (~{preco.brl(cb['valor'])}{prazo})")
    if calc.get("liquido") is not None:
        linhas.append(f"= {preco.brl(calc['liquido'])} líquido depois do cashback")
    if calc["condicoes"]:
        linhas.append("Condições: " + e("; ".join(calc["condicoes"])))
    if calc.get("sem_condicoes"):
        linhas.append(f"Sem condições especiais: {preco.brl(calc['sem_condicoes'])}")
    for extra in extras or []:
        linhas.append(extra)
    if historico:
        linhas.append(historico)
    if oferta.get("titulo"):
        linhas.append(f"<i>{e(oferta['titulo'])}</i>")
    hora = quando.astimezone(BRT).strftime("%H:%M") if quando else datetime.now(BRT).strftime("%H:%M")
    fim = f"Fonte: {e(fonte)} · {hora} · <a href=\"{e(link, quote=True)}\">{'post' if link_oferta else 'link'}</a>"
    if link_oferta:
        fim += f" · <a href=\"{e(link_oferta, quote=True)}\">oferta</a>"
    linhas.append(fim)
    return "\n".join(linhas)


def linha_historico(item: dict, final: float, min_monitor: dict | None) -> str:
    """Compara a oferta com o menor preço do último ano: a referência de produtos.yaml
    ou o menor que o próprio monitor já viu, o que for mais baixo."""
    e = html.escape
    candidatos = []
    ref = item.get("referencia")
    if ref and ref.get("preco"):
        candidatos.append((float(ref["preco"]), str(ref.get("quando", "")), str(ref.get("fonte", "referência"))))
    if min_monitor and min_monitor.get("preco"):
        q = str(min_monitor.get("quando", ""))[:10]
        q = f"{q[8:10]}/{q[5:7]}/{q[:4]}" if len(q) == 10 else q
        candidatos.append((float(min_monitor["preco"]), q, f"visto pelo monitor, {min_monitor.get('fonte', '')}"))
    if not candidatos:
        return "📉 Ainda sem histórico de 1 ano para este item"
    p, quando, fonte = min(candidatos)
    detalhe = f"{preco.brl(p)}, {e(quando)}, {e(fonte)}".replace(", ,", ",")
    if final < p - 0.5:
        return f"🏆 <b>Menor preço do último ano!</b> O recorde anterior era {detalhe}"
    if final <= p + 0.5:
        return f"🏆 <b>Igual ao menor preço do último ano</b> ({detalhe})"
    return f"📉 Menor do último ano: {detalhe}. Esta oferta está {preco.brl(final - p)} acima"


# ---------------- saúde e histórico ----------------

def registrar_saude(estado, notif, fonte: str, erro: Exception | None):
    saude = estado.setdefault("saude", {})
    s = saude.setdefault(fonte, {"falhas": 0})
    if erro is None:
        if s["falhas"] >= LIMITE_FALHAS:
            notif.enviar(f"✅ Fonte <b>{html.escape(fonte)}</b> voltou a funcionar.")
        s.update(falhas=0, ultimo_ok=datetime.now(timezone.utc).isoformat())
        return
    s["falhas"] += 1
    s["ultimo_erro"] = str(erro)[:200]
    print(f"[erro] {fonte}: {erro}", file=sys.stderr)
    if s["falhas"] == LIMITE_FALHAS:
        notif.enviar(f"⚠️ Fonte <b>{html.escape(fonte)}</b> falhou {LIMITE_FALHAS} vezes seguidas: "
                     f"{html.escape(str(erro)[:200])}")


def registrar_preco(estado, item_id: str, final: float, fonte: str, link: str):
    agora = datetime.now(BRT)
    reg = {"preco": final, "fonte": fonte, "link": link, "quando": agora.isoformat(timespec="minutes")}
    h = estado.setdefault("precos", {}).setdefault(item_id, {})
    if not h.get("min") or final < h["min"]["preco"]:
        h["min"] = reg
    hoje = agora.date().isoformat()
    if h.get("dia", {}).get("data") != hoje:
        h["dia"] = {"data": hoje, "min": reg}
    elif final < h["dia"]["min"]["preco"]:
        h["dia"]["min"] = reg
    h.setdefault("ultimos", []).append(reg)
    h["ultimos"] = h["ultimos"][-30:]


def ja_alertado(estado, chave: str) -> bool:
    quando = estado.get("alertados", {}).get(chave)
    return bool(quando and quando >= (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat())


# ---------------- processamento ----------------

def linha_comparar(estado, item, cfg_itens, final) -> str | None:
    """Ex.: lava-louças 10: se a 14 serviços está no teto dela, avisa que compensa mais."""
    outro_id = item.get("comparar_com")
    outro = next((i for i in cfg_itens if i["id"] == outro_id), None)
    if not outro:
        return None
    h = (estado.get("precos", {}).get(outro_id) or {}).get("ultimos") or []
    corte = (datetime.now(BRT) - timedelta(hours=24)).isoformat(timespec="minutes")
    recentes = [r for r in h if r["quando"] >= corte and r["preco"] <= float(outro["alvo"])]
    if not recentes:
        return None
    r = min(recentes, key=lambda r: r["preco"])
    dif = r["preco"] - final
    comp = f"só {preco.brl(dif)} a mais" if dif > 0 else f"{preco.brl(-dif)} a menos"
    return (f"💡 <b>{html.escape(outro['nome'])}</b> está a {preco.brl(r['preco'])} (teto {preco.brl(outro['alvo'])}), "
            f"{comp}: compensa mais. <a href=\"{html.escape(r['link'], quote=True)}\">ver</a>")


def avaliar(estado, cfg_itens, cupons_cfg, notif, oferta, fonte, quando, link, chave_base, casar=True,
            link_oferta=None, todos_itens=None, ativo_por=timedelta(hours=3)) -> bool:
    """Retorna False se algum alerta não chegou ao Telegram. Retorna "casou" via oferta['_casou']."""
    tudo_enviado = True
    if not oferta["preco"]:
        return tudo_enviado
    todos_itens = todos_itens or cfg_itens
    for item in cfg_itens:
        if casar and not itens.casa(item, oferta["texto_busca"], oferta["preco"]):
            continue
        if oferta["preco"] < item.get("preco_min", 0):
            continue
        oferta["_casou"] = True
        calc = preco.calcular(oferta["preco"], oferta["loja"], cupons_cfg, oferta, item["id"])
        min_anterior = dict((estado.get("precos", {}).get(item["id"]) or {}).get("min") or {})
        registrar_preco(estado, item["id"], calc["final"], fonte, link)
        print(f"[casou] {item['id']}: {preco.brl(calc['final'])} final ({fonte})")
        for _, compra in interacao.compras_ativas(estado):
            if compra.get("item_id") == item["id"] and compra.get("tipo") == "produto":
                interacao.checar_compra(estado, notif, compra, calc["final"], f"{oferta['loja_nome']} · {fonte}",
                                        link_oferta or link)
        alvo = float(item["alvo"])
        if calc["final"] > alvo:
            if calc["final"] <= alvo * 1.10:
                registrar_quase(estado, "item", item["nome"], calc["final"], alvo, fonte, link_oferta or link)
            continue
        chave = f"{chave_base}|{item['id']}|{calc['final']:.0f}"
        chave_produto = f"{item['id']}|{oferta['loja'] or oferta['loja_nome']}|{calc['final']:.0f}"
        ativo_ate = (quando or datetime.now(timezone.utc)) + ativo_por
        if ja_alertado(estado, chave):
            interacao.renovar(estado, chave, ativo_ate)
            continue
        if interacao.ignorado(estado, chave_produto):
            continue
        hist = linha_historico(item, calc["final"], min_anterior)
        extras = [x for x in [linha_comparar(estado, item, todos_itens, calc["final"])] if x]
        msg = formatar_alerta(item, calc, oferta, fonte, quando, link, link_oferta, hist, extras)
        dados = {"nome": item["nome"], "preco": calc["final"], "item_id": item["id"], "loja": oferta["loja"],
                 "link": link_oferta or link, "chave_produto": chave_produto, "fonte": fonte}
        if interacao.alertar(estado, notif, msg, chave=chave, tipo="lista", ativo_ate=ativo_ate, dados=dados):
            estado.setdefault("alertados", {})[chave] = datetime.now(timezone.utc).isoformat()
            estado.setdefault("contagem_alertas", {}).setdefault(item["nome"], []).append(
                datetime.now(timezone.utc).isoformat())
        else:
            tudo_enviado = False
    return tudo_enviado


def registrar_quase(estado, tipo, nome, valor, teto, fonte, link, nota=None):
    """Guarda o que chegou perto sem disparar (resumo semanal de "quase alertas")."""
    lista = estado.setdefault("quase", [])
    hoje = datetime.now(BRT).date().isoformat()
    for q in lista:
        if q["nome"] == nome and q["data"] == hoje and q["tipo"] == tipo:
            if valor < q["valor"]:
                q.update(valor=valor, fonte=fonte, link=link, nota=nota)
            return
    lista.append({"tipo": tipo, "nome": nome, "valor": valor, "teto": teto, "fonte": fonte, "link": link,
                  "nota": nota, "data": hoje})


def rodar_canais(estado, cfg, cupons_cfg, notif, sess, pasta_fixtures: Path | None):
    """Lê os canais. Retorna (posts novos já avaliados para a LISTA, todos os posts lidos)."""
    agora = datetime.now(timezone.utc)
    novos, todos_posts = [], []
    for canal in cfg.get("canais", []):
        nome = canal if isinstance(canal, str) else canal["nome"]
        try:
            if pasta_fixtures:
                html_canal = (pasta_fixtures / f"{nome}.html").read_text(encoding="utf-8")
            else:
                html_canal = fontes.baixar_canal(nome, sess)
            posts = fontes.parse_canal(html_canal, nome)
            if not posts:
                raise RuntimeError("nenhum post interpretado (HTML mudou?)")
            registrar_saude(estado, notif, f"@{nome}", None)
        except Exception as erro:  # noqa: BLE001 - uma fonte não derruba as outras
            registrar_saude(estado, notif, f"@{nome}", erro)
            continue
        vistos = estado.setdefault("vistos", {}).setdefault(nome, [])
        todos_posts.extend(posts)
        for post in posts:
            if post["id"] in vistos:
                continue
            vistos.append(post["id"])
            if not pasta_fixtures and post["quando"] and agora - post["quando"] > IDADE_MAX_POST:
                continue
            oferta = texto.extrair_oferta(post["texto"], post["links"])
            oferta["texto_busca"] = post["texto"]
            for c in oferta["cupons"]:
                estado.setdefault("cupons_vistos", {}).setdefault(oferta["loja"] or "outras", {})[c] = agora.isoformat()
            enviado = avaliar(estado, cfg.get("itens", []), cupons_cfg, notif, oferta, f"@{nome}",
                              post["quando"], post["url"], post["id"],
                              link_oferta=next(iter(post["links"]), None))
            post["_oferta"] = oferta
            novos.append(post)
            if not enviado:
                vistos.remove(post["id"])  # alerta não chegou: tenta de novo na próxima execução
    return novos, todos_posts


def _na_hora(estado, chave: str, intervalo_min: int, forcar: bool) -> bool:
    """True se já passou o intervalo desde a última leitura desta fonte (e marca a leitura)."""
    agora = datetime.now(timezone.utc)
    ultimas = estado.setdefault("paginas", {})
    ultima = ultimas.get(chave)
    if not forcar and ultima and agora - datetime.fromisoformat(ultima) < timedelta(minutes=intervalo_min - 2):
        return False
    ultimas[chave] = agora.isoformat()
    return True


def rodar_buscas(estado, cfg, cupons_cfg, notif, sess, forcar: bool, pasta_fixtures: Path | None = None):
    """Camada 2: busca no Buscapé por item. Só conta ofertas que casam com as palavras-chave."""
    intervalo = cfg.get("intervalo_paginas_min", 30)
    erros, leu_algo = [], False
    for item in cfg.get("itens", []):
        for termo in item.get("buscas", []) or []:
            if not pasta_fixtures and not _na_hora(estado, f"buscape:{termo}", intervalo, forcar):
                continue
            try:
                if pasta_fixtures:
                    html_busca = (pasta_fixtures / f"buscape_{item['id']}.html").read_text(encoding="utf-8")
                else:
                    html_busca = fontes.baixar_busca_buscape(termo, sess)
                resultados = fontes.parse_busca_buscape(html_busca)
                leu_algo = True
            except Exception as erro:  # noqa: BLE001
                erros.append(f"'{termo}': {erro}")
                continue
            for r in resultados:
                if item.get("voltagem") == 220 and itens.casa(item, r["nome"], r["preco"]):
                    r = conferir_voltagem(r, item, sess, pasta_fixtures)
                    if not r:
                        continue
                loja = texto.loja_canonica(r["loja_nome"])
                oferta = {"preco": r["preco"], "pagamento": None, "loja": loja, "loja_nome": r["loja_nome"],
                          "cupons": [], "frete_gratis": False, "titulo": r["nome"][:140],
                          "condicoes": ["conferir se é 220 V (a oferta não informa)"] if r.get("aviso_tensao") else [],
                          "texto_busca": r["nome"],
                          "cashback": {"nome": "cashback Buscapé", "percentual": r["cashback_pct"]}
                          if r["cashback_pct"] else None}
                avaliar(estado, [item], cupons_cfg, notif, oferta, "Buscapé", None, r["link"], r["id"],
                        todos_itens=cfg.get("itens", []), ativo_por=timedelta(minutes=intervalo + 10))
    if erros or leu_algo:
        registrar_saude(estado, notif, "Buscapé", RuntimeError("; ".join(erros)) if erros else None)


def _tensao(nome: str) -> str | None:
    n = texto.norm(nome)
    if re.search(r"220\s*v|bivolt", n):
        return "220"
    if re.search(r"(?<![0-9])(110|127)\s*v\b", n):
        return "110"
    return None


def conferir_voltagem(r: dict, item: dict, sess, pasta_fixtures: Path | None):
    """Produto do Buscapé junta as voltagens: abre a página e usa a oferta mais barata que não seja 110/127 V."""
    if _tensao(r["nome"]) or "/lead?" in r["link"]:
        return r  # o próprio nome já diz a voltagem (e casa() já descartou 110/127 V)
    try:
        if pasta_fixtures:
            arq = pasta_fixtures / f"buscape_produto_{item['id']}.html"
            if not arq.exists():
                return r
            pagina = arq.read_text(encoding="utf-8")
        else:
            pagina = fontes.baixar_pagina(r["link"], sess)
        ofertas = fontes.ofertas_produto_buscape(pagina)
    except Exception as erro:  # noqa: BLE001
        print(f"[voltagem] não consegui abrir {r['link']} ({type(erro).__name__}); mantenho com aviso")
        return {**r, "aviso_tensao": True}
    boas = [o for o in ofertas if _tensao(o["nome"]) != "110"]
    if not boas:
        print(f"[voltagem] {r['nome'][:50]}: só ofertas 110/127 V, descartado")
        return None
    o = min(boas, key=lambda o: o["preco"])
    return {**r, "preco": o["preco"], "loja_nome": o["loja_nome"] or r["loja_nome"],
            "nome": o["nome"] or r["nome"], "aviso_tensao": _tensao(o["nome"]) is None}


def rodar_paginas(estado, cfg, cupons_cfg, notif, sess, forcar: bool):
    """Camada 3: páginas de produto escolhidas a dedo. A saúde é contada uma vez por site e execução."""
    erros_por_site: dict[str, list] = {}
    for item in cfg.get("itens", []):
        for entrada in item.get("urls", []) or []:
            url = entrada if isinstance(entrada, str) else entrada["url"]
            intervalo = (entrada.get("intervalo_min") if isinstance(entrada, dict) else None) or \
                cfg.get("intervalo_paginas_min", 30)
            if not _na_hora(estado, url, intervalo, forcar):
                continue
            host = urlparse(url).netloc.replace("www.", "")
            erros_por_site.setdefault(host, [])
            try:
                dado = fontes.parse_pagina(fontes.baixar_pagina(url, sess))
                if not dado:
                    raise RuntimeError("preço não encontrado na página (bloqueio ou layout sem JSON-LD)")
            except Exception as erro:  # noqa: BLE001
                erros_por_site[host].append(str(erro)[:120])
                continue
            if not dado["disponivel"]:
                continue
            loja = (entrada.get("loja") if isinstance(entrada, dict) else None) or texto.loja_canonica(host)
            oferta = {"preco": dado["preco"], "pagamento": None, "loja": loja,
                      "loja_nome": texto.NOMES_LOJA.get(loja, host), "cupons": [], "cashback": None,
                      "condicoes": [], "frete_gratis": False, "titulo": dado["nome"][:140]}
            # a página foi escolhida a dedo para o item: não precisa casar palavras-chave
            avaliar(estado, [item], cupons_cfg, notif, oferta, host, None, url, url, casar=False,
                    todos_itens=cfg.get("itens", []), ativo_por=timedelta(minutes=intervalo + 10))
    for host, erros in erros_por_site.items():
        registrar_saude(estado, notif, host, RuntimeError("; ".join(erros)) if erros else None)


def resumo_diario(estado, cfg, notif, forcar: bool):
    agora = datetime.now(BRT)
    hoje = agora.date().isoformat()
    if not forcar and (estado.get("ultimo_resumo") == hoje or agora.hour < cfg.get("hora_resumo", 20)):
        return
    e = html.escape
    linhas = [f"📊 <b>Resumo diário — {agora.strftime('%d/%m %H:%M')}</b>"]
    ontem = (agora.date() - timedelta(days=1)).isoformat()
    for item in cfg.get("itens", []):
        h = estado.get("precos", {}).get(item["id"], {})
        dia = h.get("dia", {})
        partes = [f"• <b>{e(item['nome'])}</b> (alvo {preco.brl(item['alvo'])}):"]
        if dia.get("data") in (hoje, ontem):
            m = dia["min"]
            partes.append(f"menor em {dia['data'][8:10]}/{dia['data'][5:7]}: {preco.brl(m['preco'])} "
                          f"({e(m['fonte'])}, <a href=\"{e(m['link'], quote=True)}\">link</a>)")
        else:
            partes.append("sem ofertas vistas nas últimas 24h")
        if h.get("min"):
            partes.append(f"· menor já visto: {preco.brl(h['min']['preco'])} em {h['min']['quando'][:10]}")
        linhas.append(" ".join(partes))
    saude = estado.get("saude", {})
    ok = sorted(f for f, s in saude.items() if s.get("falhas", 0) == 0)
    ruim = sorted(f"{f} ({s['falhas']} falha{'s' if s['falhas'] > 1 else ''})" for f, s in saude.items() if s.get("falhas", 0) > 0)
    linhas.append(f"\n🟢 Fontes ok: {e(', '.join(ok)) or '—'}")
    if ruim:
        linhas.append(f"🔴 Com falha: {e(', '.join(ruim))}")
    corte = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    quase_radar = sorted((q for q in estado.get("radar_quase", []) if q["data"] >= corte),
                         key=lambda q: -q["nota"])[:10]
    if quase_radar:
        linhas.append("\n⚡ <b>Radar, nota 55–69</b> (não geraram alerta):")
        for q in quase_radar:
            linhas.append(f"• {q['nota']} · {e(q['nome'][:70])}: {preco.brl(q['final'])} (normal "
                          f"{preco.brl(q['normal'])}) · <a href=\"{e(q['link'], quote=True)}\">oferta</a>")
    varredura = _yaml(RAIZ / "achados.yaml")
    if varredura.get("resumo"):
        linhas.append(f"\n🔎 <b>Varredura do Claude</b> ({e(str(varredura.get('ultima_varredura', '')))}): "
                      f"{e(str(varredura['resumo']))[:600]}")
    ativas = [c for _, c in interacao.compras_ativas(estado)]
    if ativas:
        linhas.append("🛒 Vigiando compras: " + e(", ".join(c["nome"][:40] for c in ativas)))
    cupons = estado.get("cupons_vistos", {})
    if cupons:
        lista = "; ".join(f"{texto.NOMES_LOJA.get(l, l)}: {', '.join(sorted(c))}" for l, c in sorted(cupons.items()))
        linhas.append(f"🎟️ Cupons vistos nos canais (7 dias): {e(lista)}")
    if notif.enviar("\n".join(linhas)):
        estado["ultimo_resumo"] = hoje


def resumo_semanal(estado, cfg, notif, forcar: bool):
    """Domingo às 20h: o que chegou perto (até 10% acima do teto) e o radar com nota 60–69."""
    agora = datetime.now(BRT)
    hoje = agora.date().isoformat()
    if not forcar and (agora.weekday() != 6 or agora.hour < cfg.get("hora_resumo", 20)
                       or estado.get("ultimo_semanal") == hoje):
        return
    e = html.escape
    desde = (agora.date() - timedelta(days=7)).isoformat()
    linhas = [f"📉 <b>Quase alertas da semana</b> ({(agora - timedelta(days=7)).strftime('%d/%m')}–{agora.strftime('%d/%m')})"]
    quase = sorted((q for q in estado.get("quase", []) if q["data"] >= desde), key=lambda q: (q["tipo"], q["nome"]))
    if not quase:
        linhas.append("Nenhum item, viagem ou pacote chegou a 10% do teto.")
    for q in quase:
        faltou = q["valor"] - q["teto"]
        ativa = "ainda ativa" if any(r.get("link") == q["link"] and r["quando"] >= (agora - timedelta(hours=1)).isoformat(timespec="minutes")
                                     for h in estado.get("precos", {}).values() for r in h.get("ultimos", [])) else "pode ter acabado"
        linhas.append(f"• {e(q['nome'])}: {preco.brl(q['valor'])} (teto {preco.brl(q['teto'])}, faltou "
                      f"{preco.brl(faltou)} = {faltou / q['teto'] * 100:.0f}%) · {e(q['fonte'])} · "
                      f"{q['data'][8:10]}/{q['data'][5:7]} · {ativa} · <a href=\"{e(q['link'], quote=True)}\">link</a>")
    radar_q = sorted((q for q in estado.get("radar_quase", []) if q["data"][:10] >= desde and q["nota"] >= 60),
                     key=lambda q: -q["nota"])[:15]
    if radar_q:
        linhas.append("\n⚡ <b>Radar, nota 60–69</b>")
        for q in radar_q:
            linhas.append(f"• {q['nota']} · {e(q['nome'][:70])}: {preco.brl(q['final'])} (normal {preco.brl(q['normal'])})"
                          f" · {q['data'][8:10]}/{q['data'][5:7]} · <a href=\"{e(q['link'], quote=True)}\">oferta</a>")
    # sugestões de ajuste (o monitor não muda os tetos sozinho)
    sugestoes = []
    inicio = estado.get("inicio", hoje)
    quatro = (agora.date() - timedelta(days=28)).isoformat()
    for item in cfg.get("itens", []):
        alertas = [q for q in estado.get("contagem_alertas", {}).get(item["nome"], []) if q[:10] >= desde]
        perto = [q for q in estado.get("quase", []) if q["nome"] == item["nome"] and q["data"] >= quatro]
        if len(alertas) > 5:
            sugestoes.append(f"{item['nome']}: {len(alertas)} alertas na semana, talvez baixar o teto")
        elif inicio <= quatro and not perto and not estado.get("contagem_alertas", {}).get(item["nome"]):
            sugestoes.append(f"{item['nome']}: 4 semanas sem nenhum quase alerta, talvez subir o teto "
                             f"(hoje {preco.brl(item['alvo'])})")
    if sugestoes:
        linhas.append("\n💡 <b>Sugestões</b> (você decide; o monitor não muda os tetos sozinho):")
        linhas += [f"• {e(x)}" for x in sugestoes]
    if notif.enviar("\n".join(linhas)):
        estado["ultimo_semanal"] = hoje


def rodar_compras(estado, cfg, notif, sess, forcar: bool):
    """Compras sem item da LISTA (radar ou /comprei por nome/link): busca no Buscapé ou lê a página."""
    intervalo = cfg.get("intervalo_paginas_min", 30)
    for cid, c in interacao.compras_ativas(estado):
        if c.get("item_id") or c.get("tipo") != "produto":
            continue
        if not _na_hora(estado, f"compra:{cid}", intervalo, forcar):
            continue
        try:
            if c.get("termo"):
                alvo_t = radar.tokens(c["termo"])
                for r in fontes.parse_busca_buscape(fontes.baixar_busca_buscape(c["termo"], sess)):
                    if alvo_t and len(alvo_t & radar.tokens(r["nome"])) / len(alvo_t) >= 0.8:
                        interacao.checar_compra(estado, notif, c, r["preco"], f"{r['loja_nome']} · Buscapé", r["link"])
            elif c.get("link"):
                dado = fontes.parse_pagina(fontes.baixar_pagina(c["link"], sess))
                if dado and dado["disponivel"]:
                    interacao.checar_compra(estado, notif, c, dado["preco"], "página da loja", c["link"])
        except Exception as erro:  # noqa: BLE001
            print(f"[compras] {c['nome'][:40]}: {type(erro).__name__}")


def rodar_achados(estado, cfg, notif, caminho: Path):
    """Achados da varredura diária do Claude (rotina na nuvem grava achados.yaml; aqui eles vão pro Telegram)."""
    dados = _yaml(caminho)
    enviados = estado.setdefault("achados_enviados", {})
    e = html.escape
    for a in dados.get("achados") or []:
        aid = str(a.get("id") or "")
        if not aid or aid in enviados:
            continue
        tipo = a.get("tipo", "radar")
        item = next((i for i in cfg.get("itens", []) if i["id"] == a.get("item_id")), None)
        linhas = [f"🔎 <b>Varredura do Claude</b> · {e(str(a.get('titulo', '')))}"]
        if a.get("preco"):
            p = f"<b>{preco.brl(float(a['preco']))}</b>"
            if item:
                p += f" (alvo {preco.brl(item['alvo'])})"
            if a.get("loja"):
                p += f" · {e(str(a['loja']))}"
            linhas.append(p)
        if a.get("detalhe"):
            linhas.append(e(str(a["detalhe"])))
        if a.get("fonte"):
            linhas.append(f"Fonte: {e(str(a['fonte']))}")
        if a.get("link"):
            linhas.append(f"<a href=\"{e(str(a['link']), quote=True)}\">ver oferta</a>")
        msg = "\n".join(linhas)
        if tipo == "aviso":
            ok = notif.enviar(msg)
        else:
            botoes = {"item": "lista", "viagem": "viagem"}.get(tipo, "radar")
            destino = "radar" if botoes == "radar" else "lista"
            ok = interacao.alertar(
                estado, notif, msg, chave=f"achado|{aid}", tipo=botoes, destino=destino, repetir=False,
                dados={"nome": (item or {}).get("nome") or str(a.get("titulo", ""))[:80],
                       "preco": float(a.get("preco") or 0), "item_id": a.get("item_id"),
                       "link": a.get("link"), "termo": None if item else str(a.get("titulo", ""))[:80],
                       "rota": a.get("rota"), "chave_produto": f"achado|{aid}"})
        if ok:
            enviados[aid] = datetime.now(timezone.utc).isoformat()
    corte = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    estado["achados_enviados"] = {k: v for k, v in enviados.items() if v >= corte}


def _yaml(caminho):
    if caminho and Path(caminho).exists():
        return yaml.safe_load(Path(caminho).read_text(encoding="utf-8")) or {}
    return {}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Monitor de ofertas relâmpago")
    ap.add_argument("--simular", action="store_true", help="imprime as mensagens em vez de mandar")
    ap.add_argument("--fixtures", type=Path, help="lê o HTML dos canais desta pasta (teste offline)")
    ap.add_argument("--sem-paginas", action="store_true", help="pula o Buscapé e as páginas de produto")
    ap.add_argument("--forcar-paginas", action="store_true", help="ignora o intervalo do Buscapé e das páginas")
    ap.add_argument("--resumo", action="store_true", help="manda o resumo diário agora")
    ap.add_argument("--teste-telegram", action="store_true", help="só manda uma mensagem de teste")
    ap.add_argument("--produtos", type=Path, default=RAIZ / "produtos.yaml")
    ap.add_argument("--cupons", type=Path, default=RAIZ / "cupons.yaml")
    ap.add_argument("--estado", type=Path, default=RAIZ / "state.json")
    ap.add_argument("--radar", type=Path, help="config do radar (padrão: radar.yaml; desligado com --fixtures)")
    ap.add_argument("--viagens", type=Path, help="config de viagens (padrão: viagens.yaml; desligado com --fixtures)")
    ap.add_argument("--semanal", action="store_true", help="manda o resumo semanal agora")
    a = ap.parse_args(argv)
    if not a.fixtures:
        a.radar = a.radar or RAIZ / "radar.yaml"
        a.viagens = a.viagens or RAIZ / "viagens.yaml"

    notif = Notificador(a.simular)
    if a.teste_telegram:
        notif.enviar("✅ Monitor de ofertas conectado. Os alertas vão chegar aqui.")
        return notif
    cfg = yaml.safe_load(a.produtos.read_text(encoding="utf-8")) or {}
    cupons_cfg = yaml.safe_load(a.cupons.read_text(encoding="utf-8")) or {}
    estado = carregar_estado(a.estado)
    sess = fontes.sessao()

    estado.setdefault("inicio", datetime.now(BRT).date().isoformat())
    interacao.processar_atualizacoes(estado, notif, cfg.get("itens", []))
    novos, _ = rodar_canais(estado, cfg, cupons_cfg, notif, sess, a.fixtures)
    if not a.sem_paginas:
        rodar_buscas(estado, cfg, cupons_cfg, notif, sess, a.forcar_paginas, a.fixtures)
        if not a.fixtures:
            rodar_paginas(estado, cfg, cupons_cfg, notif, sess, a.forcar_paginas)
            rodar_compras(estado, cfg, notif, sess, a.forcar_paginas)
    quase = lambda *x, **k: registrar_quase(estado, *x, **k)  # noqa: E731
    radar.rodar(estado, _yaml(a.radar), cupons_cfg, notif, novos, sess, quase)
    viagens.rodar(estado, _yaml(a.viagens), notif, novos, sess, quase)
    if not a.fixtures:
        rodar_achados(estado, cfg, notif, RAIZ / "achados.yaml")
    interacao.repetir_pendentes(estado, notif)
    interacao.encerrar_compras(estado, notif)
    resumo_diario(estado, cfg, notif, a.resumo)
    resumo_semanal(estado, cfg, notif, a.semanal)
    interacao.limpar(estado)
    estado["ultima_execucao"] = datetime.now(BRT).isoformat(timespec="seconds")
    salvar_estado(estado, a.estado)
    return notif
