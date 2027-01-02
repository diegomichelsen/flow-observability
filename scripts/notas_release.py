"""Imprime as notas de uma versão do CHANGELOG.md; falha se a tag não bater com src/sentinel.py.

Uso: python scripts/notas_release.py v2.0.0
"""

import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def notas(tag: str, changelog: str, config: str) -> str:
    versao = tag.removeprefix("v")
    codigo = re.search(r'^VERSAO = "(.+)"$', config, re.M)
    if not codigo or codigo.group(1) != versao:
        raise ValueError(f"tag {tag} difere da VERSAO em src/sentinel.py")
    secao = re.search(rf"^## \[{re.escape(versao)}\][^\n]*\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    if not secao or not secao.group(1).strip():
        raise ValueError(f"CHANGELOG.md não tem notas da versão {versao}")
    return secao.group(1).strip()


if __name__ == "__main__":
    try:
        print(notas(sys.argv[1], (RAIZ / "CHANGELOG.md").read_text(encoding="utf-8"), (RAIZ / "src/sentinel.py").read_text(encoding="utf-8")))
    except (IndexError, ValueError) as erro:
        sys.exit(f"erro: {erro}")
