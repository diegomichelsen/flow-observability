from fastapi.testclient import TestClient

from src.api.main import app

client = TestClient(app)


def test_health_inclui_checks_internos():
    r = client.get("/health")
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["status"] == "ok" and "checks" in corpo


def test_metrics_formato_prometheus():
    r = client.get("/metrics")
    assert r.status_code == 200 and r.text.startswith("sentinel_info")


def test_ingestao_idempotente_devolve_mesma_resposta():
    corpo = {"workflow": "case-class", "id_externo": "CS-1", "payload": {"x": 1}}
    h = {"Idempotency-Key": "idk_teste_api_001"}
    r1 = client.post("/eventos", json=corpo, headers=h)
    r2 = client.post("/eventos", json=corpo, headers=h)
    assert r1.status_code == 202 and r2.status_code == 200
    assert r2.headers["Idempotent-Replayed"] == "true" and r1.json() == r2.json()


def test_ingestao_sem_chave_e_rejeitada():
    assert client.post("/eventos", json={"workflow": "w", "id_externo": "x"}).status_code == 422


def test_decisao_humana_na_fila_de_revisao():
    fila = client.get("/revisao", params={"status": "todos"}).json()
    if not fila:
        return
    item = fila[0]["id"]
    assert client.post(f"/revisao/{item}/decisao", json={"decisao": "corrigir", "revisor": "Ana"}).status_code == 422
    r = client.post(f"/revisao/{item}/decisao", json={"decisao": "corrigir", "intencao": "cancelamento", "revisor": "Ana"})
    assert r.status_code == 200 and r.json()["decisao_final"] == "cancelamento"
    assert client.post("/revisao/REV-999/decisao", json={"decisao": "aprovar", "revisor": "Ana"}).status_code == 404
