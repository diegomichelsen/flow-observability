# data/

Carga **100% fictícia** gerada por `python -m src.gerar_dados` (seed 42, reprodutível).

| Arquivo | Conteúdo |
|---|---|
| `cenarios.json` | Workflows, conectores e o perfil de falhas de cada cenário (janelas de 429, quedas, token expirado, IA degradada) |
| `cenarios/<id>.jsonl` | Uma mensagem por linha: `id`, `workflow`, `chegada_ms`, `id_externo`, `chave_idempotencia`, `payload`, `reentrega`, `gabarito` (só para medir a IA) |

Anomalias plantadas de propósito: reentregas com a mesma chave (webhook at-least-once), payloads sem campo obrigatório, tickets ambíguos que confundem a IA e um export que para de rodar no meio do turno.

Nunca coloque dados reais de clientes aqui.
