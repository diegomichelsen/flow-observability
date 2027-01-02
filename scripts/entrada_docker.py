"""Entrada do contêiner: ajusta as pastas montadas e larga o root antes de subir a API.

O processo passa a rodar com o dono das pastas do projeto no seu computador (ou com o uid 1000),
então os arquivos gerados em output/ continuam sendo seus e a API não tem acesso de administrador.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

UID_PADRAO = 1000
PASTAS = ("output", "docs", "data")


def escolher_usuario(raiz: Path) -> tuple[int, int]:
    """Dono da pasta data/ montada; se for o root, usa o uid padrão."""
    pasta = raiz / "data"
    if pasta.exists() and (dono := pasta.stat()).st_uid != 0:
        return dono.st_uid, dono.st_gid or UID_PADRAO
    return UID_PADRAO, UID_PADRAO


def ajustar_pastas(raiz: Path, uid: int, gid: int) -> None:
    """Garante a escrita nas pastas do projeto. Só troca o dono do que pertence ao root."""
    (raiz / "output").mkdir(exist_ok=True)
    for nome in PASTAS:
        pasta = raiz / nome
        if not pasta.exists():
            continue
        for caminho in (pasta, *pasta.rglob("*")):
            try:
                if caminho.lstat().st_uid == 0:
                    os.chown(caminho, uid, gid, follow_symlinks=False)
            except OSError:  # sistemas de arquivos sem dono (ex.: pasta do Windows) já permitem a escrita
                continue


def main(comando: list[str]) -> None:
    if os.getuid() == 0:
        raiz = Path.cwd()
        uid, gid = escolher_usuario(raiz)
        ajustar_pastas(raiz, uid, gid)
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        os.environ["HOME"] = "/tmp"
    os.execvp(comando[0], comando)


if __name__ == "__main__":
    main(sys.argv[1:])
