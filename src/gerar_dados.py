"""
Gera a carga de demonstração do SENTINEL: dados 100% fictícios e reprodutíveis (seed fixa).

Uso:
    python -m src.gerar_dados            # grava data/cenarios.json + data/cenarios/<id>.jsonl
    python -m src.gerar_dados --seed 7   # outra carga, mesmo formato

Cada cenário tem:
  - um perfil de falhas por conector (janelas de 429, quedas, token expirado, IA degradada)
  - uma carga de mensagens (jobs) de 4 workflows, com anomalias plantadas:
    reentregas duplicadas, payloads inválidos, textos ambíguos e um workflow que "silencia".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIR_DADOS = RAIZ / "data"

WORKFLOWS = {
    "case-class": {"nome": "[IA] Classificação de Cases", "etapas": [["llm", "classificar"], ["pg", "persistir_classificacao"]]},
    "sync-alpha": {"nome": "[ALPHA] Sync Download Base", "etapas": [["intercom", "buscar_conversas"], ["pg", "upsert_conversas"]]},
    "jira-sync": {"nome": "[Jira] Sync Delta", "etapas": [["jira", "buscar_issues"], ["pg", "upsert_issues"]]},
    "lake-export": {"nome": "[Dados] Export Data Lake", "etapas": [["pg", "snapshot"], ["s3", "upload_parquet"]]},
}

INTENCOES = {
    "cancelamento": [
        "Quero cancelar minha assinatura do plano {plano}. Tentei pelo app e o botão não funciona.",
        "Preciso encerrar o contrato {contrato} até sexta, não quero renovar.",
        "Pode cancelar o plano {plano}? Já mandei e-mail duas vezes.",
    ],
    "cobranca_indevida": [
        "Fui cobrado duas vezes no cartão final {cartao}, valor de R$ {valor}.",
        "Apareceu uma cobrança de R$ {valor} que eu não reconheço na fatura de {mes}.",
        "Cancelei em {mes} e continuaram cobrando R$ {valor} no cartão final {cartao}.",
    ],
    "entrega_atrasada": [
        "Meu pedido {pedido} deveria ter chegado dia {dia} e até agora nada.",
        "O rastreio do pedido {pedido} está parado há 6 dias.",
        "Comprei no dia {dia} e o pedido {pedido} ainda não saiu do centro de distribuição.",
    ],
    "duvida_produto": [
        "O plano {plano} inclui suporte 24h? Quero entender antes de contratar.",
        "Qual a diferença entre o plano {plano} e o Premium?",
        "Dá para usar o plano {plano} em mais de um dispositivo?",
    ],
    "reclamacao_atendimento": [
        "Fiquei 40 minutos esperando no chat e ninguém respondeu.",
        "O atendente encerrou a conversa sem resolver meu problema.",
        "Já é o terceiro protocolo ({protocolo}) e ninguém me dá retorno.",
    ],
}
# Textos ambíguos: misturam duas intenções. A IA erra mais aqui e deve pedir revisão.
AMBIGUOS = [
    ("cobranca_indevida", "Quero cancelar o plano {plano} porque me cobraram R$ {valor} a mais no cartão final {cartao}."),
    ("entrega_atrasada", "O pedido {pedido} não chegou e o atendente encerrou a conversa sem resposta."),
    ("cancelamento", "Se o pedido {pedido} não chegar até {dia} vou cancelar tudo e pedir reembolso."),
    ("cobranca_indevida", "Tenho dúvida sobre a cobrança de R$ {valor} do plano {plano}, isso é normal?"),
]
PLANOS = ["Essencial", "Plus", "Família", "Pro", "Empresas"]
MESES = ["agosto", "setembro", "outubro", "novembro"]

CONECTORES = {
    "intercom": {"nome": "Intercom API", "latencia_ms": 420, "critico": False},
    "jira": {"nome": "Jira Cloud", "latencia_ms": 380, "critico": False},
    "llm": {"nome": "LLM Gateway", "latencia_ms": 2600, "critico": False},
    "pg": {"nome": "PostgreSQL (warehouse)", "latencia_ms": 45, "critico": True},
    "s3": {"nome": "Object Storage", "latencia_ms": 120, "critico": False},
}

# Perfis de falha. Tempos em minutos desde o início da janela simulada.
CENARIOS = [
    {
        "id": "operacao_completa",
        "titulo": "Operação completa",
        "descricao": "Um turno real: rate limit no Intercom, queda curta do warehouse, token do Jira expirado, "
                     "IA com casos ambíguos, reentregas duplicadas e o export do data lake parando de rodar.",
        "duracao_min": 45,
        "taxas_por_min": {"case-class": 2.6, "sync-alpha": 1.1, "jira-sync": 0.5},
        "heartbeat": {"lake-export": {"intervalo_min": 5, "silencia_em_min": 26}},
        "dup_rate": 0.08, "invalido_rate": 0.015, "ambiguo_rate": 0.12, "alucinacao_rate": 0.035,
        "ia_confianca_desvio": 0.0,
        "falhas": {
            "intercom": {"base": {"timeout": 0.02}, "janelas": [{"de": 6, "ate": 14, "erro": "429", "prob": 0.65, "retry_after_ms": 4000}]},
            "pg": {"base": {"timeout_pos_escrita": 0.02}, "janelas": [{"de": 30, "ate": 33.5, "erro": "503", "prob": 1.0}]},
            "jira": {"base": {}, "janelas": [{"de": 18, "ate": 45, "erro": "401", "prob": 1.0}]},
            "llm": {"base": {"timeout": 0.02, "json_invalido": 0.03}, "janelas": []},
            "s3": {"base": {"timeout": 0.01}, "janelas": []},
        },
    },
    {
        "id": "tempestade_429",
        "titulo": "Tempestade de 429",
        "descricao": "O Intercom limita as requisições por 15 minutos. Retry com backoff exponencial, jitter e "
                     "respeito ao Retry-After recuperam quase tudo sem derrubar o fornecedor.",
        "duracao_min": 30,
        "taxas_por_min": {"case-class": 1.0, "sync-alpha": 4.0, "jira-sync": 0.3},
        "heartbeat": {"lake-export": {"intervalo_min": 5, "silencia_em_min": None}},
        "dup_rate": 0.03, "invalido_rate": 0.0, "ambiguo_rate": 0.08, "alucinacao_rate": 0.0,
        "ia_confianca_desvio": 0.0,
        "falhas": {
            "intercom": {"base": {}, "janelas": [{"de": 5, "ate": 20, "erro": "429", "prob": 0.75, "retry_after_ms": 6000}]},
            "pg": {"base": {}, "janelas": []}, "jira": {"base": {}, "janelas": []},
            "llm": {"base": {"timeout": 0.01}, "janelas": []}, "s3": {"base": {}, "janelas": []},
        },
    },
    {
        "id": "queda_warehouse",
        "titulo": "Queda do warehouse",
        "descricao": "O PostgreSQL fica fora do ar por 6 minutos. O circuit breaker abre, as chamadas falham rápido, "
                     "o half-open testa a volta e a DLQ é reprocessada com segurança no final.",
        "duracao_min": 30,
        "taxas_por_min": {"case-class": 2.0, "sync-alpha": 1.5, "jira-sync": 0.6},
        "heartbeat": {"lake-export": {"intervalo_min": 5, "silencia_em_min": None}},
        "dup_rate": 0.04, "invalido_rate": 0.0, "ambiguo_rate": 0.08, "alucinacao_rate": 0.0,
        "ia_confianca_desvio": 0.0,
        "falhas": {
            "intercom": {"base": {}, "janelas": []},
            "pg": {"base": {}, "janelas": [{"de": 10, "ate": 16, "erro": "503", "prob": 1.0}]},
            "jira": {"base": {}, "janelas": []}, "llm": {"base": {}, "janelas": []}, "s3": {"base": {}, "janelas": []},
        },
    },
    {
        "id": "ia_baixa_confianca",
        "titulo": "IA com baixa confiança",
        "descricao": "O modelo degrada: confiança cai, aparecem alucinações e JSON inválido. O gate de confiança "
                     "segura tudo que é duvidoso na fila de revisão humana em vez de publicar errado.",
        "duracao_min": 30,
        "taxas_por_min": {"case-class": 4.0, "sync-alpha": 0.5, "jira-sync": 0.2},
        "heartbeat": {"lake-export": {"intervalo_min": 5, "silencia_em_min": None}},
        "dup_rate": 0.03, "invalido_rate": 0.0, "ambiguo_rate": 0.25, "alucinacao_rate": 0.10,
        "ia_confianca_desvio": -0.07,
        "falhas": {
            "intercom": {"base": {}, "janelas": []}, "pg": {"base": {}, "janelas": []},
            "jira": {"base": {}, "janelas": []}, "s3": {"base": {}, "janelas": []},
            "llm": {"base": {"json_invalido": 0.06, "timeout": 0.03}, "janelas": [{"de": 8, "ate": 18, "erro": "timeout", "prob": 0.25}]},
        },
    },
    {
        "id": "duplicatas_replay",
        "titulo": "Duplicatas e replay",
        "descricao": "Webhooks reentregues, timeouts depois do commit e replay manual da DLQ. A chave de "
                     "idempotência garante zero efeito duplicado mesmo com 30% de reenvio.",
        "duracao_min": 30,
        "taxas_por_min": {"case-class": 1.5, "sync-alpha": 2.0, "jira-sync": 0.5},
        "heartbeat": {"lake-export": {"intervalo_min": 5, "silencia_em_min": None}},
        "dup_rate": 0.30, "invalido_rate": 0.02, "ambiguo_rate": 0.08, "alucinacao_rate": 0.0,
        "ia_confianca_desvio": 0.0,
        "falhas": {
            "intercom": {"base": {"timeout": 0.03}, "janelas": []},
            "pg": {"base": {"timeout_pos_escrita": 0.12}, "janelas": [{"de": 12, "ate": 14, "erro": "503", "prob": 1.0}]},
            "jira": {"base": {}, "janelas": []}, "llm": {"base": {}, "janelas": []}, "s3": {"base": {}, "janelas": []},
        },
    },
]


def chave_idempotencia(workflow: str, id_externo: str, payload: dict) -> str:
    """Mesma origem + mesmo conteúdo = mesma chave (reentrega de webhook não vira trabalho novo)."""
    corpo = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return "idk_" + hashlib.sha256(f"{workflow}|{id_externo}|{corpo}".encode()).hexdigest()[:16]


def _texto(rng: random.Random, modelo: str) -> tuple[str, dict]:
    campos = {
        "plano": rng.choice(PLANOS), "contrato": f"CT-{rng.randint(10000, 99999)}",
        "cartao": f"{rng.randint(1000, 9999)}", "valor": f"{rng.randint(19, 489)},{rng.randint(0, 99):02d}",
        "mes": rng.choice(MESES), "pedido": f"PED-{rng.randint(100000, 999999)}",
        "dia": f"{rng.randint(1, 28):02d}/11", "protocolo": f"{rng.randint(2026000000, 2026999999)}",
    }
    return modelo.format(**campos), campos


def gerar_cenario(cfg: dict, seed: int) -> list[dict]:
    rng = random.Random(f"{seed}:{cfg['id']}")
    jobs: list[dict] = []
    dur_ms = cfg["duracao_min"] * 60_000
    seq = 0

    def novo(workflow: str, t: float, payload: dict, id_externo: str, gabarito: str | None = None) -> dict:
        nonlocal seq
        seq += 1
        job = {
            "id": f"msg_{seq:04d}", "workflow": workflow, "chegada_ms": round(t), "id_externo": id_externo,
            "chave_idempotencia": chave_idempotencia(workflow, id_externo, payload),
            "payload": payload, "reentrega": False,
        }
        if gabarito:
            job["gabarito"] = gabarito
        return job

    for wf, taxa in cfg["taxas_por_min"].items():
        t = rng.expovariate(taxa) * 60_000
        while t < dur_ms:
            if wf == "case-class":
                ambiguo = rng.random() < cfg["ambiguo_rate"]
                if ambiguo:
                    gabarito, modelo = rng.choice(AMBIGUOS)
                else:
                    gabarito = rng.choice(list(INTENCOES))
                    modelo = rng.choice(INTENCOES[gabarito])
                texto, _ = _texto(rng, modelo)
                payload = {"ticket": f"CS-{rng.randint(40000, 99999)}", "cliente": f"cli_{rng.randint(1000, 9999)}",
                           "canal": rng.choice(["chat", "email", "whatsapp"]), "texto": texto}
                job = novo(wf, t, payload, payload["ticket"], gabarito)
            elif wf == "sync-alpha":
                payload = {"workspace": "alpha", "cursor": f"cur_{rng.randint(10**7, 10**8 - 1)}", "conversas": rng.randint(20, 400)}
                job = novo(wf, t, payload, payload["cursor"])
            else:
                payload = {"projeto": rng.choice(["OPS", "CS", "PLAT"]), "desde": f"T-{rng.randint(10, 60)}m", "issues": rng.randint(1, 60)}
                job = novo(wf, t, payload, f"{payload['projeto']}:{payload['desde']}:{seq}")
            if rng.random() < cfg["invalido_rate"]:
                chave = next(iter(job["payload"]))
                job["payload"].pop(chave)  # campo obrigatório faltando: mensagem "venenosa"
                job["invalido"] = True
            jobs.append(job)
            t += rng.expovariate(taxa) * 60_000

    for wf, hb in cfg.get("heartbeat", {}).items():
        fim = hb["silencia_em_min"] * 60_000 if hb["silencia_em_min"] else dur_ms
        t = 60_000.0
        while t < fim:
            payload = {"particao": f"dt=2026-12-07/h={int(t // 3_600_000):02d}/m={int(t % 3_600_000 // 60_000):02d}", "linhas": rng.randint(5_000, 90_000)}
            jobs.append(novo(wf, t, payload, payload["particao"]))
            t += hb["intervalo_min"] * 60_000

    # Reentregas: mesmo id externo + mesmo payload, chegando de 2 s a 6 min depois (webhook at-least-once).
    originais = [j for j in jobs if not j.get("invalido") and j["workflow"] != "lake-export"]
    for j in rng.sample(originais, k=int(len(originais) * cfg["dup_rate"])):
        dup = json.loads(json.dumps(j))
        seq += 1
        dup["id"] = f"msg_{seq:04d}"
        dup["chegada_ms"] = min(dur_ms - 1, j["chegada_ms"] + rng.choice([2_000, 15_000, 90_000, 360_000]))
        dup["reentrega"] = True
        jobs.append(dup)

    jobs.sort(key=lambda x: (x["chegada_ms"], x["id"]))
    return jobs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    (DIR_DADOS / "cenarios").mkdir(parents=True, exist_ok=True)
    meta = {"seed": args.seed, "workflows": WORKFLOWS, "conectores": CONECTORES, "cenarios": CENARIOS}
    (DIR_DADOS / "cenarios.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for cfg in CENARIOS:
        jobs = gerar_cenario(cfg, args.seed)
        linhas = "\n".join(json.dumps(j, ensure_ascii=False) for j in jobs) + "\n"
        (DIR_DADOS / "cenarios" / f"{cfg['id']}.jsonl").write_text(linhas, encoding="utf-8")
        print(f"{cfg['id']:<20} {len(jobs):>4} mensagens · {sum(j['reentrega'] for j in jobs):>3} reentregas · "
              f"{sum(bool(j.get('invalido')) for j in jobs):>2} inválidas")


if __name__ == "__main__":
    main()
