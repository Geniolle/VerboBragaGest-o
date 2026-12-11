# -*- coding: utf-8 -*-
r"""Menu interativo dos processos primarios do Agente Alocacao.

Sem argumentos, apresenta o catalogo e executa somente a opcao escolhida.
Nenhuma opcao usa --aplicar ou --produtivo. O cockpit usa sempre o
interpretador da .venv deste projeto e pode ser executado de qualquer diretorio.

Uso:
    .\.venv\Scripts\python.exe ".\scripts\Agente Alocação\cockpit_preencher_claude.py"
    .\.venv\Scripts\python.exe ".\scripts\Agente Alocação\cockpit_preencher_claude.py" --simular
    .\.venv\Scripts\python.exe ".\scripts\Agente Alocação\cockpit_preencher_claude.py" --continuar-em-erro
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Processo:
    nome: str
    modo: str
    script: str


PROCESSOS = (
    Processo(
        "Sincronizar BP SERVICE -> CLAUDE_BP ALGORITIMO",
        "DRY-RUN",
        "passo1_sincronizar_bp_service.py",
    ),
    Processo("Checklist pre-alocacao", "READ-ONLY", "checklist_pre_alocacao.py"),
    Processo(
        "Preencher MINISTRO - domingo",
        "CLAUDE_*",
        "preencher_claude_appanualglobal_domingo.py",
    ),
    Processo(
        "Preencher MINISTRO - quarta-feira",
        "CLAUDE_*",
        "preencher_claude_appanualglobal_quarta.py",
    ),
    Processo(
        "Preencher AUXILIAR - domingo",
        "CLAUDE_*",
        "preencher_claude_appanualglobal_auxiliar_domingo.py",
    ),
    Processo(
        "Preencher AUXILIAR - quarta-feira",
        "CLAUDE_*",
        "preencher_claude_appanualglobal_auxiliar_quarta.py",
    ),
    Processo(
        "Preencher CEIA - domingo",
        "CLAUDE_*",
        "preencher_claude_appanualglobal_ceia.py",
    ),
)
SCRIPTS = tuple(processo.script for processo in PROCESSOS)
SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parents[1]


def selecionar_processos(escolha: str) -> tuple[Processo, ...]:
    escolha = escolha.strip()
    if escolha == "0":
        return ()
    if escolha == "8":
        sincronizacao, checklist, domingo, quarta, aux_domingo, aux_quarta, ceia = PROCESSOS
        return (sincronizacao, checklist, ceia, domingo, quarta, aux_domingo, aux_quarta)
    if escolha.isdigit() and 1 <= int(escolha) <= len(PROCESSOS):
        return (PROCESSOS[int(escolha) - 1],)
    raise ValueError("Opcao invalida")


def imprimir_catalogo() -> None:
    print("\nAgente Alocacao - processos primarios")
    for numero, processo in enumerate(PROCESSOS, start=1):
        print(f"  {numero}. [{processo.modo}] {processo.nome}")
        print(f"     Script: {processo.script}")
    print("  8. [SEQUENCIAL] Executar todos na ordem segura")
    print("     Ordem: 1 → 2 → 7 → 3 → 4 → 5 → 6")
    print("  0. Sair")


def executar_processos(
    processos: tuple[Processo, ...],
    python_projeto: Path,
    continuar_em_erro: bool = False,
) -> int:
    resultados: list[tuple[str, int, float]] = []
    total = len(processos)

    for numero, processo in enumerate(processos, start=1):
        caminho = SCRIPTS_DIR / processo.script
        print(f"\n{'=' * 72}", flush=True)
        print(f"[{numero}/{total}] Executando {processo.nome}", flush=True)
        print(f"Modo: {processo.modo}", flush=True)
        print(f"{'=' * 72}", flush=True)
        inicio = time.monotonic()

        try:
            resultado = subprocess.run(
                [str(python_projeto), str(caminho)],
                cwd=REPO_ROOT,
                check=False,
            )
            codigo = resultado.returncode
        except KeyboardInterrupt:
            print("\nExecucao interrompida pelo utilizador.", file=sys.stderr)
            return 130

        resultados.append((processo.nome, codigo, time.monotonic() - inicio))
        if codigo != 0 and not continuar_em_erro:
            print(f"\nERRO: {processo.nome} terminou com codigo {codigo}.", file=sys.stderr)
            break

    print(f"\n{'=' * 72}")
    print("Resumo")
    print(f"{'=' * 72}")
    for nome, codigo, duracao in resultados:
        estado = "OK" if codigo == 0 else f"FALHOU ({codigo})"
        print(f"  {estado:12} {duracao:8.1f}s  {nome}")

    return 1 if any(codigo != 0 for _, codigo, _ in resultados) else 0


def menu_interativo(
    python_projeto: Path,
    continuar_em_erro: bool = False,
    input_fn=input,
) -> int:
    while True:
        imprimir_catalogo()
        try:
            escolha = input_fn("Escolha uma opcao: ")
            processos = selecionar_processos(escolha)
        except ValueError:
            print("Opcao invalida. Escolha um numero de 0 a 8.")
            continue
        except (EOFError, KeyboardInterrupt):
            print("\nCockpit encerrado; nenhum novo processo foi iniciado.")
            return 0

        if not processos:
            print("Cockpit encerrado.")
            return 0

        codigo = executar_processos(
            processos,
            python_projeto,
            continuar_em_erro=continuar_em_erro and escolha.strip() == "8",
        )
        if codigo == 130:
            return codigo


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--simular",
        action="store_true",
        help="Mostra a ordem dos scripts sem os executar.",
    )
    parser.add_argument(
        "--continuar-em-erro",
        action="store_true",
        help="Continua as etapas seguintes mesmo se uma delas falhar.",
    )
    args = parser.parse_args()

    candidatos_python = (
        REPO_ROOT / ".venv" / "Scripts" / "python.exe",  # Windows
        REPO_ROOT / ".venv" / "bin" / "python",  # Linux/macOS
    )
    python_projeto = next(
        (caminho for caminho in candidatos_python if caminho.is_file()), None
    )
    if python_projeto is None:
        print(
            f"ERRO: a .venv do projeto nao foi encontrada em {REPO_ROOT / '.venv'}.",
            file=sys.stderr,
        )
        return 2

    caminhos = [SCRIPTS_DIR / nome for nome in SCRIPTS]
    ausentes = [str(caminho) for caminho in caminhos if not caminho.is_file()]
    if ausentes:
        print("ERRO: script(s) nao encontrado(s):", file=sys.stderr)
        for caminho in ausentes:
            print(f"  - {caminho}", file=sys.stderr)
        return 2

    print("Cockpit do Agente Alocacao")
    print(f"Python do cockpit: {sys.executable}")
    print(f"Python dos scripts: {python_projeto}")

    if args.simular:
        imprimir_catalogo()
        print("\nSimulacao concluida; nenhum script foi executado.")
        return 0

    return menu_interativo(
        python_projeto,
        continuar_em_erro=args.continuar_em_erro,
    )


if __name__ == "__main__":
    raise SystemExit(main())
