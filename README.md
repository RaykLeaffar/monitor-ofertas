# monitor-ofertas

Vigia ofertas relâmpago e avisa no Telegram quando o **preço final** (cupom, desconto do Pix e frete já descontados) fica no alvo ou abaixo dele. Roda no GitHub Actions a cada 10 minutos. Só lê páginas públicas e avisa: não compra, não cria conta e não preenche formulário.

## Arquivos

| Arquivo | Para que serve |
|---|---|
| `produtos.yaml` | Itens, palavras-chave, alvos, canais e páginas de produto. É aqui que você acrescenta itens. |
| `cupons.yaml` | Cupons, descontos de pagamento e cashback por loja, com teto, mínimo, validade e condições. |
| `state.json` | Estado salvo pelo próprio workflow: posts já vistos, alertas enviados, histórico de preço, saúde das fontes. Não edite. |
| `monitor/` | Código: `fontes.py` (adaptadores), `texto.py` (preço/loja/cupom do post), `itens.py` (palavras-chave), `preco.py` (preço final), `principal.py` (execução, alertas, resumo). |
| `tests/` | Testes com o HTML real dos canais salvo em 01/12/2026. |

## Camadas

1. **Canais do Telegram** (`t.me/s/<canal>`), a cada execução: Promobit, Pelando, Achados do TB, Pechinchou e Guru das Promoções.
2. e 3. **Páginas de produto** (lojas e comparadores como Zoom e Buscapé): coloque o link em `urls:` do item. O preço é lido do JSON-LD (schema.org) ou das metatags da página, a cada 30 min. Loja que bloqueia robô aparece como fonte com falha no resumo diário.
4. **Varredura geral diária**: fica fora deste repositório (tarefa agendada do Claude).

## Como o preço final é calculado

`anunciado − cupom − desconto do pagamento + frete`. O cashback aparece numa linha separada.

- Se o post já cita um cupom, o preço do post já tem esse cupom. Só entram, a mais, cupons de `cupons.yaml` marcados como `cumulativo: true`.
- Se o post diz "Pix" ou "à vista", o desconto de pagamento já está no preço.
- Quando o post traz mais de um preço, vale o do Pix/à vista.
- O alerta lista as condições de cada desconto (app, conta nova, cartão, Prime, Meli+).

## Rodar no computador

```
pip install -r requirements.txt
python -m pytest -q
python -m monitor --simular            # imprime os alertas em vez de mandar
python -m monitor --simular --resumo   # força o resumo diário
```

Com `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` no ambiente e sem `--simular`, as mensagens vão para o Telegram.

## Bot do Telegram

1. No Telegram, abra **@BotFather** e mande `/newbot`. Escolha um nome (ex.: "Monitor de Ofertas") e um usuário terminado em `bot`.
2. O BotFather responde com o **token** (`123456789:AA...`). Guarde: ele é a senha do bot.
3. Abra a conversa com o seu bot novo e mande qualquer mensagem (ex.: `oi`). Sem isso o bot não consegue falar com você.
4. No navegador, abra `https://api.telegram.org/bot<TOKEN>/getUpdates` (troque `<TOKEN>` pelo token). Procure `"chat":{"id":123456789` — esse número é o **chat_id**.
5. No GitHub: repositório → **Settings → Secrets and variables → Actions → New repository secret**. Crie `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
6. **Actions → monitor → Run workflow**, marcando "Só mandar uma mensagem de teste". A mensagem deve chegar no Telegram. Depois rode de novo marcando "Mandar o resumo diário agora".

## Saúde

- Fonte que falha 3 vezes seguidas gera um aviso; quando volta, outro aviso.
- O resumo diário (a partir das 8h) traz o menor preço do dia e o menor já visto de cada item, as fontes funcionando e os cupons vistos nos canais nos últimos 7 dias.
