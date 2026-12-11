from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ProcessDefinition:
    id: str
    name: str
    version: str
    description: str
    enabled: bool
    schedule: str | None = None
    write_capable: bool = False


class ProcessRegistry:
    def __init__(self) -> None:
        self._items: dict[str, ProcessDefinition] = {}

    def register(self, definition: ProcessDefinition) -> None:
        if definition.id in self._items:
            raise ValueError(f"Processo duplicado: {definition.id}")
        self._items[definition.id] = definition

    def get(self, process_id: str) -> ProcessDefinition | None:
        return self._items.get(process_id)

    def all(self) -> list[dict[str, object]]:
        return [asdict(item) for item in self._items.values()]


def build_registry(membresia_enabled: bool, reconciliation_enabled: bool) -> ProcessRegistry:
    registry = ProcessRegistry()
    registry.register(ProcessDefinition("PROCESS_MEMBRESIA", "Membresia", "1.0.0", "Membresia -> BP SERVICE com regras existentes de identidade", membresia_enabled, write_capable=True))
    registry.register(ProcessDefinition("PROCESS_MEMBRESIA_DEPARTMENTS", "Vínculos Departamentais Membresia", "1.0.0", "BP SERVICE -> BP AUTORITY / BP ALGORITIMO por entidade", membresia_enabled, write_capable=True))
    registry.register(ProcessDefinition("PROCESS_MEMBRESIA_REVIEW", "Revisão e Quarentena Membresia", "1.0.0", "Auditoria de exclusões ou registros ambíguos", membresia_enabled, write_capable=False))
    registry.register(ProcessDefinition("PROCESS_MEMBRESIA_RECONCILIATION", "Reconciliação Membresia", "1.0.0", "BP SERVICE -> BP AUTORITY/BP ALGORITIMO/BP COLABORADOR", reconciliation_enabled, "*/10 * * * *", True))
    return registry

