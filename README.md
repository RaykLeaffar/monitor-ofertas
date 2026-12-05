# monitor-ofertas

Vigia ofertas relâmpago e avisa no Telegram quando o **preço final** (cupom, desconto do Pix e frete já descontados) fica no alvo ou abaixo dele. Roda no GitHub Actions a cada 10 minutos. Só lê páginas públicas e avisa: não compra, não cria conta e não preenche formulário.

## Arquivos

| Arquivo | Para que serve |
|---|---|
| `produtos.yaml` | Itens, palavras-chave, alvos, canais e páginas de produto. É aqui que você acrescenta itens. |
| `cupons.yaml` | Cupons, descontos de pagamento, extras (Prime, Programe e Poupe), saldo/moedas e cashback por loja. |
| `radar.yaml` | ⚡ RADAR: categorias, marcas, lojas confiáveis e a regra do menor preço do histórico (margem, mínimo de registros, canais pesquisados). |
| `viagens.yaml` | ✈️🚢🧳 Rotas, cruzeiros, pacotes, milhas e prazos, com os tetos "fora da curva". |
| `state.json` | Estado salvo pelo próprio workflow: posts já vistos, alertas enviados, histórico de preço, saúde das fontes. Não edite. |
| `monitor/` | Código: `fontes.py` (adaptadores), `texto.py` (preço/loja/cupom do post), `itens.py` (palavras-chave), `preco.py` (otimizador do preço final), `telegram.py` (envio, botões), `interacao.py` (cliques, repetição, `/comprei`, vigília de 7 dias), `radar.py`, `viagens.py`, `principal.py` (execução e resumos). |
| `tests/` | Testes com o HTML real dos canais salvo em 01/12/2026. |

## Camadas

1. **Canais do Telegram** (`t.me/s/<canal>`), a cada execução: Promobit, Pelando, Achados do TB, Pechinchou, Guru das Promoções, Melhores Destinos e Passageiro de Primeira. Os mesmos posts alimentam a LISTA, o RADAR e as viagens.
2. e 3. **Páginas de produto** (lojas e comparadores como Zoom e Buscapé): coloque o link em `urls:` do item. O preço é lido do JSON-LD (schema.org) ou das metatags da página, a cada 30 min. Loja que bloqueia robô aparece como fonte com falha no resumo diário.
4. **Varredura geral diária**: fica fora deste repositório (tarefa agendada do Claude).

## Como o preço final é calculado

`anunciado − cupons − extras − desconto do pagamento − saldo + frete`. O monitor testa todas as combinações válidas (cupom exclusivo ou cumulativos, com ou sem pagamento, `acumula_pagamento: false`, mínimo, teto, validade, frete grátis acima de X) e mostra a mais barata. O cashback aparece numa linha separada (só o melhor portal: Méliuz **ou** Inter Shop), com o "líquido depois do cashback". Quando a combinação mais barata exige alguma condição (conta nova, app, cartão), o alerta mostra também o preço sem condições especiais.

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

## Alertas no Telegram

| Destino | O que chega | Segredo |
|---|---|---|
| 🎯 LISTA (conversa com o bot) | itens de `produtos.yaml`, viagens, milhas, resumos. Fixado, com botões ✅ Vi / ❌ Não quero / 🛒 Comprei (✈️ Já comprei nas viagens). Sem "Vi", repete a cada ~15–20 min, até 3 vezes, enquanto a oferta estiver ativa. | `TELEGRAM_CHAT_ID` |
| ⚡ RADAR (grupo separado, com som) | ofertas de qualquer produto que estejam no **menor preço do histórico de promoções** do mesmo produto (posts antigos dos canais, 1 a 2 anos) ou até 5% acima. Sem histórico suficiente, não alerta. Enquanto o grupo não existir, vão para a LISTA. | `TELEGRAM_RADAR_CHAT_ID` |

Os cliques são lidos a cada execução (até 10 min de atraso). Comandos na conversa com o bot: `/comprei <link ou nome> <preço>`, `/compras`, `/ajuda`.

**🛒 Vigiar o que comprei:** depois do "Comprei", por 7 dias (prazo de arrependimento do CDC) o monitor avisa se o preço final cair R$ 30 ou 5% (o que for maior). No 7º dia manda o menor preço visto.

**Criar o grupo do RADAR:** no Telegram, crie um grupo (ex.: "⚡ Radar de ofertas"), adicione o bot, mande uma mensagem no grupo, abra `https://api.telegram.org/bot<TOKEN>/getUpdates` e copie o `"chat":{"id":-100...}` (número negativo). Cadastre como segredo `TELEGRAM_RADAR_CHAT_ID`. Para diferenciar pelo toque, escolha um som próprio nas notificações do grupo.

## Resumos

- **Diário, às 20h** (na LISTA): menor preço do dia de cada item x alvo, o radar com nota 55–69, as compras vigiadas, as fontes e os cupons vistos nos canais.
- **Semanal, domingo às 20h**: quase alertas (até 10% acima do teto) e radar com nota 60–69, com sugestão de subir ou baixar tetos. O monitor nunca muda os tetos sozinho.
- **Prazos das viagens**: lembrete em 31/12/2026 e 31/03/2027; relatório em 15/01/2027 (viagem de abril) e 15/04/2027 (viagem de agosto) com o melhor preço visto de cada rota, cruzeiro e pacote.

## Saúde

- Fonte que falha 3 vezes seguidas gera um aviso; quando volta, outro aviso.
- O resumo diário (às 20h) traz o menor preço do dia e o menor já visto de cada item, as fontes funcionando e os cupons vistos nos canais nos últimos 7 dias.
