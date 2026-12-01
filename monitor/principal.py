"""Uma execução do monitor: lê as fontes, calcula o preço final, alerta, salva o estado."""
import argparse
import html
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

from . import fontes, itens, preco, texto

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
    caminho.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


# ---------------- Telegram ----------------

class Notificador:
    def __init__(self, simular: bool):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN")
        self.chat = os.environ.get("TELEGRAM_CHAT_ID")
        self.simular = simular or not (self.token and self.chat)
        self.enviadas = []

    def enviar(self, msg: str, tentativas: int = 3) -> bool:
        """Manda a mensagem; tenta de novo em queda de rede. Nunca derruba a execução."""
        self.enviadas.append(msg)
        if self.simular:
            print("----- [simulação: mensagem que iria para o Telegram] -----\n" + msg + "\n", flush=True)
            return True
        for i in range(tentativas):
            try:
                r = requests.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    json={"chat_id": self.chat, "text": msg, "parse_mode": "HTML",
                          "disable_web_page_preview": True},
                    timeout=20,
                )
                if r.ok:
                    return True
                print(f"Telegram recusou ({r.status_code}): {r.text[:200]}", file=sys.stderr)
                if r.status_code == 429:
                    espera = r.json().get("parameters", {}).get("retry_after", 5)
                elif r.status_code >= 500:
                    espera = 3 * (i + 1)
                else:
                    return False  # erro de token/chat/HTML: repetir não resolve
            except requests.RequestException as erro:
                # só o tipo do erro: a mensagem do requests pode conter a URL com o token
                print(f"Falha de rede ao enviar ao Telegram ({type(erro).__name__}), tentativa {i + 1}",
                      file=sys.stderr)
                espera = 3 * (i + 1)
            time.sleep(min(espera, 30))
        return False


def formatar_alerta(item: dict, calc: dict, oferta: dict, fonte: str, quando: datetime | None, link: str,
                    link_oferta: str | None = None, historico: str | None = None) -> str:
    e = html.escape
    linhas = [f"🔥 <b>{e(item['nome'])} — {preco.brl(calc['final'])} final</b> (alvo {preco.brl(item['alvo'])})"]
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
    if calc["condicoes"]:
        linhas.append("Condições: " + e("; ".join(calc["condicoes"])))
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

def avaliar(estado, cfg_itens, cupons_cfg, notif, oferta, fonte, quando, link, chave_base, casar=True,
            link_oferta=None) -> bool:
    """Retorna False se algum alerta não chegou ao Telegram."""
    tudo_enviado = True
    if not oferta["preco"]:
        return tudo_enviado
    for item in cfg_itens:
        if casar and not itens.casa(item, oferta["texto_busca"], oferta["preco"]):
            continue
        if oferta["preco"] < item.get("preco_min", 0):
            continue
        calc = preco.calcular(oferta["preco"], oferta["loja"], cupons_cfg, oferta, item["id"])
        min_anterior = dict((estado.get("precos", {}).get(item["id"]) or {}).get("min") or {})
        registrar_preco(estado, item["id"], calc["final"], fonte, link)
        print(f"[casou] {item['id']}: {preco.brl(calc['final'])} final ({fonte})")
        if calc["final"] <= float(item["alvo"]):
            chave = f"{chave_base}|{item['id']}|{calc['final']:.0f}"
            if not ja_alertado(estado, chave):
                hist = linha_historico(item, calc["final"], min_anterior)
                if notif.enviar(formatar_alerta(item, calc, oferta, fonte, quando, link, link_oferta, hist)):
                    estado.setdefault("alertados", {})[chave] = datetime.now(timezone.utc).isoformat()
                else:
                    tudo_enviado = False
    return tudo_enviado


def rodar_canais(estado, cfg, cupons_cfg, notif, sess, pasta_fixtures: Path | None):
    agora = datetime.now(timezone.utc)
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
            if not enviado:
                vistos.remove(post["id"])  # alerta não chegou: tenta de novo na próxima execução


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
                loja = texto.loja_canonica(r["loja_nome"])
                oferta = {"preco": r["preco"], "pagamento": None, "loja": loja, "loja_nome": r["loja_nome"],
                          "cupons": [], "condicoes": [], "frete_gratis": False, "titulo": r["nome"][:140],
                          "texto_busca": r["nome"],
                          "cashback": {"nome": "cashback Buscapé", "percentual": r["cashback_pct"]}
                          if r["cashback_pct"] else None}
                avaliar(estado, [item], cupons_cfg, notif, oferta, "Buscapé", None, r["link"], r["id"])
    if erros or leu_algo:
        registrar_saude(estado, notif, "Buscapé", RuntimeError("; ".join(erros)) if erros else None)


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
            avaliar(estado, [item], cupons_cfg, notif, oferta, host, None, url, url, casar=False)
    for host, erros in erros_por_site.items():
        registrar_saude(estado, notif, host, RuntimeError("; ".join(erros)) if erros else None)


def resumo_diario(estado, cfg, notif, forcar: bool):
    agora = datetime.now(BRT)
    hoje = agora.date().isoformat()
    if not forcar and (estado.get("ultimo_resumo") == hoje or agora.hour < cfg.get("hora_resumo", 8)):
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
    cupons = estado.get("cupons_vistos", {})
    if cupons:
        lista = "; ".join(f"{texto.NOMES_LOJA.get(l, l)}: {', '.join(sorted(c))}" for l, c in sorted(cupons.items()))
        linhas.append(f"🎟️ Cupons vistos nos canais (7 dias): {e(lista)}")
    if notif.enviar("\n".join(linhas)):
        estado["ultimo_resumo"] = hoje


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
    a = ap.parse_args(argv)

    notif = Notificador(a.simular)
    if a.teste_telegram:
        notif.enviar("✅ Monitor de ofertas conectado. Os alertas vão chegar aqui.")
        return notif
    cfg = yaml.safe_load(a.produtos.read_text(encoding="utf-8")) or {}
    cupons_cfg = yaml.safe_load(a.cupons.read_text(encoding="utf-8")) or {}
    estado = carregar_estado(a.estado)
    sess = fontes.sessao()

    rodar_canais(estado, cfg, cupons_cfg, notif, sess, a.fixtures)
    if not a.sem_paginas:
        rodar_buscas(estado, cfg, cupons_cfg, notif, sess, a.forcar_paginas, a.fixtures)
        if not a.fixtures:
            rodar_paginas(estado, cfg, cupons_cfg, notif, sess, a.forcar_paginas)
    resumo_diario(estado, cfg, notif, a.resumo)
    estado["ultima_execucao"] = datetime.now(BRT).isoformat(timespec="seconds")
    salvar_estado(estado, a.estado)
    return notif
