from datetime import date
from types import SimpleNamespace

import pytest

from pastoreio_orquestrador.planeamento_agenda import delimitar_blocos, planear_celulas


def test_blocos_respeitam_delimitador_de_cada_grupo():
    datas = [date(2027, 1, dia) for dia in (3, 10, 17)]
    assert delimitar_blocos(datas, lambda pendentes: pendentes[:2]) == [datas[:2], datas[2:]]
    assert delimitar_blocos(datas, lambda _: []) == []


@pytest.mark.parametrize("ocupado, vencedor, recados, esperado", [
    ("Manual", "Ana", True, []),
    ("", "Ana", False, [(3, 2, "Ana"), (3, 4, "ana@example.invalid")]),
    ("", "Ana", True, [(3, 2, "Ana"), (3, 4, "ana@example.invalid"),
                      (3, 6, "Ana"), (3, 8, "ana@example.invalid")]),
    ("", None, True, [(3, 2, "SEM ALOCAÇÃO")]),
])
def test_planeamento_preserva_destinos_e_vagas(ocupado, vencedor, recados, esperado):
    dia = date(2027, 1, 3)
    decisao = SimpleNamespace(
        slot=SimpleNamespace(data=dia, row_index=2), vencedor=vencedor, motivo="teste",
    )
    assert planear_celulas(
        [decisao], {dia: ocupado}, (1, 3), {"ANA": "ana@example.invalid"},
        recados=(5, 7) if recados else None, nomes_recados={"Ana"},
    ) == esperado
    with pytest.raises(RuntimeError, match="anterior ao corte"):
        planear_celulas([decisao], {dia: ocupado}, (1, 3), {}, data_corte=date(2027, 2, 1))
