# Operação: instalar, configurar e publicar

[← Voltar ao README](../README.md)

## Rodando na sua máquina

```bash
git clone https://github.com/diegomichelsen/flow-observability.git
cd flow-observability
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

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

Modelo em [.env.example](../.env.example).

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
