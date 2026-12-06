"""
Observabilidade interna: logs estruturados (JSON lines), métricas, SLOs e health checks.

- `LogEstruturado`: cada linha é um JSON com ts, nível, evento, trace_id, job, workflow,
  conector, tentativa e duração. Grep-ável, indexável (Loki/Datadog/ELK) e sem dados sensíveis.
- `Metricas`: contadores e histogramas de latência com percentis (p50/p95/p99).
- `Execucao`: eventos da execução do pipeline e tempo por etapa (padrão do portfólio).
"""
from __future__ import annotations

import json
import logging
import math
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

CAMPOS_PROIBIDOS = {"texto", "cliente", "cartao", "token", "senha"}  # nunca vão para o log


class LogEstruturado:
    def __init__(self, inicio: datetime, cenario: str) -> None:
        self.inicio, self.cenario = inicio, cenario
        self.linhas: list[dict] = []

    def registrar(self, t: float, nivel: str, evento: str, msg: str, **campos) -> dict:
        linha = {"ts": (self.inicio + timedelta(milliseconds=t)).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                 "t": round(t), "nivel": nivel, "evento": evento, "cenario": self.cenario, "msg": msg}
        linha.update({k: v for k, v in campos.items() if v is not None and k not in CAMPOS_PROIBIDOS})
        self.linhas.append(linha)
        return linha

    def gravar(self, caminho: Path) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text("\n".join(json.dumps(linha, ensure_ascii=False) for linha in self.linhas) + "\n", encoding="utf-8")


def percentil(valores: list[float], p: float) -> float | None:
    if not valores:
        return None
    v = sorted(valores)
    k = (len(v) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


class Metricas:
    def __init__(self) -> None:
        self.contadores: dict[str, int] = defaultdict(int)
        self.latencias: dict[str, list[float]] = defaultdict(list)

    def inc(self, nome: str, n: int = 1) -> None:
        self.contadores[nome] += n

    def observar(self, nome: str, valor: float) -> None:
        self.latencias[nome].append(valor)

    def resumo_latencia(self, nome: str) -> dict:
        v = self.latencias.get(nome, [])
        return {"n": len(v), "p50": percentil(v, 50), "p95": percentil(v, 95), "p99": percentil(v, 99)}


def slo(nome: str, alvo: float, atual: float | None, unidade: str, maior_melhor: bool = True, descricao: str = "") -> dict:
    """Error budget: quanto da margem de erro permitida já foi consumida (100% = estourou)."""
    if atual is None:
        return {"nome": nome, "alvo": alvo, "atual": None, "unidade": unidade, "status": "sem_dados", "budget_consumido": None, "descricao": descricao}
    if unidade == "%":
        margem = 100 - alvo
        consumo = (100 - atual) / margem if margem else 0
        ok = atual >= alvo
    else:
        consumo = atual / alvo if alvo else 0
        ok = atual >= alvo if maior_melhor else atual <= alvo
    status = "ok" if ok and consumo < 0.75 else "atencao" if ok else "violado"
    return {"nome": nome, "alvo": alvo, "atual": round(atual, 2), "unidade": unidade, "status": status,
            "budget_consumido": round(consumo * 100, 1), "descricao": descricao}


class Execucao:
    """Eventos da execução do pipeline Python (o que o painel reproduz no 'Log de execução')."""

    def __init__(self, log: logging.Logger) -> None:
        self.log = log
        self.t0 = time.perf_counter()
        self.eventos: list[dict] = []
        self.etapas: list[dict] = []
        self._etapa = "init"

    def evento(self, msg: str, nivel: str = "INFO") -> None:
        ms = round((time.perf_counter() - self.t0) * 1000)
        self.eventos.append({"ms": ms, "nivel": nivel, "etapa": self._etapa, "msg": msg})
        getattr(self.log, nivel.lower() if nivel != "OK" else "info")(f"[{self._etapa}] {msg}")

    @contextmanager
    def etapa(self, nome: str):
        anterior, self._etapa = self._etapa, nome
        t = time.perf_counter()
        try:
            yield
        finally:
            self.etapas.append({"nome": nome, "ms": round((time.perf_counter() - t) * 1000, 1)})
            self._etapa = anterior

    def duracao_ms(self) -> float:
        return round((time.perf_counter() - self.t0) * 1000, 1)


def agora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
