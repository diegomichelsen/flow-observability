"""
SENTINEL · API

Endpoints:
    GET  /health                  liveness + health checks internos da última execução
    GET  /metrics                 métricas no formato Prometheus (scrape do Grafana/Prometheus)
    POST /eventos                 ingestão idempotente (header Idempotency-Key obrigatório)
    GET  /revisao                 fila de revisão humana (itens que a IA não pôde publicar sozinha)
    POST /revisao/{id}/decisao    aprovar ou corrigir a sugestão da IA (fica na trilha de auditoria)

Rodar: uvicorn src.api.main:app --reload  (ou docker compose up)
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

from src.idempotencia import DUP_CONCLUIDA, DUP_EM_VOO, StoreIdempotencia
from src.sentinel import VERSAO

RESULTADO = Path(os.getenv("SENTINEL_RESULTADO", Path(__file__).resolve().parents[2] / "docs" / "resultado.json"))

app = FastAPI(title="SENTINEL API", version=VERSAO,
              description="Observabilidade e confiabilidade de automações: ingestão idempotente, métricas, saúde e revisão humana.")

_idem = StoreIdempotencia()
_respostas: dict[str, dict] = {}
_decisoes: dict[str, dict] = {}


def _resultado() -> dict | None:
    try:
        return json.loads(RESULTADO.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _principal(r: dict) -> dict:
    return r["cenarios"].get("operacao_completa") or next(iter(r["cenarios"].values()))


@app.get("/health")
def health():
    r = _resultado()
    checks = _principal(r)["saude"] if r else []
    pior = "critico" if any(c["status"] == "critico" for c in checks) else "degradado" if any(c["status"] == "degradado" for c in checks) else "ok"
    return {"status": "ok", "versao": VERSAO, "operacao": pior if r else "sem_execucao", "checks": checks}


@app.get("/metrics")
def metrics():
    r = _resultado()
    linhas = [f'sentinel_info{{versao="{VERSAO}"}} 1']
    if r:
        for cid, c in r["cenarios"].items():
            for k, v in c["kpis"].items():
                if isinstance(v, (int, float)) and v is not None:
                    linhas.append(f'sentinel_{k}{{cenario="{cid}"}} {v}')
            for con in c["conectores"]:
                linhas.append(f'sentinel_conector_falhas_total{{cenario="{cid}",conector="{con["id"]}"}} {con["falhas"]}')
    return Response("\n".join(linhas) + "\n", media_type="text/plain; version=0.0.4")


class Evento(BaseModel):
    workflow: str = Field(min_length=1)
    id_externo: str = Field(min_length=1)
    payload: dict = Field(default_factory=dict)


@app.post("/eventos", status_code=202)
def receber_evento(evento: Evento, response: Response, idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8)):
    estado = _idem.iniciar(idempotency_key, evento.id_externo, 0)
    if estado in (DUP_CONCLUIDA, DUP_EM_VOO):
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
        return _respostas[idempotency_key]
    corpo = {"status": "aceito", "chave": idempotency_key, "workflow": evento.workflow,
             "recebido_em": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _respostas[idempotency_key] = corpo
    _idem.concluir(idempotency_key, corpo)
    return corpo


@app.get("/revisao")
def fila_revisao(status: str = "pendente"):
    r = _resultado()
    itens = _principal(r)["revisao"] if r else []
    out = [{**i, **_decisoes.get(i["id"], {})} for i in itens]
    return [i for i in out if status == "todos" or i["status"] == status]


class Decisao(BaseModel):
    decisao: Literal["aprovar", "corrigir"]
    intencao: str | None = None
    revisor: str = Field(min_length=2)


@app.post("/revisao/{item_id}/decisao")
def decidir(item_id: str, d: Decisao):
    itens = {i["id"]: i for i in fila_revisao("todos")}
    if item_id not in itens:
        raise HTTPException(404, "item não encontrado")
    if d.decisao == "corrigir" and not d.intencao:
        raise HTTPException(422, "informe a intenção correta ao corrigir")
    registro = {"status": "aprovado" if d.decisao == "aprovar" else "corrigido",
                "decisao_final": itens[item_id]["sugestao"] if d.decisao == "aprovar" else d.intencao,
                "revisor": d.revisor, "decidido_em": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _decisoes[item_id] = registro
    return {"id": item_id, **registro}
