"""
Notificações inteligentes: roteamento por severidade, deduplicação/agrupamento e escalonamento.

- Fingerprint (ex.: "circuito:pg") identifica o problema, não a ocorrência.
- Mesmo fingerprint ainda aberto → só incrementa `ocorrencias` (ninguém recebe 40 mensagens
  iguais). Se a severidade piora, a nova rota é avisada.
- SEV1/SEV2 sem reconhecimento no prazo → escalonam para o próximo nível.
- Condição normalizada → alerta resolvido e aviso de recuperação no mesmo canal.
- Canais são simulados (sem credenciais); em produção viram Slack/PagerDuty/e-mail via secrets.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

ROTAS = {
    1: {"nome": "SEV1 · crítico", "canais": ["pagerduty", "slack:#incidentes", "email:gestao"], "escalona_min": 5},
    2: {"nome": "SEV2 · alto", "canais": ["slack:#ops-alertas", "email:on-call"], "escalona_min": 15},
    3: {"nome": "SEV3 · aviso", "canais": ["digest:diario"], "escalona_min": None},
}
ESCADA = ["on-call primário (Diego M.)", "on-call secundário (Camila R.)", "gestor de plataforma (Thiago B.)"]


@dataclass
class Alerta:
    id: str
    fingerprint: str
    sev: int
    titulo: str
    detalhe: str
    aberto_em: float
    ultimo_em: float
    ocorrencias: int = 1
    status: str = "aberto"  # aberto | reconhecido | resolvido
    nivel: int = 0
    reconhecido_em: float | None = None
    resolvido_em: float | None = None
    ack_previsto: float | None = None
    linha: list = field(default_factory=list)

    def como_dict(self) -> dict:
        d = {k: (round(v) if isinstance(v, float) else v) for k, v in self.__dict__.items() if k != "ack_previsto"}
        d["rota"] = ROTAS[self.sev]["nome"]
        d["canais"] = ROTAS[self.sev]["canais"]
        d["responsavel"] = ESCADA[self.nivel]
        return d


class Notificador:
    def __init__(self, rng: random.Random, janela_dedupe_min: int = 15) -> None:
        self.rng = rng
        self.janela_ms = janela_dedupe_min * 60_000
        self.alertas: dict[str, Alerta] = {}
        self.ativos: dict[str, str] = {}  # fingerprint -> id do alerta aberto
        self.envios: list[dict] = []
        self.suprimidas = 0
        self._seq = 0

    # ---------------------------------------------------------------- envio
    def _enviar(self, t: float, alerta: Alerta, tipo: str, canais: list[str] | None = None) -> None:
        for canal in canais or ROTAS[alerta.sev]["canais"]:
            self.envios.append({"t": round(t), "alerta": alerta.id, "sev": alerta.sev, "canal": canal, "tipo": tipo,
                                "titulo": alerta.titulo, "status": "simulado"})
        alerta.linha.append({"t": round(t), "evento": tipo, "canais": canais or ROTAS[alerta.sev]["canais"]})

    # ---------------------------------------------------------------- API
    def disparar(self, t: float, fingerprint: str, sev: int, titulo: str, detalhe: str) -> tuple[Alerta, bool]:
        """Retorna (alerta, notificou_agora). Duplicatas na janela só incrementam a contagem."""
        aid = self.ativos.get(fingerprint)
        if aid:
            a = self.alertas[aid]
            if t - a.aberto_em <= self.janela_ms or a.status != "resolvido":
                a.ocorrencias += 1
                a.ultimo_em = t
                a.detalhe = detalhe
                self.suprimidas += 1
                if sev < a.sev:  # piorou: promove a severidade e notifica a nova rota
                    a.sev = sev
                    self._enviar(t, a, "severidade_elevada")
                return a, False
        self._seq += 1
        a = Alerta(f"ALR-{self._seq:03d}", fingerprint, sev, titulo, detalhe, t, t)
        if ROTAS[sev]["escalona_min"]:
            # Tempo até alguém reconhecer (simulado). Às vezes passa do prazo e escalona.
            a.ack_previsto = t + self.rng.choice([3, 4, 6, 8, 11, 14, 22]) * 60_000
        self.alertas[a.id] = a
        self.ativos[fingerprint] = a.id
        self._enviar(t, a, "disparo")
        return a, True

    def resolver(self, t: float, fingerprint: str, motivo: str) -> Alerta | None:
        aid = self.ativos.pop(fingerprint, None)
        if not aid:
            return None
        a = self.alertas[aid]
        a.status, a.resolvido_em = "resolvido", t
        a.linha.append({"t": round(t), "evento": "resolvido", "motivo": motivo})
        if a.sev <= 2:
            self._enviar(t, a, "recuperacao")
        return a

    def tick(self, t: float) -> list[Alerta]:
        """Reconhecimentos e escalonamentos. Retorna os alertas escalonados agora."""
        escalonados = []
        for a in self.alertas.values():
            if a.status != "aberto" or a.ack_previsto is None:
                continue
            prazo = ROTAS[a.sev]["escalona_min"] * 60_000
            ultimo_nivel = a.nivel == len(ESCADA) - 1
            if t >= a.ack_previsto and (a.ack_previsto <= a.aberto_em + prazo * (a.nivel + 1) or ultimo_nivel):
                a.status, a.reconhecido_em = "reconhecido", a.ack_previsto
                a.linha.append({"t": round(a.ack_previsto), "evento": "reconhecido", "por": ESCADA[a.nivel]})
            elif t >= a.aberto_em + prazo * (a.nivel + 1) and not ultimo_nivel:
                a.nivel += 1
                self._enviar(t, a, "escalonamento", [f"pagerduty:{ESCADA[a.nivel]}"])
                escalonados.append(a)
        return escalonados

    def resumo(self) -> dict:
        disparos = [e for e in self.envios if e["tipo"] == "disparo"]
        sem_dedupe = len(disparos) + self.suprimidas * 1  # cada ocorrência suprimida teria virado mensagem
        return {
            "alertas": len(self.alertas),
            "notificacoes_enviadas": len(self.envios),
            "ocorrencias_agrupadas": self.suprimidas,
            "reducao_ruido": round(self.suprimidas / sem_dedupe, 3) if sem_dedupe else 0.0,
            "escalonamentos": sum(1 for e in self.envios if e["tipo"] == "escalonamento"),
            "por_sev": {s: sum(1 for a in self.alertas.values() if a.sev == s) for s in (1, 2, 3)},
        }
