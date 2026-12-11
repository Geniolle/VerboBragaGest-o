from datetime import date
from pathlib import Path
from runpy import run_path
from unittest.mock import Mock

import pytest

from pastoreio_orquestrador.gravacao_agenda import gravar_agenda, validar_datas_unicas


@pytest.mark.parametrize("sufixo", ["domingo", "quarta", "auxiliar_domingo", "auxiliar_quarta", "ceia"])
def test_preenchimento_usa_protecoes_comuns(sufixo):
    caminho = Path(__file__).resolve().parents[1] / f"preencher_claude_appanualglobal_{sufixo}.py"
    script = run_path(str(caminho))
    assert script["gravar_agenda"] is gravar_agenda
    assert script["validar_datas_unicas"] is validar_datas_unicas
    assert {"gravar_agenda", "validar_datas_unicas"} <= set(script["main"].__code__.co_names)


def test_datas_duplicadas_rejeitadas_antes_do_mapeamento():
    dia = date(2027, 1, 3)
    with pytest.raises(ValueError, match="2027-01-03"):
        validar_datas_unicas([(1, dia, "Existente"), (2, dia, "")])


@pytest.mark.parametrize("ocupada", [1, 2, 3, 4])
def test_lote_aborta_quando_qualquer_campo_destino_esta_preenchido(ocupada):
    guard = Mock()
    agenda = [["AUXILIAR", "EMAIL AUXILIAR", "RECADOS", "EMAIL RECADOS"], [""] * 4]
    agenda[1][ocupada - 1] = "Existente"
    guard.read_worksheet.return_value = agenda
    guard.read_worksheet_formulas.return_value = agenda
    with pytest.raises(RuntimeError, match="preenchida"):
        gravar_agenda(guard, "CLAUDE_Agenda", agenda, [(2, c, "Novo") for c in range(1, 5)])
    guard.batch_update_cells.assert_not_called()


@pytest.mark.parametrize("atual", [
    [["DATA", "EMAIL CEIA"], ["03/01/2027", "Editado"]],
    [["DATA", "EMAIL CEIA"], ["10/01/2027", ""]],
    [["EMAIL CEIA", "DATA"], ["", "03/01/2027"]],
])
def test_releitura_fresca_aborta_se_a_agenda_mudou(atual):
    guard = Mock()
    guard.read_worksheet.return_value = atual
    with pytest.raises(RuntimeError, match="mudou"):
        gravar_agenda(guard, "CLAUDE_Agenda", [["DATA", "EMAIL CEIA"], ["03/01/2027"]],
                      [(2, 2, "Novo")])
    guard.read_worksheet.assert_called_once_with("CLAUDE_Agenda", force_refresh=True)
    guard.batch_update_cells.assert_not_called()


def test_so_grava_valores_nao_vazios_em_celulas_vazias():
    guard = Mock()
    agenda = [["CEIA", "EMAIL CEIA"], ["", "Existente"]]
    guard.read_worksheet.return_value = agenda
    guard.read_worksheet_formulas.return_value = agenda
    assert gravar_agenda(guard, "CLAUDE_Agenda", agenda,
                        [(2, 1, "SEM ALOCAÇÃO"), (2, 2, "")]) == 1
    guard.batch_update_cells.assert_called_once_with("CLAUDE_Agenda", [(2, 1, "SEM ALOCAÇÃO")])


def test_preserva_formula_que_parece_vazia():
    guard = Mock()
    agenda = [["CEIA"], [""]]
    guard.read_worksheet.return_value = agenda
    guard.read_worksheet_formulas.return_value = [["CEIA"], ['=""']]
    with pytest.raises(RuntimeError, match="preenchida"):
        gravar_agenda(guard, "CLAUDE_Agenda", agenda, [(2, 1, "Novo")])
    guard.batch_update_cells.assert_not_called()


def test_rejeita_destino_repetido_no_lote():
    guard = Mock()
    with pytest.raises(RuntimeError, match="repetido"):
        gravar_agenda(guard, "CLAUDE_Agenda", [["CEIA"], [""]], [(2, 1, "A"), (2, 1, "B")])
    guard.batch_update_cells.assert_not_called()
