"""O contêiner larga o root antes de subir a API."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ENTRADA = Path(__file__).resolve().parents[1] / "scripts" / "entrada_docker.py"

pytestmark = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="trocar de usuário exige root (coberto pelo job docker)")


def _rodar(raiz: Path) -> list[str]:
    codigo = "import os; open('output/teste.txt', 'w').close(); print(os.getuid(), os.getgid(), os.getgroups())"
    r = subprocess.run([sys.executable, str(ENTRADA), sys.executable, "-c", codigo], cwd=raiz, capture_output=True, text=True, check=True)
    return r.stdout.strip().split(" ", 2)


@pytest.mark.parametrize(("dono", "esperado"), [(0, "1000"), (1234, "1234")])
def test_processo_sem_root_e_com_escrita(tmp_path, dono, esperado):
    for pasta in (tmp_path, *tmp_path.parents):
        if pasta.owner() == "root" and pasta != Path("/") and pasta != Path("/tmp"):
            pasta.chmod(0o755)
    (tmp_path / "data").mkdir()
    os.chown(tmp_path / "data", dono, dono)
    assert _rodar(tmp_path) == [esperado, esperado, "[]"]
    assert (tmp_path / "output" / "teste.txt").stat().st_uid == int(esperado)
