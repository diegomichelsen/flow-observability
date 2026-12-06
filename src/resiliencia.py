"""
Primitivas de resiliência: política de retry, circuit breaker e dead-letter queue.

Tudo trabalha com tempo simulado em milissegundos (parâmetro `t`), então o comportamento
é determinístico e testável sem `sleep`. Em produção, `t` vem do relógio real.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- Retry


@dataclass(frozen=True)
class PoliticaRetry:
    """Backoff exponencial com *equal jitter* e teto. Respeita Retry-After do fornecedor."""

    max_tentativas: int = 5
    base_ms: int = 1_000
    fator: float = 2.0
    teto_ms: int = 60_000

    def atraso_ms(self, tentativa: int, rng: random.Random, retry_after_ms: int = 0, espera_minima_ms: int = 0) -> int:
        """Atraso antes da tentativa `tentativa + 1` (tentativa começa em 1)."""
        exp = min(self.teto_ms, self.base_ms * self.fator ** (tentativa - 1))
        atraso = exp / 2 + rng.uniform(0, exp / 2)  # metade fixa + metade aleatória: evita rajadas sincronizadas
        return int(max(atraso, retry_after_ms, espera_minima_ms))

    def pode_tentar_de_novo(self, tentativa: int) -> bool:
        return tentativa < self.max_tentativas


# ------------------------------------------------------------------ Circuit breaker

FECHADO, ABERTO, MEIO_ABERTO = "fechado", "aberto", "meio_aberto"


@dataclass
class CircuitBreaker:
    """
    Fechado → (N falhas seguidas ou taxa de falha alta) → Aberto → (cooldown) → Meio-aberto
    → 1 chamada de teste → sucesso fecha / falha reabre com cooldown dobrado (até o teto).
    """

    nome: str
    limite_falhas_seguidas: int = 5
    janela: int = 10
    taxa_abertura: float = 0.5
    cooldown_ms: int = 30_000
    cooldown_teto_ms: int = 120_000
    estado: str = FECHADO
    aberto_ate: float = 0.0
    falhas_seguidas: int = 0
    _cooldown_atual: int = 0
    _ultimas: list = field(default_factory=list)
    _sonda_em_voo: bool = False
    transicoes: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self._cooldown_atual = self.cooldown_ms

    def _mudar(self, t: float, novo: str, motivo: str) -> None:
        if novo != self.estado:
            self.estado = novo
            self.transicoes.append({"t": round(t), "estado": novo, "motivo": motivo})

    def permite(self, t: float) -> bool:
        if self.estado == ABERTO and t >= self.aberto_ate:
            self._mudar(t, MEIO_ABERTO, "cooldown expirou: liberando 1 chamada de teste")
            self._sonda_em_voo = False
        if self.estado == FECHADO:
            return True
        if self.estado == MEIO_ABERTO and not self._sonda_em_voo:
            self._sonda_em_voo = True
            return True
        return False

    def espera_ms(self, t: float) -> int:
        return max(0, int(self.aberto_ate - t)) if self.estado == ABERTO else 1_000

    def sucesso(self, t: float) -> None:
        self._registrar(True)
        self.falhas_seguidas = 0
        if self.estado == MEIO_ABERTO:
            self._cooldown_atual = self.cooldown_ms
            self._ultimas.clear()
            self._mudar(t, FECHADO, "chamada de teste OK: conector recuperado")

    def falha(self, t: float) -> None:
        self._registrar(False)
        self.falhas_seguidas += 1
        if self.estado == MEIO_ABERTO:
            self._cooldown_atual = min(self.cooldown_teto_ms, self._cooldown_atual * 2)
            self._abrir(t, f"chamada de teste falhou: novo cooldown de {self._cooldown_atual // 1000}s")
            return
        taxa = self._ultimas.count(False) / len(self._ultimas)
        if self.estado == FECHADO and (
            self.falhas_seguidas >= self.limite_falhas_seguidas
            or (len(self._ultimas) >= self.janela and taxa >= self.taxa_abertura)
        ):
            self._abrir(t, f"{self.falhas_seguidas} falhas seguidas · taxa {taxa:.0%} nas últimas {len(self._ultimas)}")

    def _abrir(self, t: float, motivo: str) -> None:
        self.aberto_ate = t + self._cooldown_atual
        self._sonda_em_voo = False
        self._mudar(t, ABERTO, motivo)

    def _registrar(self, ok: bool) -> None:
        self._ultimas.append(ok)
        del self._ultimas[: -self.janela]


# ------------------------------------------------------------------ Dead-letter queue


@dataclass
class DeadLetterQueue:
    """Guarda o que não pôde ser processado, com motivo, para análise e replay seguro."""

    itens: dict = field(default_factory=dict)

    def enviar(self, job: dict, t: float, motivo: str, erro: str, tentativas: int, retryable: bool) -> dict:
        item = {
            "job": job["id"], "workflow": job["workflow"], "chave": job["chave_idempotencia"],
            "t": round(t), "motivo": motivo, "erro": erro, "tentativas": tentativas,
            "retryable": retryable, "status": "pendente",
        }
        self.itens[job["id"]] = item
        return item

    def pendentes(self, apenas_reprocessaveis: bool = False) -> list[dict]:
        return [i for i in self.itens.values() if i["status"] == "pendente" and (i["retryable"] or not apenas_reprocessaveis)]

    def marcar(self, job_id: str, status: str) -> None:
        self.itens[job_id]["status"] = status
