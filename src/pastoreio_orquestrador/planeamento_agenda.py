"""Planeamento comum dos preenchimentos, sem acesso ao Google Sheets."""

from collections.abc import Callable, Iterable
from datetime import date

from .models import DecisaoAlocacao


def delimitar_blocos(
    datas: list[date], delimitar: Callable[[list[date]], list[date]],
) -> list[list[date]]:
    blocos = []
    restantes = datas
    while restantes:
        bloco = delimitar(restantes)
        if not bloco:
            break
        blocos.append(bloco)
        restantes = [dia for dia in restantes if dia > bloco[-1]]
    return blocos


def planear_celulas(
    decisoes: Iterable[DecisaoAlocacao],
    valor_por_data: dict[date, str],
    colunas: tuple[int, int],
    emails: dict[str, str],
    *,
    recados: tuple[int, int] | None = None,
    nomes_recados: set[str] | None = None,
    data_corte: date | None = None,
) -> list[tuple[int, int, str]]:
    """Converte decisões em células, com índices de entrada baseados em zero."""
    updates = []
    for decisao in decisoes:
        dia = decisao.slot.data
        if data_corte is not None and dia < data_corte:
            raise RuntimeError(f"Tentativa de escrever data anterior ao corte: {dia}")
        if valor_por_data[dia]:
            print(f"  {dia} -> já preenchida na agenda")
            continue
        linha = decisao.slot.row_index + 1
        vencedor = decisao.vencedor
        nome = vencedor if vencedor is not None else "SEM ALOCAÇÃO"
        email = emails.get(vencedor.strip().upper(), "") if vencedor is not None else ""
        updates.append((linha, colunas[0] + 1, nome))
        if email:
            updates.append((linha, colunas[1] + 1, email))
        if recados and nomes_recados and vencedor in nomes_recados:
            updates.append((linha, recados[0] + 1, nome))
            if email:
                updates.append((linha, recados[1] + 1, email))
        print(f"  {dia} -> {nome} ({decisao.motivo}) (linha {linha})")
    return updates
