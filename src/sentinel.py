"""
SENTINEL · motor de confiabilidade de automações.

Uso:
    python -m src.gerar_dados          # carga fictícia (seed fixa)
    python -m src.sentinel             # roda os 5 cenários e publica o painel
    python -m src.sentinel --cenario queda_warehouse --sem-envio

Etapas por mensagem (simulação por eventos discretos, tempo em ms):
    1. Validação de schema           → payload inválido vai direto para a DLQ
    2. Idempotência na entrada       → duplicata concluída/em voo é descartada; falha anterior pode reprocessar
    3. Etapas do workflow            → cada chamada passa pelo circuit breaker do conector
    4. Falha                         → retry com backoff + jitter (respeita Retry-After) ou DLQ
    5. IA                            → gate de confiança decide entre publicar e fila de revisão humana
    6. Efeitos externos              → ledger idempotente: timeout pós-commit não duplica escrita
    7. Sinais                        → taxa de erro, circuito, heartbeat, fila de revisão e DLQ viram alertas
    8. Fim do turno                  → replay seguro da DLQ (só o que é reprocessável)

Arquivos gerados:
    docs/resultado.json · docs/index.html (JSON embutido) · output/logs_<cenario>.jsonl · output/execucao.log
"""
from __future__ import annotations

import argparse
import heapq
import json
import logging
import os
import platform
import re
import sys
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .alertas import ROTAS, Notificador
from .conectores import Conector, FalhaConector, rng_para
from .ia_confiabilidade import GateConfianca, LimiaresIA, ModeloSimulado, calibracao
from .idempotencia import DUP_CONCLUIDA, DUP_EM_VOO, REPROCESSAMENTO, LedgerEfeitos, StoreIdempotencia
from .observabilidade import Execucao, LogEstruturado, Metricas, agora_utc, percentil, slo
from .resiliencia import ABERTO, FECHADO, CircuitBreaker, DeadLetterQueue, PoliticaRetry

VERSAO = "2.0.0"
RAIZ = Path(__file__).resolve().parent.parent
log = logging.getLogger("sentinel")

OBRIGATORIOS = {
    "case-class": ["ticket", "cliente", "canal", "texto"],
    "sync-alpha": ["workspace", "cursor", "conversas"],
    "jira-sync": ["projeto", "desde", "issues"],
    "lake-export": ["particao", "linhas"],
}
EFEITOS = {"persistir_classificacao", "upsert_conversas", "upsert_issues", "upload_parquet"}


# =============================================================================== Config
def _env(nome: str, padrao, tipo=str):
    v = os.getenv(nome)
    return tipo(v) if v not in (None, "") else padrao


@dataclass(frozen=True)
class Config:
    """Tudo vem de variável de ambiente (12-factor). Sem credenciais, as entregas são simuladas."""

    dados: Path = field(default_factory=lambda: Path(_env("SENTINEL_DADOS", str(RAIZ / "data"))))
    saida: Path = field(default_factory=lambda: Path(_env("SENTINEL_SAIDA", str(RAIZ / "output"))))
    docs: Path = field(default_factory=lambda: Path(_env("SENTINEL_DOCS", str(RAIZ / "docs"))))
    inicio: str = field(default_factory=lambda: _env("SENTINEL_INICIO", "2026-12-07T12:00:00+00:00"))
    ambiente: str = field(default_factory=lambda: _env("SENTINEL_AMBIENTE", "demo"))
    max_tentativas: int = field(default_factory=lambda: _env("SENTINEL_MAX_TENTATIVAS", 5, int))
    backoff_base_ms: int = field(default_factory=lambda: _env("SENTINEL_BACKOFF_BASE_MS", 1_000, int))
    backoff_teto_ms: int = field(default_factory=lambda: _env("SENTINEL_BACKOFF_TETO_MS", 60_000, int))
    cb_falhas: int = field(default_factory=lambda: _env("SENTINEL_CB_FALHAS", 5, int))
    cb_cooldown_ms: int = field(default_factory=lambda: _env("SENTINEL_CB_COOLDOWN_MS", 30_000, int))
    ia_auto: float = field(default_factory=lambda: _env("SENTINEL_IA_LIMIAR_AUTO", 0.85, float))
    ia_revisao: float = field(default_factory=lambda: _env("SENTINEL_IA_LIMIAR_REVISAO", 0.60, float))
    taxa_erro_alerta: float = field(default_factory=lambda: _env("SENTINEL_TAXA_ERRO_ALERTA", 0.25, float))
    fila_revisao_limite: int = field(default_factory=lambda: _env("SENTINEL_FILA_REVISAO_LIMITE", 10, int))
    revisores_por_min: float = field(default_factory=lambda: _env("SENTINEL_REVISORES_POR_MIN", 0.6, float))
    slack_webhook: str = field(default_factory=lambda: _env("SLACK_WEBHOOK_URL", ""))
    pagerduty_key: str = field(default_factory=lambda: _env("PAGERDUTY_ROUTING_KEY", ""))
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST", ""))

    def publico(self) -> dict:
        d = {k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(self).items()
             if k not in ("slack_webhook", "pagerduty_key", "smtp_host", "dados", "saida", "docs")}
        d["entregas_reais"] = {"slack": bool(self.slack_webhook), "pagerduty": bool(self.pagerduty_key), "email": bool(self.smtp_host)}
        return d


# =============================================================================== Motor
class Motor:
    """Simulação por eventos discretos de um turno de operação."""

    def __init__(self, cenario: dict, meta: dict, cfg: Config, seed: int) -> None:
        self.c, self.meta, self.cfg, self.seed = cenario, meta, cfg, seed
        self.dur = cenario["duracao_min"] * 60_000
        self.log = LogEstruturado(datetime.fromisoformat(cfg.inicio), cenario["id"])
        self.met = Metricas()
        self.retry = PoliticaRetry(cfg.max_tentativas, cfg.backoff_base_ms, 2.0, cfg.backoff_teto_ms)
        self.conectores = {cid: Conector(cid, c["nome"], c["latencia_ms"], c["critico"], cenario["falhas"].get(cid, {}))
                           for cid, c in meta["conectores"].items()}
        self.breakers = {cid: CircuitBreaker(cid, cfg.cb_falhas, cooldown_ms=cfg.cb_cooldown_ms) for cid in self.conectores}
        self.idem, self.ledger, self.dlq = StoreIdempotencia(), LedgerEfeitos(), DeadLetterQueue()
        self.modelo, self.gate = ModeloSimulado(), GateConfianca(LimiaresIA(cfg.ia_auto, cfg.ia_revisao))
        self.notif = Notificador(rng_para(seed, cenario["id"], "notificador"))
        self.heap: list = []
        self._seq = 0
        self.pendentes = 0
        self.jobs: dict[str, dict] = {}
        self.janela: dict[str, deque] = defaultdict(deque)  # tentativas recentes por workflow (t, ok)
        self.ultimo_visto: dict[str, float] = {}
        self.revisao: list[dict] = []
        self.ia_itens: list[dict] = []
        self.e2e: list[float] = []
        self.serie: dict[int, dict] = defaultdict(lambda: defaultdict(int))
        self.timeline: list[list] = []
        self._capacidade_revisao = 0.0
        self._correlacionados: set[str] = set()
        self.t_fim = 0.0

    # ----------------------------------------------------------------- utilidades
    def agendar(self, t: float, tipo: str, dados=None) -> None:
        self._seq += 1
        if tipo != "tick":
            self.pendentes += 1
        heapq.heappush(self.heap, (t, self._seq, tipo, dados))

    def ev(self, t: float, nivel: str, evento: str, msg: str, wf: str | None = None, job: str | None = None, **campos) -> None:
        self.log.registrar(t, nivel, evento, msg, workflow=wf, job=job, **campos)
        extra = {k: campos[k] for k in ("conector", "alerta", "sev", "erro") if campos.get(k) is not None}
        self.timeline.append([round(t), nivel, evento, wf, job, msg] + ([extra] if extra else []))
        self.serie[int(t // 60_000)][evento] += 1

    def _alerta(self, t: float, fp: str, sev: int, titulo: str, detalhe: str) -> None:
        a, novo = self.notif.disparar(t, fp, sev, titulo, detalhe)
        if novo:
            self.ev(t, "CRITICAL" if sev == 1 else "WARN", "alerta_disparado",
                    f"{a.id} SEV{sev} · {titulo} → {', '.join(ROTAS[sev]['canais'])}", alerta=a.id, sev=sev, fingerprint=fp)
        else:
            self.ev(t, "INFO", "alerta_agrupado", f"{a.id} +1 ocorrência ({a.ocorrencias}x) · notificação suprimida", alerta=a.id, fingerprint=fp)

    def _resolver(self, t: float, fp: str, motivo: str) -> None:
        a = self.notif.resolver(t, fp, motivo)
        if a:
            self.ev(t, "INFO", "alerta_resolvido", f"{a.id} resolvido · {motivo}", alerta=a.id, fingerprint=fp)

    # ----------------------------------------------------------------- execução
    def rodar(self, jobs: list[dict]) -> dict:
        for j in jobs:
            self.agendar(j["chegada_ms"], "chegada", {"job": j, "tentativa": 0, "etapa": 0, "replay": False})
        self.agendar(60_000, "tick")
        replay_feito = False
        while self.heap:
            t, _, tipo, dados = heapq.heappop(self.heap)
            if tipo != "tick":
                self.pendentes -= 1
                self.t_fim = max(self.t_fim, t)
            getattr(self, "_" + tipo)(t, dados)
            if not replay_feito and self.pendentes == 0 and t >= self.dur:
                replay_feito = True
                self._replay_dlq(t + 60_000)
        return self.payload()

    def _chegada(self, t: float, js: dict) -> None:
        job, wf = js["job"], js["job"]["workflow"]
        self.jobs[job["id"]] = js
        js.setdefault("chegada", t)
        if not js["replay"]:
            self.met.inc("recebidas")
            self.ev(t, "INFO", "recebido", f"{job['id']} recebido de {self.meta['workflows'][wf]['nome']}", wf, job["id"],
                    chave=job["chave_idempotencia"], reentrega=job["reentrega"])
        faltando = [c for c in OBRIGATORIOS[wf] if c not in job["payload"]]
        if faltando:
            self.met.inc("invalidas")
            self.dlq.enviar(job, t, "payload_invalido", f"ValidationError: campo obrigatório ausente: {', '.join(faltando)}", 0, False)
            self.ev(t, "ERROR", "dlq", f"{job['id']} → DLQ: schema inválido (falta {', '.join(faltando)}). Não reprocessável.", wf, job["id"])
            self._alerta(t, f"dlq:{wf}", 3, f"Mensagens na DLQ · {self.meta['workflows'][wf]['nome']}", "payload inválido")
            return
        estado = self.idem.iniciar(job["chave_idempotencia"], job["id"], t)
        if estado == DUP_CONCLUIDA:
            self.met.inc("duplicatas_bloqueadas")
            self.ev(t, "INFO", "duplicata_ignorada", f"{job['id']} é reentrega de {job['id_externo']}: já concluída, resultado reaproveitado", wf, job["id"])
            return
        if estado == DUP_EM_VOO:
            self.met.inc("duplicatas_bloqueadas")
            self.ev(t, "WARN", "duplicata_em_voo", f"{job['id']} chegou enquanto a original ainda processava: descartada", wf, job["id"])
            return
        if estado == REPROCESSAMENTO:
            self.met.inc("reprocessamentos")
            self.ev(t, "INFO", "reprocessamento", f"{job['id']} reprocessando chave que falhou antes (replay seguro)", wf, job["id"])
        if wf in self.c.get("heartbeat", {}):
            self.ultimo_visto[wf] = t
            self._resolver(t, f"heartbeat:{wf}", "execução voltou a acontecer")
        self.agendar(t, "tentativa", js)

    def _tentativa(self, t: float, js: dict) -> None:
        job, wf = js["job"], js["job"]["workflow"]
        js["tentativa"] += 1
        etapas = self.meta["workflows"][wf]["etapas"]
        for idx in range(js["etapa"], len(etapas)):
            cid, acao = etapas[idx]
            br = self.breakers[cid]
            antes = len(br.transicoes)
            try:
                if not br.permite(t):
                    raise FalhaConector("circuito_aberto", cid)
                self._checar_breaker(t, br, antes)
                antes = len(br.transicoes)
                escreve = acao in EFEITOS
                lat = self.conectores[cid].chamar(t, f"{self.seed}|{self.c['id']}|{job['id']}|{js['tentativa']}|{idx}|{js['replay']}", escreve)
                if acao == "classificar":
                    self._classificar(t + lat, js)
                t += lat
                br.sucesso(t)
                self._checar_breaker(t, br, antes)
                self.met.inc(f"ok:{cid}")
                self.met.observar(f"lat:{cid}", lat)
                if escreve:
                    self._efeito(t, js, acao)
                js["etapa"] = idx + 1  # checkpoint: retry continua daqui
            except FalhaConector as e:
                t += e.latencia_ms
                if e.codigo == "circuito_aberto":
                    self.met.inc("bloqueadas_pelo_circuito")
                else:
                    if e.codigo not in ("429", "401", "400"):  # throttling e erro de cliente não indicam conector fora do ar
                        br.falha(t)
                    self.met.inc(f"falha:{cid}")
                    self.met.observar(f"lat:{cid}", e.latencia_ms)
                    if e.escrita_aplicada:
                        self.ledger.aplicar(job["chave_idempotencia"], acao, t)  # o commit aconteceu antes do timeout
                self._checar_breaker(t, br, antes)
                self._janela(t, wf, False)
                self._falha(t, js, e, acao)
                return
        self._janela(t, wf, True)
        dur = t - js["chegada"]
        if not js["replay"]:
            self.e2e.append(dur)
        self.met.inc("concluidas")
        if js["tentativa"] > 1 or js["replay"]:
            self.met.inc("recuperadas")
        self.idem.concluir(job["chave_idempotencia"], {"job": job["id"], "t": round(t)})
        extra = f" após {js['tentativa']} tentativas" if js["tentativa"] > 1 else ""
        self.ev(t, "INFO", "concluido", f"{job['id']} concluído em {dur / 1000:.1f}s{extra}", wf, job["id"],
                tentativa=js["tentativa"], duracao_ms=round(dur))

    def _classificar(self, t: float, js: dict) -> None:
        job = js["job"]
        rng = rng_para(self.seed, self.c["id"], job["id"], "ia", js["tentativa"])
        bruto = self.modelo.classificar(job["payload"]["texto"], rng, self.c["alucinacao_rate"], self.c["ia_confianca_desvio"])
        av = self.gate.avaliar(job["payload"]["texto"], bruto)
        item = {"job": job["id"], "confianca": av.confianca, "intencao": av.intencao, "gabarito": job.get("gabarito"),
                "decisao": av.decisao, "motivos": av.motivos}
        self.ia_itens.append(item)
        js["ia"] = av.como_dict()
        if av.decisao == "automatico":
            self.met.inc("ia_auto")
            self.ev(t, "INFO", "ia_auto", f"{job['id']} IA: {av.intencao} ({av.confianca:.2f}) publicado automaticamente", job["workflow"], job["id"], confianca=av.confianca)
            return
        self.met.inc("ia_revisao")
        for m in av.motivos:
            self.met.inc(f"ia_flag:{m}")
        sla = self.cfg.fila_revisao_limite and (LimiaresIA().sla_alta_min if av.prioridade == "alta" else LimiaresIA().sla_normal_min)
        self.revisao.append({
            "id": f"REV-{len(self.revisao) + 1:03d}", "job": job["id"], "ticket": job["payload"]["ticket"], "canal": job["payload"]["canal"],
            "texto": job["payload"]["texto"], "sugestao": av.intencao, "confianca": av.confianca, "evidencia": av.evidencia,
            "motivos": av.motivos, "prioridade": av.prioridade, "sla_min": sla, "criado_em": round(t), "status": "pendente",
            "gabarito": job.get("gabarito"), "decidido_em": None, "decisao_final": None,
        })
        nivel = "WARN" if av.prioridade == "alta" else "INFO"
        self.ev(t, nivel, "ia_revisao", f"{job['id']} IA → revisão humana ({', '.join(av.motivos)})", job["workflow"], job["id"],
                confianca=av.confianca, motivos=av.motivos)
        if any(m in av.motivos for m in ("alucinacao_evidencia", "entidade_inexistente")):
            self._alerta(t, "ia:alucinacao", 3, "IA citou fatos que não estão no ticket", "gate bloqueou a publicação")

    def _efeito(self, t: float, js: dict, acao: str) -> None:
        job = js["job"]
        if self.ledger.aplicar(job["chave_idempotencia"], acao, t):
            self.met.inc("efeitos_aplicados")
        else:
            self.met.inc("efeitos_deduplicados")
            self.ev(t, "INFO", "efeito_deduplicado", f"{job['id']} {acao} já aplicado (commit anterior ao timeout): escrita ignorada", job["workflow"], job["id"])

    def _falha(self, t: float, js: dict, e: FalhaConector, acao: str) -> None:
        job, wf, n = js["job"], js["job"]["workflow"], js["tentativa"]
        self.met.inc("falhas_tentativa")
        if not e.retryable:
            self._para_dlq(t, js, e, "erro_nao_recuperavel")
            if e.codigo == "401":
                self._alerta(t, f"auth:{e.conector}", 2, f"Credencial expirada no {self.conectores[e.conector].nome}",
                             "token OAuth recusado: rotacionar segredo no cofre")
            return
        if self.retry.pode_tentar_de_novo(n):
            espera = self.breakers[e.conector].espera_ms(t) if e.codigo == "circuito_aberto" else 0
            atraso = self.retry.atraso_ms(n, rng_para(self.seed, job["id"], n, "jitter"), e.retry_after_ms, espera)
            self.met.inc("retries")
            self.met.observar("backoff", atraso)
            motivo = "Retry-After" if e.retry_after_ms and atraso == e.retry_after_ms else "circuito aberto" if espera else "backoff exp."
            self.ev(t, "WARN", "retry", f"{job['id']} {e.tipo} em {acao} · tentativa {n}/{self.retry.max_tentativas} · nova em {atraso / 1000:.1f}s ({motivo})",
                    wf, job["id"], erro=e.codigo, conector=e.conector, tentativa=n, backoff_ms=atraso)
            self.agendar(t + atraso, "tentativa", js)
        else:
            self._para_dlq(t, js, e, "tentativas_esgotadas")

    def _para_dlq(self, t: float, js: dict, e: FalhaConector, motivo: str) -> None:
        job, wf = js["job"], js["job"]["workflow"]
        self.idem.falhar(job["chave_idempotencia"])
        self.dlq.enviar(job, t, motivo, f"{e.tipo}: {e.mensagem}", js["tentativa"], e.retryable)
        self.met.inc("dlq")
        rec = "reprocessável" if e.retryable else "exige ação humana"
        self.ev(t, "ERROR", "dlq", f"{job['id']} → DLQ ({motivo.replace('_', ' ')}) · {e.tipo} · {rec}", wf, job["id"], erro=e.codigo, tentativa=js["tentativa"])
        if e.codigo != "401":
            self._alerta(t, f"dlq:{wf}", 3, f"Mensagens na DLQ · {self.meta['workflows'][wf]['nome']}", f"{e.tipo}")

    def _checar_breaker(self, t: float, br: CircuitBreaker, antes: int) -> None:
        for tr in br.transicoes[antes:]:
            nome = self.conectores[br.nome].nome
            if tr["estado"] == ABERTO:
                self.met.inc("circuitos_abertos")
                self.ev(t, "ERROR", "circuito_aberto", f"Circuit breaker ABERTO em {nome}: {tr['motivo']}", conector=br.nome)
                sev = 1 if self.conectores[br.nome].critico else 2
                self._alerta(t, f"circuito:{br.nome}", sev, f"{nome} indisponível · circuito aberto", tr["motivo"])
            elif tr["estado"] == FECHADO:
                self.ev(t, "INFO", "circuito_fechado", f"Circuit breaker FECHADO em {nome}: {tr['motivo']}", conector=br.nome)
                self._resolver(t, f"circuito:{br.nome}", "chamada de teste bem-sucedida")
            else:
                self.ev(t, "INFO", "circuito_meio_aberto", f"Circuit breaker MEIO-ABERTO em {nome}: {tr['motivo']}", conector=br.nome)

    def _janela(self, t: float, wf: str, ok: bool) -> None:
        self.janela[wf].append((t, ok))

    # ----------------------------------------------------------------- tick (1/min)
    def _tick(self, t: float, _=None) -> None:
        for wf, dq in self.janela.items():
            while dq and dq[0][0] < t - 5 * 60_000:
                dq.popleft()
            n, falhas = len(dq), sum(1 for _, ok in dq if not ok)
            taxa = falhas / n if n else 0
            causa = self._causa_raiz(t, wf)
            if n >= 8 and taxa >= self.cfg.taxa_erro_alerta and causa:
                if f"taxa_erro:{wf}" not in self.notif.ativos and wf not in self._correlacionados:
                    self._correlacionados.add(wf)
                    self.met.inc("alertas_correlacionados")
                    raiz = causa
                    self.ev(t, "INFO", "alerta_correlacionado", f"Taxa de erro em {self.meta['workflows'][wf]['nome']} é sintoma de {raiz.id} ({raiz.titulo}): sem novo alerta", wf, alerta=raiz.id)
            elif n >= 8 and taxa >= self.cfg.taxa_erro_alerta:
                self._alerta(t, f"taxa_erro:{wf}", 2, f"Taxa de erro alta · {self.meta['workflows'][wf]['nome']}", f"{taxa:.0%} de {n} tentativas em 5 min")
            elif taxa < self.cfg.taxa_erro_alerta / 2:
                self._resolver(t, f"taxa_erro:{wf}", f"taxa voltou a {taxa:.0%}")
                self._correlacionados.discard(wf)
        for wf, hb in self.c.get("heartbeat", {}).items():
            visto = self.ultimo_visto.get(wf, 0)
            if t < self.dur and t - visto > 2 * hb["intervalo_min"] * 60_000:
                self._alerta(t, f"heartbeat:{wf}", 2, f"Automação silenciosa · {self.meta['workflows'][wf]['nome']}",
                             f"sem execução há {(t - visto) / 60_000:.0f} min (esperado a cada {hb['intervalo_min']} min)")
        # Revisores humanos trabalham a fila (prioridade alta primeiro).
        self._capacidade_revisao += self.cfg.revisores_por_min
        fila = sorted((r for r in self.revisao if r["status"] == "pendente" and r["criado_em"] <= t - 120_000),
                      key=lambda r: (r["prioridade"] != "alta", r["criado_em"]))
        while fila and self._capacidade_revisao >= 1:
            r = fila.pop(0)
            self._capacidade_revisao -= 1
            r["decidido_em"] = round(t)
            r["status"] = "aprovado" if r["sugestao"] == r["gabarito"] else "corrigido"
            r["decisao_final"] = r["gabarito"]
            self.met.inc(f"revisao_{r['status']}")
            self.ev(t, "INFO", "revisao_humana", f"{r['id']} {r['status']} por revisor ({r['sugestao']} → {r['gabarito']})", "case-class", r["job"])
        pend = [r for r in self.revisao if r["status"] == "pendente"]
        self._capacidade_revisao = min(self._capacidade_revisao, 1.0)
        if len(pend) >= self.cfg.fila_revisao_limite:
            sev = 2 if len(pend) >= 2 * self.cfg.fila_revisao_limite else 3
            self._alerta(t, "fila_revisao", sev, "Fila de revisão humana acima do limite", f"{len(pend)} itens pendentes")
        elif len(pend) < self.cfg.fila_revisao_limite / 2:
            self._resolver(t, "fila_revisao", f"fila em {len(pend)} itens")
        dlq_pend = len(self.dlq.pendentes())
        if dlq_pend >= 10:
            self._alerta(t, "dlq:volume", 2, "DLQ crescendo rápido", f"{dlq_pend} mensagens pendentes")
        for a in self.notif.tick(t):
            self.ev(t, "WARN", "escalonamento", f"{a.id} sem reconhecimento: escalonado para {a.como_dict()['responsavel']}", alerta=a.id)
        estados = {cid: br.estado for cid, br in self.breakers.items()}
        self.serie[int(t // 60_000)]["_circuitos"] = estados  # type: ignore[assignment]
        if t < self.dur or self.pendentes > 0 or t < self.t_fim + 120_000:
            self.agendar(t + 60_000, "tick")

    def _causa_raiz(self, t: float, wf: str):
        """Circuito aberto (ou fechado há menos de 5 min) num conector do workflow explica a taxa de erro."""
        conectores = {cid for cid, _ in self.meta["workflows"][wf]["etapas"]}
        for a in self.notif.alertas.values():
            if a.fingerprint.startswith("circuito:") and a.fingerprint.split(":", 1)[1] in conectores \
                    and (a.status != "resolvido" or t - a.resolvido_em <= 5 * 60_000):
                return a
        return None

    def _replay_dlq(self, t: float) -> None:
        itens = self.dlq.pendentes(apenas_reprocessaveis=True)
        if not itens:
            return
        self.ev(t, "INFO", "replay_dlq", f"Replay seguro da DLQ: {len(itens)} mensagens reprocessáveis (conectores saudáveis)")
        for i, item in enumerate(itens):
            self.dlq.marcar(item["job"], "reprocessado")
            self.ev(t, "INFO", "replay", f"{item['job']} saiu da DLQ para replay (chave {item['chave']} liberada)", item["workflow"], item["job"])
            js = self.jobs[item["job"]]
            js.update(replay=True, tentativa=0)
            self.agendar(t + i * 400, "chegada", js)
        self._resolver(t, "dlq:volume", "DLQ reprocessada")
        restantes = {i["workflow"] for i in self.dlq.pendentes()}
        for wf in {i["workflow"] for i in itens} - restantes:
            self._resolver(t, f"dlq:{wf}", "DLQ reprocessada com sucesso")

    # ----------------------------------------------------------------- payload
    def payload(self) -> dict:
        m = self.met.contadores
        unicas = len(self.idem.registros) + m.get("invalidas", 0)
        dlq_final = self.dlq.pendentes()
        concl = m.get("concluidas", 0)
        auto = [i for i in self.ia_itens if i["decisao"] == "automatico"]
        rev = [i for i in self.ia_itens if i["decisao"] == "revisao_humana"]
        prec_auto = sum(i["intencao"] == i["gabarito"] for i in auto) / len(auto) if auto else None
        barrados = sum(i["intencao"] != i["gabarito"] for i in rev)
        notif = self.notif.resumo()
        alertas = [a.como_dict() for a in self.notif.alertas.values()]
        pend_rev = [r for r in self.revisao if r["status"] == "pendente"]
        sucesso = concl / unicas * 100 if unicas else None
        kpis = {
            "recebidas": m.get("recebidas", 0), "unicas": unicas, "concluidas": concl,
            "duplicatas_bloqueadas": m.get("duplicatas_bloqueadas", 0), "efeitos_aplicados": m.get("efeitos_aplicados", 0),
            "efeitos_deduplicados": m.get("efeitos_deduplicados", 0), "efeitos_duplicados": self.ledger.duplicados(),
            "retries": m.get("retries", 0), "recuperadas": m.get("recuperadas", 0), "falhas_tentativa": m.get("falhas_tentativa", 0),
            "bloqueadas_pelo_circuito": m.get("bloqueadas_pelo_circuito", 0), "circuitos_abertos": m.get("circuitos_abertos", 0),
            "dlq_total": len(self.dlq.itens), "dlq_pendente": len(dlq_final), "reprocessamentos": m.get("reprocessamentos", 0),
            "ia_total": len(self.ia_itens), "ia_auto": len(auto), "ia_revisao": len(rev), "ia_precisao_auto": round(prec_auto * 100, 1) if prec_auto is not None else None,
            "ia_erros_barrados": barrados, "revisao_pendente": len(pend_rev),
            "alertas": notif["alertas"], "notificacoes": notif["notificacoes_enviadas"], "ocorrencias_agrupadas": notif["ocorrencias_agrupadas"],
            "reducao_ruido": round(notif["reducao_ruido"] * 100, 1), "escalonamentos": notif["escalonamentos"],
            "incidentes": sum(1 for a in alertas if a["sev"] <= 2), "alertas_correlacionados": m.get("alertas_correlacionados", 0),
            "taxa_sucesso": round(sucesso, 2) if sucesso is not None else None,
            "e2e_p50_ms": percentil(self.e2e, 50), "e2e_p95_ms": percentil(self.e2e, 95), "e2e_p99_ms": percentil(self.e2e, 99),
            "janela_min": self.c["duracao_min"], "fim_ms": round(self.t_fim),
        }
        acks = [a["reconhecido_em"] - a["aberto_em"] for a in alertas if a["sev"] <= 2 and a.get("reconhecido_em")]
        mtta = sum(acks) / len(acks) / 60_000 if acks else None
        slos = [
            slo("Sucesso ponta a ponta (após retries e replay)", 99.0, sucesso, "%", descricao="mensagens únicas concluídas ÷ mensagens únicas"),
            slo("Latência p95 ponta a ponta", 120.0, (kpis["e2e_p95_ms"] or 0) / 1000, "s", maior_melhor=False, descricao="da chegada à conclusão, incluindo retries e backoff (replays da DLQ à parte)"),
            slo("Precisão da IA publicada sem revisão", 97.0, kpis["ia_precisao_auto"], "%", descricao="acerto vs. gabarito dos itens auto-aprovados"),
            slo("MTTA de SEV1/SEV2", 10.0, mtta, "min", maior_melhor=False, descricao="tempo até alguém reconhecer o alerta"),
            slo("Efeitos duplicados", 0.0, float(self.ledger.duplicados()), "un", maior_melhor=False, descricao="escritas externas repetidas (deve ser zero)"),
        ]
        conectores = []
        for cid, con in self.conectores.items():
            ok, fa = m.get(f"ok:{cid}", 0), m.get(f"falha:{cid}", 0)
            lat = self.met.resumo_latencia(f"lat:{cid}")
            conectores.append({"id": cid, "nome": con.nome, "critico": con.critico, "chamadas": ok + fa, "falhas": fa,
                               "taxa_falha": round(fa / (ok + fa) * 100, 1) if ok + fa else 0, "p50_ms": lat["p50"], "p95_ms": lat["p95"],
                               "estado_final": self.breakers[cid].estado, "transicoes": self.breakers[cid].transicoes})
        saude = self._saude(kpis, alertas, dlq_final, pend_rev)
        serie = []
        estados = {cid: FECHADO for cid in self.conectores}
        for minuto in range(0, int(self.t_fim // 60_000) + 1):
            b = self.serie.get(minuto, {})
            estados = b.get("_circuitos", estados)
            serie.append({"min": minuto, **{k: v for k, v in b.items() if k != "_circuitos"},
                          "abertos": [c for c, s in estados.items() if s != FECHADO]})
        return {
            "id": self.c["id"], "titulo": self.c["titulo"], "descricao": self.c["descricao"], "duracao_min": self.c["duracao_min"],
            "perfil": {cid: p for cid, p in self.c["falhas"].items() if p.get("janelas") or p.get("base")},
            "kpis": kpis, "slos": slos, "saude": saude, "conectores": conectores, "serie": serie,
            "timeline": self.timeline, "alertas": alertas, "envios": self.notif.envios[:400],
            "revisao": self.revisao, "dlq": list(self.dlq.itens.values()),
            "ia": {"calibracao": calibracao(self.ia_itens), "flags": {k.split(":", 1)[1]: v for k, v in m.items() if k.startswith("ia_flag:")},
                   "limiares": {"auto": self.cfg.ia_auto, "revisao": self.cfg.ia_revisao}, "modelo": self.modelo.versao},
            "idempotencia": {**self.idem.contadores, "efeitos_aplicados": m.get("efeitos_aplicados", 0),
                             "efeitos_deduplicados": m.get("efeitos_deduplicados", 0), "efeitos_duplicados": self.ledger.duplicados()},
            "backoff": self.met.resumo_latencia("backoff"),
        }

    def _saude(self, k: dict, alertas: list, dlq_final: list, pend_rev: list) -> list[dict]:
        silenciosos = [a for a in alertas if a["fingerprint"].startswith("heartbeat:") and a["status"] != "resolvido"]
        abertos = [b.nome for b in self.breakers.values() if b.estado != FECHADO]
        atrasados = [r for r in pend_rev if self.t_fim - r["criado_em"] > r["sla_min"] * 60_000]

        def chk(nome, status, detalhe):
            return {"nome": nome, "status": status, "detalhe": detalhe}

        return [
            chk("Coletor de eventos", "ok", f"{k['recebidas']} mensagens recebidas · 0 perdidas"),
            chk("Store de idempotência", "ok" if k["efeitos_duplicados"] == 0 else "critico",
                f"{len(self.idem.registros)} chaves · {k['duplicatas_bloqueadas']} duplicatas bloqueadas · {k['efeitos_duplicados']} efeitos duplicados"),
            chk("Circuit breakers", "ok" if not abertos else "degradado", "todos fechados" if not abertos else f"abertos: {', '.join(abertos)}"),
            chk("Dead-letter queue", "ok" if not dlq_final else "degradado",
                "vazia após replay" if not dlq_final else f"{len(dlq_final)} pendentes ({sum(not i['retryable'] for i in dlq_final)} exigem ação humana)"),
            chk("Heartbeat dos agendados", "ok" if not silenciosos else "critico",
                "todos executando no intervalo" if not silenciosos else "; ".join(a["titulo"].split("· ")[-1] for a in silenciosos) + " parou de rodar"),
            chk("Fila de revisão humana", "ok" if not atrasados else "degradado",
                f"{len(pend_rev)} pendentes · {len(atrasados)} fora do SLA"),
            chk("Notificador", "ok", f"{k['notificacoes']} envios simulados · {k['ocorrencias_agrupadas']} ocorrências agrupadas · {k['escalonamentos']} escalonamentos"),
        ]


# =============================================================================== Orquestração
def carregar(cfg: Config) -> tuple[dict, dict[str, list[dict]]]:
    meta_path = cfg.dados / "cenarios.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"{meta_path} não existe. Rode antes: python -m src.gerar_dados")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    cargas = {}
    for c in meta["cenarios"]:
        linhas = (cfg.dados / "cenarios" / f"{c['id']}.jsonl").read_text(encoding="utf-8").splitlines()
        cargas[c["id"]] = [json.loads(linha) for linha in linhas if linha.strip()]
    return meta, cargas


def entregas(cfg: Config, principal: dict, sem_envio: bool) -> list[dict]:
    """Resumo do turno para os canais. Sem credenciais (ou com --sem-envio) fica simulado."""
    k = principal["kpis"]
    texto = (f"SENTINEL · {principal['titulo']}: {k['concluidas']}/{k['unicas']} concluídas ({k['taxa_sucesso']}%), "
             f"{k['duplicatas_bloqueadas']} duplicatas bloqueadas, {k['dlq_pendente']} na DLQ, {k['revisao_pendente']} em revisão humana.")
    out = []
    for canal, ativo in (("Slack #ops-alertas", cfg.slack_webhook), ("PagerDuty", cfg.pagerduty_key), ("E-mail diário (gestão)", cfg.smtp_host)):
        status = "simulado" if sem_envio or not ativo else "pendente_integração"
        out.append({"canal": canal, "status": status, "resumo": texto})
    return out


def executar(cfg: Config | None = None, cenarios: list[str] | None = None, sem_envio: bool = False) -> dict:
    cfg = cfg or Config()
    ex = Execucao(log)
    with ex.etapa("leitura"):
        meta, cargas = carregar(cfg)
        ex.evento(f"{len(cargas)} cenários carregados · {sum(map(len, cargas.values()))} mensagens fictícias (seed {meta['seed']})")
    resultados = {}
    for c in meta["cenarios"]:
        if cenarios and c["id"] not in cenarios:
            continue
        with ex.etapa(c["id"]):
            motor = Motor(c, meta, cfg, meta["seed"])
            r = motor.rodar(cargas[c["id"]])
            motor.log.gravar(cfg.saida / f"logs_{c['id']}.jsonl")
            k = r["kpis"]
            ex.evento(f"{k['recebidas']} recebidas · {k['concluidas']} concluídas · {k['retries']} retries · "
                      f"{k['duplicatas_bloqueadas']} duplicatas bloqueadas · DLQ {k['dlq_pendente']} · {k['alertas']} alertas · "
                      f"{k['efeitos_duplicados']} efeitos duplicados", "OK" if k["efeitos_duplicados"] == 0 else "ERROR")
            resultados[c["id"]] = r
    principal = resultados.get("operacao_completa") or next(iter(resultados.values()))
    with ex.etapa("entrega"):
        ent = entregas(cfg, principal, sem_envio)
        for e in ent:
            ex.evento(f"{e['canal']}: {e['status']}")
    payload = {
        "meta": {"gerado_em": agora_utc(), "versao": VERSAO, "ambiente": cfg.ambiente, "python": platform.python_version(),
                 "duracao_ms": ex.duracao_ms(), "seed": meta["seed"], "inicio_simulado": cfg.inicio, "parametros": cfg.publico()},
        "fontes": [{"id": c["id"], "titulo": c["titulo"], "arquivo": f"data/cenarios/{c['id']}.jsonl", "mensagens": len(cargas[c["id"]])} for c in meta["cenarios"]],
        "workflows": {k: v["nome"] for k, v in meta["workflows"].items()},
        "conectores": meta["conectores"],
        "politicas": {
            "retry": asdict(PoliticaRetry(cfg.max_tentativas, cfg.backoff_base_ms, 2.0, cfg.backoff_teto_ms)),
            "circuit_breaker": {"falhas_seguidas": cfg.cb_falhas, "taxa_abertura": 0.5, "janela": 10, "cooldown_ms": cfg.cb_cooldown_ms, "cooldown_teto_ms": 120_000},
            "ia": {"auto": cfg.ia_auto, "revisao": cfg.ia_revisao, "sla_alta_min": 15, "sla_normal_min": 60},
            "rotas": ROTAS, "taxa_erro_alerta": cfg.taxa_erro_alerta, "fila_revisao_limite": cfg.fila_revisao_limite,
        },
        "kpis": principal["kpis"],
        "cenarios": resultados,
        "entregas": ent,
        "etapas": ex.etapas,
        "eventos": ex.eventos,
    }
    payload["meta"]["duracao_ms"] = ex.duracao_ms()
    return payload


def publicar_painel(payload: dict, docs: Path) -> None:
    """Grava docs/resultado.json e embute o JSON no index.html (abre offline com duplo clique)."""
    docs.mkdir(parents=True, exist_ok=True)
    corpo = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    (docs / "resultado.json").write_text(corpo, encoding="utf-8")
    html_path = docs / "index.html"
    if not html_path.exists():
        return
    html = html_path.read_text(encoding="utf-8")
    seguro = corpo.replace("</", "<\\/")
    bloco = f'<!--DATA_START--><script id="sentinel-data" type="application/json">{seguro}</script><!--DATA_END-->'
    novo, n = re.subn(r"<!--DATA_START-->.*?<!--DATA_END-->", lambda _: bloco, html, flags=re.S)
    if n != 1:
        raise RuntimeError("Marcadores <!--DATA_START-->/<!--DATA_END--> não encontrados em docs/index.html")
    html_path.write_text(novo, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SENTINEL · motor de confiabilidade de automações")
    ap.add_argument("--cenario", action="append", help="roda só este cenário (pode repetir)")
    ap.add_argument("--sem-envio", action="store_true", help="não tenta enviar Slack/PagerDuty/e-mail")
    ap.add_argument("--sem-painel", action="store_true", help="não atualiza docs/")
    args = ap.parse_args(argv)
    cfg = Config()
    cfg.saida.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(cfg.saida / "execucao.log", encoding="utf-8")])
    try:
        payload = executar(cfg, args.cenario, args.sem_envio)
        if not args.sem_painel:
            publicar_painel(payload, cfg.docs)
        k = payload["kpis"]
        log.info(f"OK · taxa de sucesso {k['taxa_sucesso']}% · {k['efeitos_duplicados']} efeitos duplicados · painel em docs/index.html")
        return 0
    except Exception:
        log.exception("Falha na execução do SENTINEL")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
