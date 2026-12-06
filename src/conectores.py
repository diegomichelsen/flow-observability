"""
Conectores simulados com modelo de falhas determinístico (sem rede, sem credenciais).

O perfil do cenário define a taxa-base de cada erro e janelas de incidente
(ex.: 429 entre os minutos 6 e 14). A mesma chave (job + tentativa + conector) sempre
produz o mesmo resultado, então a execução é reprodutível e os testes são estáveis.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

ERROS = {
    "429": ("RateLimitError", "HTTP 429 Too Many Requests", True),
    "503": ("ServiceUnavailable", "HTTP 503 Service Unavailable", True),
    "timeout": ("TimeoutError", "sem resposta em 30000 ms", True),
    "timeout_pos_escrita": ("TimeoutError", "timeout após o commit: resposta perdida", True),
    "json_invalido": ("SchemaParseError", "LLM retornou JSON inválido", True),
    "circuito_aberto": ("CircuitOpenError", "circuit breaker aberto: chamada bloqueada", True),
    "401": ("AuthError", "HTTP 401 Unauthorized: token expirado", False),
    "400": ("ValidationError", "payload inválido: campo obrigatório ausente", False),
}


class FalhaConector(Exception):
    def __init__(self, codigo: str, conector: str, latencia_ms: float = 0, retry_after_ms: int = 0, escrita_aplicada: bool = False):
        self.codigo, self.conector = codigo, conector
        self.tipo, self.mensagem, self.retryable = ERROS[codigo]
        self.latencia_ms, self.retry_after_ms, self.escrita_aplicada = latencia_ms, retry_after_ms, escrita_aplicada
        super().__init__(f"{self.tipo}: {self.mensagem}")


def rng_para(*partes) -> random.Random:
    semente = int(hashlib.sha256("|".join(map(str, partes)).encode()).hexdigest()[:12], 16)
    return random.Random(semente)


@dataclass
class Conector:
    id: str
    nome: str
    latencia_ms: int
    critico: bool
    perfil: dict

    def chamar(self, t: float, chave_rng: str, escreve: bool = False) -> float:
        """Retorna a latência em ms ou levanta FalhaConector."""
        rng = rng_para(chave_rng, self.id)
        lat = self.latencia_ms * rng.lognormvariate(0, 0.35)
        minuto = t / 60_000
        for j in self.perfil.get("janelas", []):
            if j["de"] <= minuto < j["ate"] and rng.random() < j["prob"]:
                codigo = j["erro"]
                lat_falha = 30_000 if codigo == "timeout" else lat * (0.3 if codigo in ("429", "401") else 1)
                if codigo == "503":
                    lat_falha = rng.uniform(80, 400)
                raise FalhaConector(codigo, self.id, lat_falha, j.get("retry_after_ms", 0))
        for codigo, prob in self.perfil.get("base", {}).items():
            if codigo == "timeout_pos_escrita" and not escreve:
                continue
            if rng.random() < prob:
                lat_falha = 30_000 if codigo.startswith("timeout") else lat
                raise FalhaConector(codigo, self.id, lat_falha, escrita_aplicada=codigo == "timeout_pos_escrita")
        return lat
