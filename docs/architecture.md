# Arquitetura · SENTINEL

> Documento vivo. Atualize a cada decisão técnica relevante.

## 1. Objetivo

Mostrar, com código testado, como uma operação de automações detecta incidentes, trata falhas sem duplicar efeitos, controla a IA com revisão humana e avisa as pessoas certas sem ruído.

## 2. Fluxo de uma mensagem

```mermaid
sequenceDiagram
    participant F as Fonte (webhook/cron)
    participant M as Motor
    participant I as Idempotência
    participant B as Circuit breaker
    participant C as Conector
    participant G as Gate de IA
    participant L as Ledger de efeitos
    participant N as Notificador
    F->>M: mensagem + chave
    M->>M: valida schema (falhou → DLQ)
    M->>I: iniciar(chave)
    I-->>M: novo | duplicata | reprocessamento
    loop cada etapa (checkpoint)
        M->>B: permite?
        B-->>M: sim / não (fail fast)
        M->>C: chamar
        C-->>M: ok | 429 | 503 | timeout | 401
        alt falha transitória
            M->>M: retry com backoff + jitter (ou DLQ se esgotou)
        else erro de cliente
            M->>M: DLQ sem retry
        end
    end
    M->>G: avaliar saída da IA
    G-->>M: automático | revisão humana
    M->>L: aplicar(chave, ação) — no-op se já aplicado
    M->>N: sinais (taxa de erro, circuito, heartbeat, DLQ, fila)
    N-->>N: rota por severidade · agrupa · correlaciona · escalona
```

## 3. Componentes

| Componente | Responsabilidade |
|---|---|
| `Motor` (`src/sentinel.py`) | Simulação por eventos discretos: chegadas, tentativas e um tick por minuto para detectores e escalonamento |
| `PoliticaRetry` | Backoff exponencial com equal jitter, teto e Retry-After |
| `CircuitBreaker` | Fechado/aberto/meio-aberto por conector; 429, 401 e 400 não contam como queda |
| `DeadLetterQueue` | Motivo, erro, tentativas, reprocessável ou não |
| `StoreIdempotencia` / `LedgerEfeitos` | Dedupe na entrada e na saída |
| `GateConfianca` | Contrato, grounding, entidades, limiares, sensibilidade |
| `Notificador` | Rotas por severidade, fingerprint, escalonamento, recuperação |
| `LogEstruturado` / `Metricas` | JSON lines sem dados sensíveis, percentis, SLOs |
| API FastAPI | `/health`, `/metrics`, `/eventos`, `/revisao` |
| Painel | `docs/index.html`, lê `resultado.json` (fetch) ou o JSON embutido |

## 4. Decisões técnicas

| Data | Decisão | Motivo |
|---|---|---|
| 2026-12-06 | Simulação por eventos discretos em vez de `sleep` | Cenários de 45 min rodam em milissegundos, determinísticos e testáveis |
| 2026-12-06 | RNG derivado de `job + tentativa + conector` | Mesmo resultado a cada execução, independente da ordem |
| 2026-12-06 | 429 não abre o circuito | Throttling pede desaceleração (Retry-After), não indica conector fora do ar |
| 2026-12-06 | Checkpoint por etapa no retry | Não repete chamada cara ao LLM quando só a escrita falhou |
| 2026-12-06 | Ledger de efeitos além da chave de entrada | Timeout depois do commit é o caso clássico de duplicidade; a chave de entrada sozinha não resolve |
| 2026-12-06 | Grounding obrigatório para publicar | Confiança alta não detecta alucinação; a evidência precisa existir no texto |
| 2026-12-06 | Taxa de erro correlacionada a circuito aberto não gera alerta novo | Uma causa raiz, um alerta |
| 2026-12-06 | Motor só com biblioteca padrão | Roda em qualquer lugar; FastAPI só na camada de API |

## 5. Pendências e riscos

- Estado (chaves, circuito, DLQ) em memória: em produção precisa de armazenamento compartilhado.
- O modelo de IA é simulado; o gate foi desenhado para receber a saída estruturada de um LLM real sem mudanças.
- As telas originais do painel ainda usam dados gerados no navegador; o grupo "Automação · Python" usa o resultado real.
