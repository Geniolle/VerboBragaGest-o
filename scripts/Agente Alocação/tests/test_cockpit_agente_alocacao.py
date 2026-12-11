from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "cockpit_preencher_claude.py"
SPEC = spec_from_file_location("cockpit_agente_alocacao", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
cockpit = module_from_spec(SPEC)
sys.modules[SPEC.name] = cockpit
SPEC.loader.exec_module(cockpit)


def test_catalogo_contem_os_sete_processos_primarios_na_ordem_segura():
    assert [(p.nome, p.modo, p.script) for p in cockpit.PROCESSOS] == [
        (
            "Sincronizar BP SERVICE -> CLAUDE_BP ALGORITIMO",
            "DRY-RUN",
            "passo1_sincronizar_bp_service.py",
        ),
        ("Checklist pre-alocacao", "READ-ONLY", "checklist_pre_alocacao.py"),
        (
            "Preencher MINISTRO - domingo",
            "CLAUDE_*",
            "preencher_claude_appanualglobal_domingo.py",
        ),
        (
            "Preencher MINISTRO - quarta-feira",
            "CLAUDE_*",
            "preencher_claude_appanualglobal_quarta.py",
        ),
        (
            "Preencher AUXILIAR - domingo",
            "CLAUDE_*",
            "preencher_claude_appanualglobal_auxiliar_domingo.py",
        ),
        (
            "Preencher AUXILIAR - quarta-feira",
            "CLAUDE_*",
            "preencher_claude_appanualglobal_auxiliar_quarta.py",
        ),
        (
            "Preencher CEIA - domingo",
            "CLAUDE_*",
            "preencher_claude_appanualglobal_ceia.py",
        ),
    ]


@pytest.mark.parametrize("escolha, indices", [("1", [0]), ("7", [6]), ("8", [0, 1, 6, 2, 3, 4, 5]), ("0", [])])
def test_selecionar_processos(escolha, indices):
    assert cockpit.selecionar_processos(escolha) == tuple(
        cockpit.PROCESSOS[i] for i in indices
    )


def test_selecionar_processos_rejeita_opcao_invalida():
    with pytest.raises(ValueError, match="Opcao invalida"):
        cockpit.selecionar_processos("99")


def test_executar_processos_executa_somente_a_escolha(monkeypatch):
    chamadas = []

    def fake_run(comando, **kwargs):
        chamadas.append((comando, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(cockpit.subprocess, "run", fake_run)
    processo = cockpit.PROCESSOS[2]

    assert cockpit.executar_processos((processo,), Path("python.exe")) == 0
    assert chamadas == [
        (
            ["python.exe", str(cockpit.SCRIPTS_DIR / processo.script)],
            {"cwd": cockpit.REPO_ROOT, "check": False},
        )
    ]


def test_executar_todos_para_no_primeiro_erro(monkeypatch):
    retornos = iter((0, 2, 0))
    chamadas = []

    def fake_run(comando, **kwargs):
        chamadas.append(comando)
        return SimpleNamespace(returncode=next(retornos))

    monkeypatch.setattr(cockpit.subprocess, "run", fake_run)

    assert cockpit.executar_processos(cockpit.PROCESSOS[:3], Path("python.exe")) == 1
    assert [Path(c[1]).name for c in chamadas] == [
        cockpit.PROCESSOS[0].script,
        cockpit.PROCESSOS[1].script,
    ]


def test_executar_todos_pode_continuar_em_erro(monkeypatch):
    retornos = iter((0, 2, 0))
    chamadas = []

    def fake_run(comando, **kwargs):
        chamadas.append(comando)
        return SimpleNamespace(returncode=next(retornos))

    monkeypatch.setattr(cockpit.subprocess, "run", fake_run)

    assert (
        cockpit.executar_processos(
            cockpit.PROCESSOS[:3], Path("python.exe"), continuar_em_erro=True
        )
        == 1
    )
    assert [Path(c[1]).name for c in chamadas] == [p.script for p in cockpit.PROCESSOS[:3]]


def test_menu_rejeita_opcao_invalida_e_permite_sair(monkeypatch, capsys):
    escolhas = iter(("99", "0"))
    monkeypatch.setattr(
        cockpit,
        "executar_processos",
        lambda *args, **kwargs: pytest.fail("nao deveria executar"),
    )

    assert cockpit.menu_interativo(Path("python.exe"), input_fn=lambda _: next(escolhas)) == 0
    assert "Opcao invalida" in capsys.readouterr().out


@pytest.mark.parametrize("erro", [EOFError, KeyboardInterrupt])
def test_menu_encerra_sem_executar_em_eof_ou_ctrl_c(monkeypatch, erro):
    monkeypatch.setattr(
        cockpit,
        "executar_processos",
        lambda *args, **kwargs: pytest.fail("nao deveria executar"),
    )

    def interromper(_):
        raise erro

    assert cockpit.menu_interativo(Path("python.exe"), input_fn=interromper) == 0


def test_menu_executa_escolha_individual_e_volta_ao_menu(monkeypatch):
    escolhas = iter(("3", "0"))
    executados = []

    def fake_executar(processos, python_projeto, continuar_em_erro=False):
        executados.append((processos, python_projeto, continuar_em_erro))
        return 0

    monkeypatch.setattr(cockpit, "executar_processos", fake_executar)

    assert cockpit.menu_interativo(Path("python.exe"), input_fn=lambda _: next(escolhas)) == 0
    assert executados == [((cockpit.PROCESSOS[2],), Path("python.exe"), False)]


def test_menu_ctrl_c_durante_processo_encerra_sem_novo_prompt(monkeypatch):
    prompts = 0

    def escolher_uma_vez(_):
        nonlocal prompts
        prompts += 1
        if prompts > 1:
            pytest.fail("nao deve pedir nova escolha apos Ctrl+C")
        return "3"

    monkeypatch.setattr(
        cockpit.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt),
    )

    assert cockpit.menu_interativo(Path("python.exe"), input_fn=escolher_uma_vez) == 130
    assert prompts == 1


@pytest.fixture
def python_do_projeto(monkeypatch, tmp_path):
    python = tmp_path / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(cockpit, "REPO_ROOT", tmp_path)
    return python


def test_main_simular_lista_catalogo_sem_input_ou_execucao(monkeypatch, capsys, python_do_projeto):
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), "--simular"])
    monkeypatch.setattr(
        "builtins.input", lambda _: pytest.fail("--simular nao deve pedir escolha")
    )
    monkeypatch.setattr(
        cockpit.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("--simular nao deve executar"),
    )

    assert cockpit.main() == 0
    saida = capsys.readouterr().out
    for processo in cockpit.PROCESSOS:
        assert processo.nome in saida
        assert processo.script in saida
    assert "8. [SEQUENCIAL] Executar todos na ordem segura" in saida


def test_main_sem_argumentos_abre_menu_interativo(monkeypatch, python_do_projeto):
    chamadas = []
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH)])
    monkeypatch.setattr(
        cockpit.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("main nao deve executar antes do menu"),
    )

    def fake_menu(python_projeto, continuar_em_erro=False):
        chamadas.append((python_projeto, continuar_em_erro))
        return 0

    monkeypatch.setattr(cockpit, "menu_interativo", fake_menu)

    assert cockpit.main() == 0
    assert chamadas == [(python_do_projeto, False)]
