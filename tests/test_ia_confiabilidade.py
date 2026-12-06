import json
import random

from src.ia_confiabilidade import GateConfianca, LimiaresIA, ModeloSimulado, calibracao

TEXTO = "Meu pedido PED-123456 deveria ter chegado dia 10/11 e até agora nada."
gate = GateConfianca(LimiaresIA(auto=0.85, revisao=0.60))


def saida(intencao="entrega_atrasada", conf=0.93, evid="Meu pedido PED-123456 deveria ter chegado"):
    return json.dumps({"intencao": intencao, "confianca": conf, "evidencia": evid})


def test_alta_confianca_e_evidencia_real_publica_sozinho():
    av = gate.avaliar(TEXTO, saida())
    assert av.decisao == "automatico" and av.motivos == []


def test_confianca_intermediaria_vai_para_revisao_normal():
    av = gate.avaliar(TEXTO, saida(conf=0.72))
    assert av.decisao == "revisao_humana" and av.motivos == ["confianca_baixa"] and av.prioridade == "normal"


def test_confianca_muito_baixa_e_prioritaria():
    av = gate.avaliar(TEXTO, saida(conf=0.41))
    assert "confianca_muito_baixa" in av.motivos and av.prioridade == "alta"


def test_alucinacao_com_confianca_alta_e_bloqueada():
    av = gate.avaliar(TEXTO, saida(conf=0.97, evid="cliente informa que o pedido PED-000913 foi entregue avariado"))
    assert av.decisao == "revisao_humana"
    assert {"alucinacao_evidencia", "entidade_inexistente"} <= set(av.motivos)


def test_json_invalido_e_schema_fora_do_contrato():
    assert gate.avaliar(TEXTO, "```json {intencao: x}").motivos == ["json_invalido"]
    av = gate.avaliar(TEXTO, saida(intencao="elogio", conf=1.7))
    assert {"intencao_fora_do_schema", "confianca_invalida"} <= set(av.motivos)


def test_intencao_sensivel_sempre_alta_prioridade_na_revisao():
    texto = "Fui cobrado duas vezes no cartão final 1234."
    av = gate.avaliar(texto, json.dumps({"intencao": "cobranca_indevida", "confianca": 0.7, "evidencia": "Fui cobrado duas vezes"}))
    assert av.prioridade == "alta"


def test_modelo_simulado_e_deterministico_e_ancorado_no_texto():
    m = ModeloSimulado()
    a = m.classificar(TEXTO, random.Random(3))
    assert a == m.classificar(TEXTO, random.Random(3))
    assert gate.avaliar(TEXTO, a).evidencia in TEXTO


def test_calibracao_por_faixa():
    itens = [{"confianca": 0.9, "intencao": "a", "gabarito": "a"}, {"confianca": 0.91, "intencao": "b", "gabarito": "a"},
             {"confianca": 0.5, "intencao": "a", "gabarito": "a"}]
    faixas = {f["faixa"]: f for f in calibracao(itens)}
    assert faixas["0.85–0.95"] == {"faixa": "0.85–0.95", "n": 2, "acuracia": 0.5}
    assert faixas["0.00–0.60"]["acuracia"] == 1.0
