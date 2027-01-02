# Contexto do projeto

[← Voltar ao README](../README.md)

## Visão geral

**PT-BR** · Motor de confiabilidade para automações: detecta incidentes, faz retry com backoff e jitter, abre circuit breaker, separa mensagens problemáticas numa DLQ, garante idempotência em reentregas e replays, só deixa a IA publicar sozinha quando a confiança é alta e a evidência existe, manda o resto para revisão humana e notifica falhas críticas por severidade, sem spam e com escalonamento.

**EN** · A reliability engine for business automations: detects incidents, retries with backoff and jitter, trips circuit breakers, parks poison messages in a dead-letter queue, guarantees idempotency on replays, gates AI outputs by confidence and grounding with a human review queue, and routes deduplicated alerts by severity with escalation. Structured logs, SLOs with error budgets and self health checks included. Demo data is fictional.

> **Dados 100% fictícios.** A execução em Python é real: o simulador reproduz, evento por evento, a linha do tempo que `src/sentinel.py` gravou em `docs/resultado.json`. Veja [Do demo à produção](operacao.md#do-demo-à-produção).

## O problema

Automação que falha em silêncio custa mais do que automação que não existe. Os problemas de sempre:

- **Falha invisível**: o fornecedor devolve 429, o banco cai cinco minutos, o token expira de madrugada, e alguém só percebe quando o relatório não chega.
- **Retry que piora**: tentativas imediatas e sincronizadas derrubam de vez um fornecedor que estava só lento.
- **Duplicidade**: webhook reentregue ou timeout depois do commit viram cobrança, ticket ou linha duplicada.
- **IA confiante e errada**: um modelo com 0,95 de confiança citando um pedido que não existe é publicado sem ninguém ver.
- **Alerta demais**: 40 mensagens iguais no Slack e ninguém sabe qual é a causa raiz; o crítico se perde no ruído.
- **Automação que parou**: o job que não roda não gera erro nenhum. Só silêncio.
