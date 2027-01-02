# Regras e resultados

[← Voltar ao README](../README.md)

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

## Resultados completos da demonstração

Execução de referência local (`python -m src.sentinel`, seed 42). O workflow agendado atualiza `docs/resultado.json` a cada dia útil.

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
