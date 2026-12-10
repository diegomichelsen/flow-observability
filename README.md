# 🛰️ SENTINEL · Observabilidade e confiabilidade de automações

[![SENTINEL](https://github.com/diegomichelsen/flow-observability/actions/workflows/sentinel.yml/badge.svg)](https://github.com/diegomichelsen/flow-observability/actions/workflows/sentinel.yml)
[![Testes](https://github.com/diegomichelsen/flow-observability/actions/workflows/testes.yml/badge.svg)](https://github.com/diegomichelsen/flow-observability/actions/workflows/testes.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Testes](https://img.shields.io/badge/testes-41%20passando-22D3A8)
![Licença](https://img.shields.io/badge/licen%C3%A7a-MIT-7B6EF6)

**EN** · A reliability engine for business automations: detects incidents, retries with backoff and jitter, trips circuit breakers, parks poison messages in a dead-letter queue, guarantees idempotency on replays, gates AI outputs by confidence and grounding with a human review queue, and routes deduplicated alerts by severity with escalation. Structured logs, SLOs with error budgets and self health checks included. Demo data is fictional.

**PT-BR** · Motor de confiabilidade para automações: detecta incidentes, faz retry com backoff e jitter, abre circuit breaker, separa mensagens problemáticas numa DLQ, garante idempotência em reentregas e replays, só deixa a IA publicar sozinha quando a confiança é alta e a evidência existe, manda o resto para revisão humana e notifica falhas críticas por severidade, sem spam e com escalonamento.

![Demonstração](docs/demo.gif)

### 👉 [Abrir o painel ao vivo](https://diegomichelsen.github.io/flow-observability/)

> **Dados 100% fictícios.** A execução em Python é real: o simulador reproduz, evento por evento, a linha do tempo que `src/sentinel.py` gravou em `docs/resultado.json`. Veja [Do demo à produção](#do-demo-à-produção).

## Sumário

- [O problema](#o-problema)
- [O que a automação demonstra](#o-que-a-automação-demonstra)
- [Resultados da demonstração](#resultados-da-demonstração)
- [Arquitetura](#arquitetura)
- [Regras de confiabilidade](#regras-de-confiabilidade)
- [Painel](#painel)
- [Qualidade e confiabilidade](#qualidade-e-confiabilidade)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Rodando na sua máquina](#rodando-na-sua-máquina)
- [API](#api)
- [Configuração](#configuração)
- [Publicação](#publicação)
- [Do demo à produção](#do-demo-à-produção)
- [Roadmap](#roadmap)
- [Autor](#autor)

## O problema

Automação que falha em silêncio custa mais do que automação que não existe. Os problemas de sempre:

- **Falha invisível**: o fornecedor devolve 429, o banco cai cinco minutos, o token expira de madrugada, e alguém só percebe quando o relatório não chega.
- **Retry que piora**: tentativas imediatas e sincronizadas derrubam de vez um fornecedor que estava só lento.
- **Duplicidade**: webhook reentregue ou timeout depois do commit viram cobrança, ticket ou linha duplicada.
- **IA confiante e errada**: um modelo com 0,95 de confiança citando um pedido que não existe é publicado sem ninguém ver.
- **Alerta demais**: 40 mensagens iguais no Slack e ninguém sabe qual é a causa raiz; o crítico se perde no ruído.
- **Automação que parou**: o job que não roda não gera erro nenhum. Só silêncio.

## O que a automação demonstra

| Tema | Como o SENTINEL resolve | Onde |
|---|---|---|
| Detecção de incidentes | Taxa de erro em janela de 5 min, circuito aberto, credencial expirada, DLQ crescendo, fila de revisão estourando e **heartbeat** de jobs agendados (automação silenciosa) | `sentinel.py` → `_tick` |
| Tratamento de falhas | Retry com backoff exponencial + jitter, respeito ao `Retry-After`, checkpoint por etapa, erro não recuperável direto para a DLQ | `resiliencia.py` |
| Circuit breaker | Fechado → aberto (N falhas seguidas ou taxa ≥ 50%) → meio-aberto com 1 sonda → fechado; cooldown dobra a cada sonda falha | `resiliencia.py` |
| Dead-letter queue | Motivo, erro, tentativas e se é reprocessável; replay seguro no fim do turno | `resiliencia.py` |
| Idempotência | Chave por conteúdo (sha256), duplicata concluída/em voo descartada, chave liberada após falha, **ledger de efeitos** que transforma timeout pós-commit em no-op | `idempotencia.py` |
| Confiabilidade da IA | Contrato JSON, grounding da evidência, checagem de entidades, limiares 0,85/0,60, calibração confiança × acerto real | `ia_confiabilidade.py` |
| Revisão humana | Fila priorizada com SLA, aprovar/corrigir no painel e na API, trilha de auditoria | painel + `api/main.py` |
| Notificações inteligentes | Roteamento por severidade, agrupamento por fingerprint, correlação com causa raiz, escalonamento em 3 níveis, aviso de recuperação | `alertas.py` |
| Logs estruturados | JSON lines com `ts`, `nivel`, `evento`, `job`, `workflow`, `conector`, `tentativa`, sem dados sensíveis | `observabilidade.py`, `schema/` |
| Monitoramento interno | SLOs com error budget, métricas por conector (p50/p95), health checks do próprio monitor, `/health` e `/metrics` (Prometheus) | `observabilidade.py`, `api/` |

## Resultados da demonstração

Última execução local (`python -m src.sentinel`, seed 42). O workflow agendado atualiza `docs/resultado.json` a cada dia útil.

| Cenário | Mensagens | Concluídas (únicas) | Retries | Duplicatas bloqueadas | Efeitos duplicados | DLQ final | IA auto / revisão | Notificações evitadas |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Operação completa (45 min) | 225 | 190 / 209 (90,9%) | 65 | 14 | **0** | 21 ¹ | 94 / 30 | 76 (81,7%) |
| Tempestade de 429 | 166 | 162 / 162 (100%) | 112 | 4 | **0** | 0 | 23 / 3 | 42 (89,4%) |
| Queda do warehouse | 156 | 151 / 151 (100%) | 124 | 5 | **0** | 0 | 66 / 7 | 32 (78,0%) |
| IA com baixa confiança | 157 | 153 / 153 (100%) | 29 | 4 | **0** | 0 | 46 / 81 | 40 (90,9%) |
| Duplicatas e replay | 165 | 127 / 129 (98,4%) | 65 | 36 | **0** | 2 ² | 49 / 7 | 18 (62,1%) |

¹ 18 chamadas do Jira com token expirado (não reprocessáveis: exigem rotação do segredo, viram **um** alerta SEV2 com 18 ocorrências) + 3 payloads inválidos.
² Payloads inválidos plantados de propósito.

Destaques do cenário principal:

- **0 efeitos duplicados** em 869 mensagens, com 65 reentregas e timeouts depois do commit (16 escritas deduplicadas pelo ledger no cenário de replay).
- **100% de precisão** nos itens que a IA publicou sozinha; **11 sugestões erradas** e **10 alucinações** barradas pelo gate antes de chegar ao cliente.
- **25 notificações** em vez de 101: 76 ocorrências agrupadas no alerta aberto, 2 taxas de erro correlacionadas ao circuito do PostgreSQL.
- **Export do data lake parado** detectado por heartbeat aos 32 min, sem nenhum erro no log.
- Os 5 cenários rodam em ~150 ms (simulação por eventos discretos, sem `sleep`).

## Arquitetura

```mermaid
flowchart LR
    A[⏰ Agendador<br/>GitHub Actions / cron] --> B
    W[📨 Webhooks<br/>at-least-once] --> B
    B[Validação de schema] -->|inválido| DLQ[(Dead-letter queue)]
    B --> I{Idempotência<br/>chave sha256}
    I -->|duplicata| X[Descarta e reaproveita resultado]
    I -->|nova / replay| CB{Circuit breaker<br/>por conector}
    CB -->|aberto| R
    CB --> C[Conectores<br/>Intercom · Jira · LLM · PostgreSQL · S3]
    C -->|falha transitória| R[Retry<br/>backoff + jitter + Retry-After]
    R -->|esgotou| DLQ
    C -->|401 / 400| DLQ
    C --> G{Gate de IA<br/>confiança + grounding}
    G -->|≥ 0,85 e evidência real| E[Efeitos via ledger idempotente]
    G -->|dúvida / alucinação| H[👤 Revisão humana]
    H --> E
    DLQ -->|replay seguro| I
    C -.métricas.-> O[Observabilidade<br/>logs JSON · SLOs · health]
    O --> N[Notificador<br/>severidade · dedupe · escalonamento]
    N --> S[Slack · PagerDuty · e-mail]
    O --> J[resultado.json] --> P[📊 Painel SENTINEL<br/>GitHub Pages]
```

| Camada | Função | Arquivo |
|---|---|---|
| Ingestão | Carga fictícia reprodutível com anomalias plantadas | `src/gerar_dados.py` |
| Resiliência | Retry, circuit breaker, DLQ | `src/resiliencia.py` |
| Idempotência | Store de chaves + ledger de efeitos | `src/idempotencia.py` |
| Conectores | Modelo de falhas determinístico por cenário | `src/conectores.py` |
| IA | Modelo simulado + gate de confiança + calibração | `src/ia_confiabilidade.py` |
| Alertas | Roteamento, agrupamento, correlação, escalonamento | `src/alertas.py` |
| Observabilidade | Logs JSON, métricas, SLOs, `Execucao` | `src/observabilidade.py` |
| Orquestração | Simulação por eventos discretos, payload, publicação | `src/sentinel.py` |
| API | Health, métricas Prometheus, ingestão idempotente, revisão | `src/api/main.py` |
| Apresentação | Painel SENTINEL (HTML único) | `docs/index.html` |
| Orquestração CI | Testes em PR + execução agendada | `.github/workflows/` |

Detalhes e decisões técnicas em [docs/architecture.md](docs/architecture.md).

## Regras de confiabilidade

| Situação | O que acontece |
|---|---|
| 429 Too Many Requests | Retry respeitando `Retry-After`; não conta para abrir o circuito (é throttling, não queda) |
| 503 / timeout | Retry com backoff exponencial (1 s, 2 s, 4 s… teto 60 s) e jitter; conta para o circuito |
| 5 falhas seguidas ou ≥ 50% das últimas 10 | Circuito abre por 30 s; chamadas falham rápido e o retry espera o cooldown |
| Circuito meio-aberto | Libera 1 chamada de teste: sucesso fecha, falha reabre com cooldown dobrado (até 120 s) |
| 401 token expirado / 400 payload inválido | Sem retry: DLQ imediata marcada como "exige ação humana" |
| 5 tentativas esgotadas | DLQ reprocessável; replay seguro quando os conectores voltam |
| Mesma chave já concluída | Duplicata ignorada, resultado reaproveitado |
| Mesma chave em processamento | Cópia em voo descartada |
| Chave que falhou antes | Liberada para reprocessar (replay seguro) |
| Timeout depois do commit | Efeito já registrado no ledger: nova escrita vira no-op |
| IA com confiança ≥ 0,85 e evidência no texto | Publica sozinha |
| IA entre 0,60 e 0,85 | Revisão humana (SLA 60 min) |
| IA < 0,60, alucinação, entidade inexistente, JSON inválido, cancelamento ou cobrança | Revisão humana prioritária (SLA 15 min) |

- **Severidade**: SEV1 (conector crítico fora) → PagerDuty + `#incidentes` + e-mail, escalona em 5 min; SEV2 (taxa de erro, credencial, heartbeat, DLQ crescendo) → `#ops-alertas` + on-call, escalona em 15 min; SEV3 (DLQ pontual, alucinação, fila de revisão) → digest diário.
- **Agrupamento**: mesmo fingerprint aberto vira contador, não mensagem nova; piora de severidade notifica a nova rota.
- **Correlação**: taxa de erro num workflow cujo conector está com circuito aberto é registrada como sintoma da causa raiz, sem novo alerta.
- **Integridade**: toda mensagem tem destino (`recebidas = concluídas + duplicatas + DLQ`), testado em todos os cenários.

## Painel

O SENTINEL (conceito visual original do projeto) ganhou um grupo **Automação · Python** alimentado pelo `resultado.json` real:

- **Simulador**: escolha o cenário, clique em **▶ Executar automação** e veja o pipeline acender etapa por etapa, os contadores subirem, o gráfico por minuto, os alertas chegando agrupados, o log JSON rolando e o circuit breaker mudando de estado.
- **Revisão humana**: limiares, calibração confiança × acerto, fila priorizada; abra o ticket, veja a evidência destacada (ou a alucinação apontada) e aprove ou corrija. As decisões ficam salvas no navegador.
- **Notificações**: roteamento por severidade, escada de escalonamento, ocorrências × notificações e linha do tempo de cada alerta.
- **Saúde interna**: health checks do próprio monitor, SLOs com error budget, métricas por conector, log da execução Python e trechos do código.

As telas originais (Command Center, Execuções, Logs, Erros, Retries & DLQ, Incidentes, SLOs, Workflows, Conectores) continuam como visão de portfólio com dados simulados no navegador. Links diretos: `#sim`, `#review`, `#alerts`, `#health`; `?autorun=1&cenario=queda_warehouse#sim` já abre rodando.

## Qualidade e confiabilidade

- **41 testes** (pytest): backoff, teto e Retry-After; abertura, sonda e reabertura do circuito; ciclo de vida da chave de idempotência e ledger; gate de IA (limiar, alucinação, entidade, JSON, sensibilidade); roteamento, agrupamento e escalonamento; API; e testes ponta a ponta nos 5 cenários (zero efeito duplicado, toda mensagem com destino, circuito abre e fecha, token expirado sem retry, heartbeat, gate barrando erros).
- **CI** em todo push e PR (Python 3.10 e 3.12, `ruff` + `pytest`); a execução agendada só roda o motor se os testes passarem.
- **Validação de entrada**: campos obrigatórios por workflow; payload fora do contrato vai para a DLQ com motivo.
- **Reprodutibilidade**: seed fixa na carga e RNG derivado de `job + tentativa + conector`; mesma entrada, mesmo resultado.
- **Sem credenciais no código**: tudo por variável de ambiente; sem segredo, os canais ficam em modo simulado e o job não quebra.
- **Logs sem dados sensíveis**: texto do cliente, id do cliente, cartão e tokens nunca vão para o log (testado).

## Estrutura do repositório

```
├── src/
│   ├── gerar_dados.py        # carga fictícia (seed 42) + perfis de falha dos 5 cenários
│   ├── sentinel.py           # motor: simulação por eventos, payload, publicação do painel
│   ├── resiliencia.py        # PoliticaRetry · CircuitBreaker · DeadLetterQueue
│   ├── idempotencia.py       # StoreIdempotencia · LedgerEfeitos
│   ├── conectores.py         # conectores simulados com modelo de falhas determinístico
│   ├── ia_confiabilidade.py  # ModeloSimulado · GateConfianca · calibração
│   ├── alertas.py            # Notificador: rotas, dedupe, escalonamento, recuperação
│   ├── observabilidade.py    # LogEstruturado · Metricas · SLOs · Execucao
│   └── api/main.py           # FastAPI: /health /metrics /eventos /revisao
├── tests/                    # 41 testes (unidade + ponta a ponta + API)
├── data/                     # cenarios.json + cenarios/<id>.jsonl (fictícios)
├── docs/                     # GitHub Pages: index.html · resultado.json · demo.gif · architecture.md
├── schema/                   # JSON Schema do log estruturado
├── output/                   # gerado em runtime (no .gitignore): logs_<cenario>.jsonl, execucao.log
├── .github/workflows/        # testes.yml (CI) · sentinel.yml (agendado)
├── Dockerfile · docker-compose.yml
├── requirements.txt · pyproject.toml (ruff)
└── LICENSE                   # MIT
```

## Rodando na sua máquina

```bash
git clone https://github.com/diegomichelsen/flow-observability.git
cd flow-observability
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m src.gerar_dados        # carga fictícia em data/
python -m src.sentinel           # roda os 5 cenários e atualiza docs/
pytest                           # 41 testes

# abra docs/index.html com duplo clique (o JSON vai embutido) e clique em ▶ Executar automação
```

Opções: `python -m src.sentinel --cenario queda_warehouse --sem-envio --sem-painel`.

## API

```bash
uvicorn src.api.main:app --reload          # ou: docker compose up  (porta 8004)
```

| Método | Rota | Para quê |
|---|---|---|
| GET | `/health` | Liveness + health checks internos da última execução |
| GET | `/metrics` | Métricas no formato Prometheus, por cenário e conector |
| POST | `/eventos` | Ingestão idempotente: header `Idempotency-Key` obrigatório; repetição devolve 200 com `Idempotent-Replayed: true` e a mesma resposta |
| GET | `/revisao?status=pendente` | Fila de revisão humana |
| POST | `/revisao/{id}/decisao` | `{"decisao":"aprovar"\|"corrigir","intencao":"…","revisor":"…"}` |

Documentação interativa em `http://localhost:8000/docs`.

## Configuração

| Variável | Para quê | Padrão |
|---|---|---|
| `SENTINEL_MAX_TENTATIVAS` | Tentativas por mensagem antes da DLQ | `5` |
| `SENTINEL_BACKOFF_BASE_MS` / `SENTINEL_BACKOFF_TETO_MS` | Backoff exponencial | `1000` / `60000` |
| `SENTINEL_CB_FALHAS` | Falhas seguidas que abrem o circuito | `5` |
| `SENTINEL_CB_COOLDOWN_MS` | Tempo aberto antes da sonda | `30000` |
| `SENTINEL_IA_LIMIAR_AUTO` | Confiança mínima para publicar sozinho | `0.85` |
| `SENTINEL_IA_LIMIAR_REVISAO` | Abaixo disso, revisão prioritária | `0.60` |
| `SENTINEL_TAXA_ERRO_ALERTA` | Taxa de erro em 5 min que dispara SEV2 | `0.25` |
| `SENTINEL_FILA_REVISAO_LIMITE` | Itens pendentes que disparam alerta | `10` |
| `SENTINEL_REVISORES_POR_MIN` | Capacidade simulada da equipe de revisão | `1.2` |
| `SENTINEL_INICIO` | Início da janela simulada (ISO 8601) | `2026-12-07T12:00:00+00:00` |
| `SLACK_WEBHOOK_URL` · `PAGERDUTY_ROUTING_KEY` · `SMTP_HOST` | Canais reais (vazio = simulado) | — |

Modelo em [.env.example](.env.example).

## Publicação

1. **Settings → Pages**: Source `Deploy from a branch`, branch `main`, pasta `/docs`. (Se a pasta continuar `/ (root)`, o `index.html` da raiz redireciona para `docs/`.)
2. **Settings → Actions → General → Workflow permissions**: *Read and write* (o job commita o `resultado.json`).
3. **Actions → SENTINEL → Run workflow** para a primeira execução; depois roda sozinho às 08:00 (Brasília) nos dias úteis.
4. Opcional: cadastre `SLACK_WEBHOOK_URL`, `PAGERDUTY_ROUTING_KEY` e `SMTP_HOST` em **Settings → Secrets → Actions**.

## Do demo à produção

| Hoje (demo) | Em produção |
|---|---|
| Carga fictícia em `data/` com falhas plantadas | Eventos reais via webhook/fila (SQS, Pub/Sub, RabbitMQ) |
| Simulação por eventos discretos, tempo simulado | Mesmas classes com relógio real e workers concorrentes |
| Store de idempotência em memória | PostgreSQL com `UNIQUE(chave)` + `ON CONFLICT DO NOTHING`, ou Redis `SETNX` com TTL |
| Circuit breaker por processo | Estado compartilhado (Redis) entre workers |
| DLQ em memória | Fila DLQ nativa do broker + tela de replay com permissão |
| Modelo de IA simulado por palavras-chave | LLM real com saída estruturada; o gate fica igual |
| Revisores simulados | Fila no painel/API com login, SLA e auditoria persistida |
| Slack/PagerDuty/e-mail simulados | Webhooks reais via secrets; o roteamento já está pronto |
| Logs em `output/*.jsonl` | Loki, Datadog ou ELK; `/metrics` raspado pelo Prometheus + Grafana |

## Roadmap

- [x] Retry com backoff, jitter e Retry-After
- [x] Circuit breaker com meio-aberto e cooldown progressivo
- [x] DLQ com replay seguro
- [x] Idempotência na entrada e no efeito
- [x] Gate de confiança da IA com grounding e revisão humana
- [x] Alertas por severidade com agrupamento, correlação e escalonamento
- [x] Logs estruturados, SLOs com error budget e health checks internos
- [x] Painel com simulador interativo
- [ ] Persistência em PostgreSQL (eventos, chaves, DLQ, decisões)
- [ ] Workflow n8n de notificação consumindo `/health` e `/metrics`
- [ ] Burn rate multi-janela para alertas de SLO
- [ ] Integrar os demais projetos do portfólio como produtores de eventos

## Autor

**Diego Michelsen** · automação, integrações e confiabilidade de operações
[github.com/diegomichelsen](https://github.com/diegomichelsen)
