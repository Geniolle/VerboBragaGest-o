from pathlib import Path
from runpy import run_path
from types import SimpleNamespace


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = REPO_ROOT / "scripts" / "Agente Alocação"


def _carregar(nome: str):
    caminho = SCRIPTS_DIR / f"{nome}.py"
    return SimpleNamespace(**run_path(str(caminho)))


def test_cockpit_resolve_raiz_e_pasta_de_scripts():
    cockpit = _carregar("cockpit_preencher_claude")

    assert cockpit.REPO_ROOT == REPO_ROOT
    assert cockpit.SCRIPTS_DIR == SCRIPTS_DIR


def test_checklist_resolve_grupos_validados_movido():
    checklist = _carregar("checklist_pre_alocacao")

    assert checklist.REPO_ROOT == REPO_ROOT
    assert checklist.GRUPOS_VALIDADOS_PATH == (
        REPO_ROOT / "scripts" / "Agente Alocação" / "docs" / "GRUPOS_VALIDADOS.md"
    )


def test_inspecao_excluse_preserva_saida_scratch_na_raiz():
    inspecao = _carregar("inspecionar_excluse_log")

    assert inspecao.OUT == (
        REPO_ROOT / "scratch" / "amostras" / "excluse_log_conf.json"
    )
