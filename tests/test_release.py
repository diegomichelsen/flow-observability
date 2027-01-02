import pytest

from scripts.notas_release import RAIZ, notas
from src.sentinel import VERSAO

CONFIG = 'VERSAO = "1.1.0"\n'
CHANGELOG = "# Changelog\n\n## Não lançado\n\n- futuro\n\n## [1.1.0] - 2027-02-01\n\n- novo\n\n## [1.0.0] - 2027-01-02\n\n- antigo\n"


def test_notas_trazem_so_a_versao_da_tag():
    assert notas("v1.1.0", CHANGELOG, CONFIG) == "- novo"


def test_tag_diferente_da_versao_do_codigo_falha():
    with pytest.raises(ValueError, match="difere"):
        notas("v1.0.0", CHANGELOG, CONFIG)


def test_versao_atual_tem_notas_no_changelog():
    textos = [(RAIZ / f).read_text(encoding="utf-8") for f in ("CHANGELOG.md", "src/sentinel.py")]
    assert notas(f"v{VERSAO}", *textos)
