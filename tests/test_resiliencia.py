import random

from src.resiliencia import ABERTO, FECHADO, MEIO_ABERTO, CircuitBreaker, DeadLetterQueue, PoliticaRetry


def test_backoff_cresce_exponencialmente_com_teto():
    p = PoliticaRetry(max_tentativas=8, base_ms=1_000, fator=2, teto_ms=8_000)
    rng = random.Random(1)
    atrasos = [p.atraso_ms(n, rng) for n in range(1, 7)]
    assert 500 <= atrasos[0] <= 1_000
    assert 1_000 <= atrasos[1] <= 2_000
    assert all(4_000 <= a <= 8_000 for a in atrasos[3:])  # teto respeitado


def test_backoff_respeita_retry_after_e_espera_do_circuito():
    p = PoliticaRetry()
    rng = random.Random(1)
    assert p.atraso_ms(1, rng, retry_after_ms=6_000) == 6_000
    assert p.atraso_ms(1, rng, espera_minima_ms=25_000) == 25_000


def test_limite_de_tentativas():
    p = PoliticaRetry(max_tentativas=3)
    assert p.pode_tentar_de_novo(2) and not p.pode_tentar_de_novo(3)


def test_circuito_abre_apos_falhas_seguidas_e_bloqueia():
    cb = CircuitBreaker("pg", limite_falhas_seguidas=3, cooldown_ms=10_000)
    for t in range(3):
        assert cb.permite(t)
        cb.falha(t)
    assert cb.estado == ABERTO
    assert not cb.permite(5_000)
    assert cb.espera_ms(5_000) == 5_002  # aberto em t=2 por 10 s → libera em 10_002


def test_meio_aberto_libera_uma_sonda_e_fecha_com_sucesso():
    cb = CircuitBreaker("pg", limite_falhas_seguidas=2, cooldown_ms=1_000)
    cb.falha(0)
    cb.falha(0)
    assert cb.permite(1_500) and cb.estado == MEIO_ABERTO
    assert not cb.permite(1_501)  # só uma chamada de teste por vez
    cb.sucesso(1_600)
    assert cb.estado == FECHADO
    assert [x["estado"] for x in cb.transicoes] == [ABERTO, MEIO_ABERTO, FECHADO]


def test_sonda_com_falha_reabre_com_cooldown_dobrado():
    cb = CircuitBreaker("pg", limite_falhas_seguidas=1, cooldown_ms=1_000, cooldown_teto_ms=3_000)
    cb.falha(0)
    assert cb.permite(1_000)
    cb.falha(1_000)
    assert cb.estado == ABERTO and cb.aberto_ate == 3_000
    assert cb.permite(3_000)
    cb.falha(3_000)
    assert cb.aberto_ate == 6_000  # teto de 3 s


def test_circuito_abre_por_taxa_de_falha():
    cb = CircuitBreaker("api", limite_falhas_seguidas=99, janela=10, taxa_abertura=0.5)
    for i in range(10):
        (cb.falha if i % 2 else cb.sucesso)(i)
    assert cb.estado == ABERTO


def test_dlq_separa_reprocessaveis():
    dlq = DeadLetterQueue()
    job = {"id": "m1", "workflow": "w", "chave_idempotencia": "k1"}
    dlq.enviar(job, 0, "tentativas_esgotadas", "TimeoutError", 5, True)
    dlq.enviar({**job, "id": "m2", "chave_idempotencia": "k2"}, 0, "erro_nao_recuperavel", "AuthError", 1, False)
    assert [i["job"] for i in dlq.pendentes(apenas_reprocessaveis=True)] == ["m1"]
    dlq.marcar("m1", "reprocessado")
    assert [i["job"] for i in dlq.pendentes()] == ["m2"]
