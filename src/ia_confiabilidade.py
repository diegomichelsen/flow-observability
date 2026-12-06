"""
Confiabilidade da IA: o modelo sugere, o gate decide se pode publicar sozinho.

`ModeloSimulado` imita um LLM classificando tickets (sem chave de API, determinístico).
`GateConfianca` valida a saída antes de qualquer efeito:
  1. JSON válido e no schema (intenção conhecida, confiança entre 0 e 1, evidência presente)
  2. Grounding: a evidência citada precisa existir no texto de origem (senão é alucinação)
  3. Entidades: números de pedido/cartão citados precisam aparecer no texto
  4. Limiares: >= auto → publica; entre revisão e auto → fila humana; abaixo → fila prioritária
Confiança alta não basta: alucinação com 0,95 de confiança também vai para revisão.
"""
from __future__ import annotations

import json
import random
import re
import unicodedata
from dataclasses import dataclass, field

INTENCOES = ["cancelamento", "cobranca_indevida", "entrega_atrasada", "duvida_produto", "reclamacao_atendimento"]
SENSIVEIS = {"cancelamento", "cobranca_indevida"}

PALAVRAS = {
    "cancelamento": ["cancelar", "encerrar", "cancele", "nao quero renovar"],
    "cobranca_indevida": ["cobrad", "cobranca", "fatura", "r$", "reembolso"],
    "entrega_atrasada": ["pedido", "rastreio", "chegou", "chegar", "centro de distribuicao"],
    "duvida_produto": ["inclui", "diferenca", "da para", "duvida", "qual a"],
    "reclamacao_atendimento": ["atendente", "esperando", "ninguem", "protocolo", "sem resolver"],
}


def normalizar(txt: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento.lower()).strip()


class ModeloSimulado:
    """Classificador por palavras-chave com ruído controlado. Substitua por uma chamada real ao LLM."""

    versao = "classificador-sim-1.3"

    def classificar(self, texto: str, rng: random.Random, taxa_alucinacao: float = 0.0, desvio_confianca: float = 0.0) -> str:
        t = normalizar(texto)
        pontos = {i: sum(p in t for p in ps) for i, ps in PALAVRAS.items()}
        ordem = sorted(pontos, key=lambda i: (-pontos[i], rng.random()))
        top, segundo = ordem[0], ordem[1]
        if pontos[top] == 0:
            conf = rng.uniform(0.35, 0.6)
        elif pontos[segundo] == 0:
            conf = rng.uniform(0.86, 0.99)
        elif pontos[top] > pontos[segundo]:
            conf = rng.uniform(0.62, 0.9)
        else:
            conf = rng.uniform(0.45, 0.78)
            if rng.random() < 0.5:
                top = segundo  # empate: às vezes escolhe a intenção errada
        conf = min(0.99, max(0.05, conf + desvio_confianca))
        frase = next((f for f in re.split(r"(?<=[.?!])\s+", texto) if f), texto)
        evidencia = frase[:90]
        if rng.random() < taxa_alucinacao:
            # Alucinação clássica: cita um fato que não está no ticket, com confiança alta.
            evidencia = rng.choice([
                "cliente informa que o pedido PED-000913 foi entregue avariado",
                "cliente pede estorno de R$ 1.250,00 referente a março",
                "cliente menciona que o contrato CT-00001 foi rescindido pelo jurídico",
            ])
            conf = rng.uniform(0.88, 0.97)
        return json.dumps({"intencao": top, "confianca": round(conf, 3), "evidencia": evidencia}, ensure_ascii=False)


@dataclass(frozen=True)
class LimiaresIA:
    auto: float = 0.85
    revisao: float = 0.60
    sla_alta_min: int = 15
    sla_normal_min: int = 60


@dataclass
class Avaliacao:
    decisao: str  # "automatico" | "revisao_humana"
    intencao: str | None
    confianca: float | None
    motivos: list = field(default_factory=list)
    prioridade: str = "normal"
    evidencia: str | None = None

    def como_dict(self) -> dict:
        return {"decisao": self.decisao, "intencao": self.intencao, "confianca": self.confianca,
                "motivos": self.motivos, "prioridade": self.prioridade, "evidencia": self.evidencia}


class GateConfianca:
    def __init__(self, limiares: LimiaresIA | None = None) -> None:
        self.l = limiares or LimiaresIA()

    def avaliar(self, texto: str, saida_bruta: str) -> Avaliacao:
        try:
            s = json.loads(saida_bruta)
        except (json.JSONDecodeError, TypeError):
            return Avaliacao("revisao_humana", None, None, ["json_invalido"], "alta")

        motivos: list[str] = []
        intencao, conf, evid = s.get("intencao"), s.get("confianca"), s.get("evidencia")
        if intencao not in INTENCOES:
            motivos.append("intencao_fora_do_schema")
        if not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
            motivos.append("confianca_invalida")
            conf = None
        if not isinstance(evid, str) or not evid.strip():
            motivos.append("sem_evidencia")
        else:
            if normalizar(evid) not in normalizar(texto):
                motivos.append("alucinacao_evidencia")
            ids = re.findall(r"[A-Z]{2,4}-\d{3,}|R\$ ?[\d.,]+", evid)
            if any(i not in texto for i in ids):
                motivos.append("entidade_inexistente")

        if conf is not None and conf < self.l.revisao:
            motivos.append("confianca_muito_baixa")
        elif conf is not None and conf < self.l.auto:
            motivos.append("confianca_baixa")

        if not motivos:
            return Avaliacao("automatico", intencao, conf, [], "normal", evid)
        alta = any(m in motivos for m in ("alucinacao_evidencia", "entidade_inexistente", "confianca_muito_baixa", "json_invalido")) \
            or intencao in SENSIVEIS
        return Avaliacao("revisao_humana", intencao, conf, motivos, "alta" if alta else "normal", evid)


def calibracao(itens: list[dict]) -> list[dict]:
    """Acurácia real por faixa de confiança: mostra se o modelo 'sabe quando não sabe'."""
    faixas = [(0.0, 0.6), (0.6, 0.75), (0.75, 0.85), (0.85, 0.95), (0.95, 1.01)]
    out = []
    for lo, hi in faixas:
        sel = [i for i in itens if i.get("confianca") is not None and lo <= i["confianca"] < hi]
        acertos = sum(i["intencao"] == i["gabarito"] for i in sel)
        out.append({"faixa": f"{lo:.2f}–{min(hi, 1):.2f}", "n": len(sel), "acuracia": round(acertos / len(sel), 3) if sel else None})
    return out
