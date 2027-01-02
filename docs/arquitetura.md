# Arquitetura

[← Voltar ao README](../README.md)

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

## Visão geral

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

Detalhes e decisões técnicas em [docs/architecture.md](architecture.md).

## Painel

O SENTINEL (conceito visual original do projeto) ganhou um grupo **Automação · Python** alimentado pelo `resultado.json` real:

- **Simulador**: escolha o cenário, clique em **▶ Executar automação** e veja o pipeline acender etapa por etapa, os contadores subirem, o gráfico por minuto, os alertas chegando agrupados, o log JSON rolando e o circuit breaker mudando de estado.
- **Revisão humana**: limiares, calibração confiança × acerto, fila priorizada; abra o ticket, veja a evidência destacada (ou a alucinação apontada) e aprove ou corrija. As decisões ficam salvas no navegador.
- **Notificações**: roteamento por severidade, escada de escalonamento, ocorrências × notificações e linha do tempo de cada alerta.
- **Saúde interna**: health checks do próprio monitor, SLOs com error budget, métricas por conector, log da execução Python e trechos do código.

As telas originais (Command Center, Execuções, Logs, Erros, Retries & DLQ, Incidentes, SLOs, Workflows, Conectores) continuam como visão de portfólio com dados simulados no navegador. Links diretos: `#sim`, `#review`, `#alerts`, `#health`; `?autorun=1&cenario=queda_warehouse#sim` já abre rodando.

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
├── tests/                    # 44 testes (unidade + ponta a ponta + API)
├── data/                     # cenarios.json + cenarios/<id>.jsonl (fictícios)
├── docs/                     # GitHub Pages: index.html · resultado.json · demo.gif · architecture.md
├── schema/                   # JSON Schema do log estruturado
├── output/                   # gerado em runtime (no .gitignore): logs_<cenario>.jsonl, execucao.log
├── .github/workflows/        # testes.yml (CI) · sentinel.yml (agendado) · release.yml (versão nova)
├── Dockerfile · docker-compose.yml
├── requirements.txt · pyproject.toml (ruff)
└── LICENSE                   # MIT
```

## Qualidade e confiabilidade

- **44 testes** (pytest): backoff, teto e Retry-After; abertura, sonda e reabertura do circuito; ciclo de vida da chave de idempotência e ledger; gate de IA (limiar, alucinação, entidade, JSON, sensibilidade); roteamento, agrupamento e escalonamento; API; e testes ponta a ponta nos 5 cenários (zero efeito duplicado, toda mensagem com destino, circuito abre e fecha, token expirado sem retry, heartbeat, gate barrando erros).
- **CI** em todo push e PR (Python 3.11 e 3.12, `ruff` + `pytest`); a execução agendada só roda o motor se os testes passarem.
- **Validação de entrada**: campos obrigatórios por workflow; payload fora do contrato vai para a DLQ com motivo.
- **Reprodutibilidade**: seed fixa na carga e RNG derivado de `job + tentativa + conector`; mesma entrada, mesmo resultado.
- **Sem credenciais no código**: tudo por variável de ambiente; sem segredo, os canais ficam em modo simulado e o job não quebra.
- **Logs sem dados sensíveis**: texto do cliente, id do cliente, cartão e tokens nunca vão para o log (testado).
