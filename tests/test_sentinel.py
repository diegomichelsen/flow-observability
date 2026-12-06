"""Testes ponta a ponta: rodam o motor nos 5 cenários com a carga fictícia (seed 42)."""
import json

import pytest

from src import gerar_dados
from src.sentinel import Config, executar, publicar_painel


@pytest.fixture(scope="module")
def payload(tmp_path_factory):
    dados = tmp_path_factory.mktemp("data")
    (dados / "cenarios").mkdir()
    meta = {"seed": 42, "workflows": gerar_dados.WORKFLOWS, "conectores": gerar_dados.CONECTORES, "cenarios": gerar_dados.CENARIOS}
    (dados / "cenarios.json").write_text(json.dumps(meta), encoding="utf-8")
    for c in gerar_dados.CENARIOS:
        jobs = gerar_dados.gerar_cenario(c, 42)
        (dados / "cenarios" / f"{c['id']}.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")
    cfg = Config(dados=dados, saida=tmp_path_factory.mktemp("out"), docs=tmp_path_factory.mktemp("docs"))
    return executar(cfg, sem_envio=True), cfg


def cen(payload, nome):
    return payload[0]["cenarios"][nome]


def test_carga_e_reprodutivel():
    c = gerar_dados.CENARIOS[0]
    assert gerar_dados.gerar_cenario(c, 42) == gerar_dados.gerar_cenario(c, 42)


def test_nenhum_cenario_duplica_efeito_externo(payload):
    for c in payload[0]["cenarios"].values():
        assert c["kpis"]["efeitos_duplicados"] == 0
        assert c["idempotencia"]["efeitos_duplicados"] == 0


def test_toda_mensagem_tem_destino(payload):
    """Recebida = concluída + duplicata bloqueada + DLQ pendente + inválida: nada some."""
    for c in payload[0]["cenarios"].values():
        k = c["kpis"]
        assert k["recebidas"] == k["concluidas"] + k["duplicatas_bloqueadas"] + k["dlq_pendente"]


def test_reentregas_sao_bloqueadas_e_timeouts_pos_commit_deduplicados(payload):
    k = cen(payload, "duplicatas_replay")["kpis"]
    assert k["duplicatas_bloqueadas"] >= 30
    assert k["efeitos_deduplicados"] > 0


def test_tempestade_de_429_recupera_tudo_com_retry_e_replay(payload):
    c = cen(payload, "tempestade_429")
    assert c["kpis"]["retries"] > 50 and c["kpis"]["taxa_sucesso"] == 100.0
    assert any("Retry-After" in linha[5] for linha in c["timeline"] if linha[2] == "retry")


def test_queda_do_warehouse_abre_e_fecha_o_circuito(payload):
    c = cen(payload, "queda_warehouse")
    pg = next(x for x in c["conectores"] if x["id"] == "pg")
    estados = [t["estado"] for t in pg["transicoes"]]
    assert "aberto" in estados and "meio_aberto" in estados and estados[-1] == "fechado"
    assert c["kpis"]["bloqueadas_pelo_circuito"] > 0
    sev1 = [a for a in c["alertas"] if a["fingerprint"] == "circuito:pg"]
    assert sev1 and sev1[0]["sev"] == 1 and sev1[0]["status"] == "resolvido"
    assert c["kpis"]["dlq_pendente"] == 0  # replay seguro esvaziou a DLQ


def test_token_expirado_nao_e_retentado_e_vira_um_alerta(payload):
    c = cen(payload, "operacao_completa")
    jira = [i for i in c["dlq"] if i["workflow"] == "jira-sync" and i["erro"].startswith("AuthError")]
    assert jira and all(i["tentativas"] == 1 and i["status"] == "pendente" for i in jira)
    auth = [a for a in c["alertas"] if a["fingerprint"] == "auth:jira"]
    assert len(auth) == 1 and auth[0]["ocorrencias"] == len(jira)


def test_automacao_silenciosa_e_detectada(payload):
    c = cen(payload, "operacao_completa")
    assert any(a["fingerprint"] == "heartbeat:lake-export" for a in c["alertas"])
    assert next(h for h in c["saude"] if h["nome"].startswith("Heartbeat"))["status"] == "critico"


def test_gate_de_ia_segura_erros_e_alucinacoes(payload):
    c = cen(payload, "ia_baixa_confianca")
    k = c["kpis"]
    assert k["ia_revisao"] > k["ia_auto"] * 0.5
    assert k["ia_precisao_auto"] is None or k["ia_precisao_auto"] >= 97
    assert k["ia_erros_barrados"] > 0 and c["ia"]["flags"].get("alucinacao_evidencia", 0) > 0
    assert any(a["fingerprint"] == "fila_revisao" for a in c["alertas"])


def test_dedupe_de_alertas_reduz_ruido(payload):
    for c in payload[0]["cenarios"].values():
        assert c["kpis"]["ocorrencias_agrupadas"] >= c["kpis"]["alertas"]


def test_logs_estruturados_sem_dados_sensiveis(payload):
    cfg = payload[1]
    linhas = (cfg.saida / "logs_operacao_completa.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(linhas) > 100
    for linha in linhas[:300]:
        d = json.loads(linha)
        assert {"ts", "nivel", "evento", "msg", "cenario"} <= d.keys()
        assert "texto" not in d and "cliente" not in d


def test_publicar_painel_embute_json(payload, tmp_path):
    (tmp_path / "index.html").write_text("<html><!--DATA_START--><!--DATA_END--></html>", encoding="utf-8")
    publicar_painel(payload[0], tmp_path)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert 'id="sentinel-data"' in html and (tmp_path / "resultado.json").exists()
