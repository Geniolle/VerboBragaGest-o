from datetime import date
from unittest.mock import Mock

import pytest

from pastoreio_orquestrador.gravacao_agenda import gravar_agenda, validar_quota_domingo
from pastoreio_orquestrador.sheets_client import SpreadsheetGuard, TentativaDeAlteracaoOriginalError


@pytest.mark.parametrize("coluna, ministro, ceia", [(3, "", "Ana"), (4, "Ana", "")])
def test_rejeita_quota_excedida_nos_dois_sentidos(coluna, ministro, ceia):
    agenda = [["DATA", "DIA DA SEMANA", "MINISTRO", "CEIA"],
              ["06/12/2026", "DOMINGO", "", ceia],
              ["13/12/2026", "DOMINGO", ministro, ""]]
    with pytest.raises(RuntimeError, match="2026-12"):
        validar_quota_domingo(agenda, [(3 if coluna == 3 else 2, coluna, "ana")],
                              {"ANA": 1}, date(2026, 10, 1))


def test_lote_unico_com_agenda_e_auditoria_em_caso_de_falha():
    guard = SpreadsheetGuard.__new__(SpreadsheetGuard)
    guard.writable_original_titles = set()
    guard.spreadsheet = Mock()
    guard.spreadsheet.worksheet.side_effect = [Mock(id=11), Mock(id=22)]
    guard.spreadsheet.batch_update.side_effect = RuntimeError("lote rejeitado")
    guard._record_write = Mock()
    with pytest.raises(RuntimeError, match="lote rejeitado"):
        guard.batch_update_cells_and_append_rows("CLAUDE_Agenda", [(2, 3, "Ana")],
                                                 "CLAUDE_Auditoria", [["run-1"]])
    requests = guard.spreadsheet.batch_update.call_args.args[0]["requests"]
    assert [next(iter(request)) for request in requests] == ["updateCells", "appendCells"]
    assert requests[0]["updateCells"]["start"] == {"sheetId": 11, "rowIndex": 1, "columnIndex": 2}
    assert requests[1]["appendCells"]["sheetId"] == 22
    guard._record_write.assert_not_called()


def test_bloqueia_auditoria_original_sem_allowlist():
    guard = SpreadsheetGuard.__new__(SpreadsheetGuard)
    guard.writable_original_titles = set()
    guard.spreadsheet = Mock()
    with pytest.raises(TentativaDeAlteracaoOriginalError):
        guard.batch_update_cells_and_append_rows("CLAUDE_Agenda", [(2, 3, "Ana")],
                                                 "LOG_AUDITORIA", [["run-1"]])
    guard.spreadsheet.worksheet.assert_not_called()


def test_gravacao_protegida_encaminha_lote_revalidado_com_auditoria():
    guard = Mock()
    agenda = [["MINISTRO", "EMAIL MINISTRO"], ["", ""]]
    guard.read_worksheet.return_value = guard.read_worksheet_formulas.return_value = agenda
    gravar_agenda(guard, "CLAUDE_Agenda", agenda, [(2, 1, "Ana"), (2, 2, "")],
                  auditoria=("CLAUDE_Auditoria", [["run-1"]]))
    guard.batch_update_cells.assert_not_called()
    guard.batch_update_cells_and_append_rows.assert_called_once_with(
        "CLAUDE_Agenda", [(2, 1, "Ana")], "CLAUDE_Auditoria", [["run-1"]])
