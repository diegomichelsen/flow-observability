# 🛰️ SENTINEL · Observabilidade e confiabilidade de automações

**SENTINEL: motor de confiabilidade que detecta falhas, evita duplicidade e coloca um humano no circuito quando a IA não tem certeza.**

[![SENTINEL](https://github.com/diegomichelsen/flow-observability/actions/workflows/sentinel.yml/badge.svg)](https://github.com/diegomichelsen/flow-observability/actions/workflows/sentinel.yml)
[![Testes](https://github.com/diegomichelsen/flow-observability/actions/workflows/testes.yml/badge.svg)](https://github.com/diegomichelsen/flow-observability/actions/workflows/testes.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Testes](https://img.shields.io/badge/testes-44%20passando-22D3A8)
![Licença](https://img.shields.io/badge/licen%C3%A7a-MIT-7B6EF6)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?logo=prometheus&logoColor=white)
![Humano no circuito](https://img.shields.io/badge/Humano%20no%20circuito-5A4FCF)

👉 **[Demo ao vivo](https://diegomichelsen.github.io/flow-observability/)** · [Arquitetura](docs/arquitetura.md) · [Regras e resultados](docs/regras.md) · [Operação](docs/operacao.md)

![Demonstração: Painel SENTINEL executando os cenários de falha](docs/demo.gif)

> **EN** · Reliability engine for business automations: retries with backoff and jitter, circuit breakers, dead-letter queue, idempotency, AI confidence gating and deduplicated alerts. All demo data is fictional.

## 🔎 Problema

Automação que falha em silêncio custa mais do que automação que não existe. Retry mal feito derruba o fornecedor, webhook reentregue duplica cobrança e 40 alertas iguais escondem a causa raiz.

## 💡 Solução

- **Falhas tratadas:** retry com backoff e jitter, circuit breaker e fila de mensagens com erro (DLQ).
- **Sem duplicidade:** idempotência na entrada e no efeito, mesmo com reenvio.
- **IA com limite:** só publica sozinha com confiança alta e evidência; o resto vai para revisão.
- **Alertas úteis:** agrupados por causa, roteados por severidade e com escalonamento.
- **Visibilidade:** logs estruturados, SLOs com error budget e métricas Prometheus.

## 📊 Resultados

Cinco cenários de falha simulados, com 869 mensagens:

| Indicador | Resultado |
|---|---|
| Efeitos duplicados | **0** |
| Precisão do que a IA publicou sozinha | **100%** no cenário principal |
| Notificações evitadas | **81,7%** no cenário principal |
| Testes automatizados | **44** |

Tabela completa em [docs/regras.md](docs/regras.md).

## 🏗️ Arquitetura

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

Camadas, arquivos e decisões de qualidade em [docs/arquitetura.md](docs/arquitetura.md).

## 🚀 Como rodar

```bash
git clone https://github.com/diegomichelsen/flow-observability.git
cd flow-observability
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m src.sentinel      # os 5 cenários e o painel
pytest                      # testes
```

O painel fica em `docs/index.html` e funciona offline. Para subir a API, use `docker compose up`. Configuração e publicação em [docs/operacao.md](docs/operacao.md).

## 📚 Documentação

| Documento | Conteúdo |
|---|---|
| [Arquitetura](docs/arquitetura.md) | camadas, estrutura do repositório, qualidade e confiabilidade |
| [Regras e resultados](docs/regras.md) | regras de negócio, critérios e resultados completos |
| [Operação](docs/operacao.md) | instalação, configuração, publicação e caminho até a produção |
| [Decisões técnicas](docs/architecture.md) | detalhes e decisões de projeto |
| [Contexto](docs/contexto.md) | o problema em detalhe e a visão geral (PT e EN) |
| [Segurança](SECURITY.md) | como avisar uma falha e o que protege o projeto |
| [Como contribuir](CONTRIBUTING.md) | ambiente, verificações e padrão de commits |
| [Changelog](CHANGELOG.md) | histórico de mudanças |

## 🗺️ Roadmap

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

## 👤 Licença e autor

Distribuído sob a licença [MIT](LICENSE). A carga e os conectores são simulados.

**Diego Michelsen** · [Portfólio](https://diegomichelsen.github.io/) · [LinkedIn](https://www.linkedin.com/in/diegomichelsen/)
