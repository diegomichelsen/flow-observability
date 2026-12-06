# schema/

Contratos de dados do SENTINEL em JSON Schema.

| Arquivo | O que descreve |
|---|---|
| `evento.schema.json` | Cada linha do log estruturado (`output/logs_<cenario>.jsonl`) |

As mensagens de entrada (`data/cenarios/*.jsonl`) seguem os campos obrigatórios por workflow definidos em `OBRIGATORIOS` (`src/sentinel.py`); payload fora do contrato vai direto para a DLQ.
