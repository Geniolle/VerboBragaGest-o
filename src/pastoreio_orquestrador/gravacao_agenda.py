"""Proteções comuns à gravação dos preenchimentos de agenda."""

from datetime import date
from copy import deepcopy

from .carregamento import contar_ocorrencias_mensais_por_colaborador
from .sheets_client import SpreadsheetGuard


def validar_datas_unicas(linhas: list[tuple[int, date, str]]) -> None:
    linhas_por_data: dict[date, int] = {}
    for indice, dia, _ in linhas:
        linha = indice + 1
        if dia in linhas_por_data:
            raise ValueError(f"Data duplicada {dia} nas linhas {linhas_por_data[dia]} e {linha}.")
        linhas_por_data[dia] = linha


def validar_quota_domingo(agenda, updates, limites, data_corte):
    """Rejeita aumentos de participação acima da quota mensal de Ministro."""
    projetada = deepcopy(agenda)
    for linha, coluna, valor in updates:
        row = projetada[linha - 1]
        row.extend([""] * (coluna - len(row)))
        row[coluna - 1] = valor
    nomes = {nome: nome for nome in limites}
    antes, depois = (
        contar_ocorrencias_mensais_por_colaborador(
            dados, "DOMINGO", ("CEIA", "MINISTRO"), nomes,
            data_corte_historico=data_corte,
        )
        for dados in (agenda, projetada)
    )
    for nome, limite in limites.items():
        for mes, total in depois.get(nome, {}).items():
            if total > max(limite, antes.get(nome, {}).get(mes, 0)):
                raise RuntimeError(
                    f"Quota CEIA + MINISTRO excedida em {mes}: {nome} ({total}/{limite})."
                )


def gravar_agenda(
    guard: SpreadsheetGuard,
    titulo: str,
    agenda: list[list[str]],
    updates: list[tuple[int, int, str]],
    *,
    auditoria: tuple[str, list[list[str]]] | None = None,
) -> int:
    lote = [(linha, coluna, valor) for linha, coluna, valor in updates if valor]
    if not lote:
        return 0
    if len({(linha, coluna) for linha, coluna, _ in lote}) != len(lote):
        raise RuntimeError("Destino repetido no lote de preenchimento.")

    formulas = guard.read_worksheet_formulas(titulo)
    atual = guard.read_worksheet(titulo, force_refresh=True)
    if atual != agenda:
        raise RuntimeError("A agenda mudou desde a leitura inicial. Execute novamente.")

    for linha, coluna, _ in lote:
        for dados in (atual, formulas):
            if linha <= len(dados) and coluna <= len(dados[linha - 1]):
                if dados[linha - 1][coluna - 1] != "":
                    raise RuntimeError(f"Célula preenchida na linha {linha}, coluna {coluna}. Lote cancelado.")

    # shortcut: a API não oferece escrita condicional atómica; coordene os
    # escritores se a agenda puder receber edições durante a gravação.
    if auditoria:
        guard.batch_update_cells_and_append_rows(titulo, lote, *auditoria)
    else:
        guard.batch_update_cells(titulo, lote)
    return len(lote)
