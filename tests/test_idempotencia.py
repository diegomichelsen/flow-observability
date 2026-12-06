from src.gerar_dados import chave_idempotencia
from src.idempotencia import DUP_CONCLUIDA, DUP_EM_VOO, NOVO, REPROCESSAMENTO, LedgerEfeitos, StoreIdempotencia


def test_chave_e_estavel_e_sensivel_ao_conteudo():
    a = chave_idempotencia("wf", "CS-1", {"x": 1, "y": 2})
    assert a == chave_idempotencia("wf", "CS-1", {"y": 2, "x": 1})  # ordem das chaves não importa
    assert a != chave_idempotencia("wf", "CS-1", {"x": 1, "y": 3})
    assert a != chave_idempotencia("outro", "CS-1", {"x": 1, "y": 2})


def test_ciclo_de_vida_da_chave():
    s = StoreIdempotencia()
    assert s.iniciar("k", "m1", 0) == NOVO
    assert s.iniciar("k", "m2", 1) == DUP_EM_VOO
    s.falhar("k")
    assert s.iniciar("k", "m3", 2) == REPROCESSAMENTO  # replay seguro depois de falha
    s.concluir("k", {"ok": True})
    assert s.iniciar("k", "m4", 3) == DUP_CONCLUIDA
    assert s.resultado("k") == {"ok": True}
    assert s.contadores == {NOVO: 1, DUP_EM_VOO: 1, REPROCESSAMENTO: 1, DUP_CONCLUIDA: 1}


def test_ledger_nao_duplica_efeito_apos_timeout_pos_commit():
    led = LedgerEfeitos()
    assert led.aplicar("k", "upsert", 0) is True
    assert led.aplicar("k", "upsert", 5) is False  # retry depois do timeout
    assert led.aplicar("k", "notificar", 6) is True  # outro efeito da mesma chave é permitido
    assert led.deduplicados == 1 and led.duplicados() == 0
