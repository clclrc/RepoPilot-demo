from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from app.memory.models import ACTIVATION_STAGES, MEMORY_LAYERS, RISK_LEVELS, MemoryEntry


class MemoryCatalogError(RuntimeError):
    """Raised when memory catalog files are invalid."""


class MemoryCatalog:
    def __init__(self, root_dir: Path):
        self._root_dir = root_dir
        self._memory_dir = root_dir / "memory"
        self._entries = self._load_entries()
        self._by_layer = self._index_by_layer(self._entries)

    @property
    def entries(self) -> list[MemoryEntry]:
        return list(self._entries)

    def entries_for_layer(self, layer: str) -> list[MemoryEntry]:
        return list(self._by_layer.get(layer, []))

    def _load_entries(self) -> list[MemoryEntry]:
        entries: list[MemoryEntry] = []
        seen_ids: set[str] = set()
        for layer in sorted(MEMORY_LAYERS):
            layer_dir = self._memory_dir / layer
            if not layer_dir.exists():
                continue
            for path in sorted(layer_dir.glob("*.json")):
                payload = json.loads(path.read_text(encoding="utf-8"))
                raw_entries = payload.get("entries", [])
                if not isinstance(raw_entries, list):
                    raise MemoryCatalogError(f"{path} must contain an 'entries' list.")
                for raw_entry in raw_entries:
                    entry = self._build_entry(raw_entry, layer, path)
                    if entry.id in seen_ids:
                        raise MemoryCatalogError(f"Duplicate memory entry id: {entry.id}")
                    seen_ids.add(entry.id)
                    entries.append(entry)
        return sorted(entries, key=lambda item: (item.layer, item.priority, item.id))

    @staticmethod
    def _index_by_layer(entries: list[MemoryEntry]) -> dict[str, list[MemoryEntry]]:
        indexed: dict[str, list[MemoryEntry]] = defaultdict(list)
        for entry in entries:
            indexed[entry.layer].append(entry)
        return indexed

    @staticmethod
    def _build_entry(payload: dict, layer: str, path: Path) -> MemoryEntry:
        entry_layer = str(payload.get("layer", layer))
        if entry_layer not in MEMORY_LAYERS:
            raise MemoryCatalogError(f"{path} contains unknown memory layer: {entry_layer}")
        activation_stage = str(payload.get("activation_stage", "planner")).strip()
        if activation_stage not in ACTIVATION_STAGES:
            raise MemoryCatalogError(
                f"{path} entry {payload.get('id', '')} has unknown activation_stage: {activation_stage}"
            )
        risk_level = str(payload.get("risk_level", "low")).strip()
        if risk_level not in RISK_LEVELS:
            raise MemoryCatalogError(
                f"{path} entry {payload.get('id', '')} has unknown risk_level: {risk_level}"
            )
        entry_id = str(payload.get("id", "")).strip()
        title = str(payload.get("title", "")).strip()
        trigger = payload.get("trigger", {})
        if not entry_id or not title:
            raise MemoryCatalogError(f"{path} entries require non-empty 'id' and 'title'.")
        if not isinstance(trigger, dict):
            raise MemoryCatalogError(f"{path} entry {entry_id} has invalid 'trigger'.")
        return MemoryEntry(
            id=entry_id,
            layer=entry_layer,
            title=title,
            task_types=[str(item) for item in payload.get("task_types", [])],
            subsystems=[str(item) for item in payload.get("subsystems", [])],
            trigger={
                str(key): [str(item) for item in value]
                for key, value in trigger.items()
                if isinstance(value, list)
            },
            priority=int(payload.get("priority", 100)),
            suggested_files=[str(item) for item in payload.get("suggested_files", [])],
            search_queries=[str(item) for item in payload.get("search_queries", [])],
            planner_hints=[str(item) for item in payload.get("planner_hints", [])],
            retry_hints=[str(item) for item in payload.get("retry_hints", [])],
            constraints={
                str(key): value for key, value in payload.get("constraints", {}).items()
            }
            if isinstance(payload.get("constraints", {}), dict)
            else {},
            task_family=str(payload.get("task_family", "")).strip(),
            activation_stage=activation_stage,
            risk_level=risk_level,
            requires_evidence=bool(payload.get("requires_evidence", False)),
            positive_evidence=[str(item) for item in payload.get("positive_evidence", [])],
            negative_evidence=[str(item) for item in payload.get("negative_evidence", [])],
            blocked_task_types=[str(item) for item in payload.get("blocked_task_types", [])],
        )
