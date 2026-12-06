"""
Idempotência em duas camadas:

1. `StoreIdempotencia`: na entrada. Mesma chave já concluída → devolve o resultado guardado
   (duplicata ignorada); mesma chave em processamento → descarta a cópia em voo; chave que
   falhou → permite reprocessar (replay seguro).
2. `LedgerEfeitos`: na saída. Toda escrita externa leva a chave; se o efeito já foi aplicado
   (ex.: timeout depois do commit), a nova tentativa vira no-op em vez de duplicar.

Em produção: tabela com UNIQUE(chave) + INSERT ... ON CONFLICT DO NOTHING, ou Redis SETNX com TTL.
"""
from __future__ import annotations

from dataclasses import dataclass, field

NOVO, DUP_CONCLUIDA, DUP_EM_VOO, REPROCESSAMENTO = "novo", "duplicata_concluida", "duplicata_em_voo", "reprocessamento"


@dataclass
class StoreIdempotencia:
    registros: dict = field(default_factory=dict)
    contadores: dict = field(default_factory=lambda: {NOVO: 0, DUP_CONCLUIDA: 0, DUP_EM_VOO: 0, REPROCESSAMENTO: 0})

    def iniciar(self, chave: str, job_id: str, t: float) -> str:
        reg = self.registros.get(chave)
        if reg is None:
            resultado = NOVO
        elif reg["status"] == "concluido":
            resultado = DUP_CONCLUIDA
        elif reg["status"] == "em_andamento":
            resultado = DUP_EM_VOO
        else:  # "falhou": a chave é liberada para nova tentativa
            resultado = REPROCESSAMENTO
        self.contadores[resultado] += 1
        if resultado in (NOVO, REPROCESSAMENTO):
            self.registros[chave] = {"status": "em_andamento", "job": job_id, "t": round(t), "resultado": None}
        return resultado

    def concluir(self, chave: str, resultado: dict) -> None:
        self.registros[chave].update(status="concluido", resultado=resultado)

    def falhar(self, chave: str) -> None:
        if chave in self.registros:
            self.registros[chave]["status"] = "falhou"

    def resultado(self, chave: str) -> dict | None:
        return (self.registros.get(chave) or {}).get("resultado")


@dataclass
class LedgerEfeitos:
    aplicados: dict = field(default_factory=dict)
    escritas: list = field(default_factory=list)
    deduplicados: int = 0

    def aplicar(self, chave: str, acao: str, t: float) -> bool:
        """True se aplicou agora; False se o mesmo efeito já existia (no-op idempotente)."""
        k = f"{chave}:{acao}"
        if k in self.aplicados:
            self.deduplicados += 1
            return False
        self.aplicados[k] = round(t)
        self.escritas.append(k)
        return True

    def duplicados(self) -> int:
        """Sempre 0 por construção. Os testes provam isso sob reentrega e replay."""
        return len(self.escritas) - len(set(self.escritas))
