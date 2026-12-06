import random

from src.alertas import Notificador


def notif():
    return Notificador(random.Random(0))


def test_roteamento_por_severidade():
    n = notif()
    n.disparar(0, "circuito:pg", 1, "PG fora", "x")
    n.disparar(0, "dlq:wf", 3, "DLQ", "x")
    canais = {e["canal"] for e in n.envios if e["sev"] == 1}
    assert {"pagerduty", "slack:#incidentes"} <= canais
    assert [e["canal"] for e in n.envios if e["sev"] == 3] == ["digest:diario"]


def test_dedupe_agrupa_ocorrencias_sem_notificar_de_novo():
    n = notif()
    for t in range(0, 40 * 1000, 1000):
        n.disparar(t, "taxa_erro:sync", 2, "Taxa alta", "x")
    assert len(n.alertas) == 1
    a = next(iter(n.alertas.values()))
    assert a.ocorrencias == 40 and n.suprimidas == 39
    assert sum(e["tipo"] == "disparo" for e in n.envios) == 2  # 1 disparo × 2 canais SEV2
    assert n.resumo()["reducao_ruido"] > 0.9


def test_piora_de_severidade_notifica_nova_rota():
    n = notif()
    n.disparar(0, "fila", 3, "Fila", "x")
    a, novo = n.disparar(1, "fila", 2, "Fila", "x")
    assert not novo and a.sev == 2 and any(e["tipo"] == "severidade_elevada" for e in n.envios)


def test_escalonamento_sem_reconhecimento_e_recuperacao():
    n = notif()
    a, _ = n.disparar(0, "circuito:pg", 1, "PG fora", "x")
    a.ack_previsto = 30 * 60_000  # ninguém reconhece a tempo
    escal = [x for t in range(0, 11 * 60_000, 60_000) for x in n.tick(t)]
    assert len(escal) == 2 and a.nivel == 2
    n.resolver(12 * 60_000, "circuito:pg", "voltou")
    assert a.status == "resolvido" and n.envios[-1]["tipo"] == "recuperacao"
    _, novo = n.disparar(13 * 60_000, "circuito:pg", 1, "PG fora", "x")
    assert novo  # depois de resolvido, um novo problema abre novo alerta


def test_reconhecimento_dentro_do_prazo_nao_escalona():
    n = notif()
    a, _ = n.disparar(0, "auth:jira", 2, "Token", "x")
    a.ack_previsto = 4 * 60_000
    for t in range(0, 30 * 60_000, 60_000):
        n.tick(t)
    assert a.status == "reconhecido" and a.nivel == 0
