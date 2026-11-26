from __future__ import annotations

import json
from pathlib import Path

from contracts.annotation_parser import parse_contract_file
from contracts.contract_specs_dto import EnumSpec, StructSpec


class LeanSchema:
    """Compact JSON Schema for contract structs. Titles and drafts are omitted."""

    @staticmethod
    def document(root: Path | None = None) -> dict[str, object]:
        structs, enums = _load(root)
        defs: dict[str, object] = {}
        for enum in enums:
            defs[enum.name] = {"type": "string", "enum": list(enum.values)}
        for struct in structs:
            defs[struct.name] = _struct_schema(struct)
        return {"$defs": defs}

    @staticmethod
    def encoded_size(root: Path | None = None) -> int:
        payload = json.dumps(LeanSchema.document(root), sort_keys=True, separators=(",", ":"))
        return len(payload.encode("utf-8"))


def _load(root: Path | None) -> tuple[tuple[StructSpec, ...], tuple[EnumSpec, ...]]:
    package = root or Path(__file__).resolve().parent
    structs: list[StructSpec] = []
    enums: list[EnumSpec] = []
    for path in sorted(package.glob("*_dto.py")):
        file_structs, file_enums = parse_contract_file(path)
        structs.extend(file_structs)
        enums.extend(file_enums)
    for path in sorted(package.glob("*_enum.py")):
        _structs, file_enums = parse_contract_file(path)
        enums.extend(file_enums)
    return tuple(structs), tuple(enums)


def _struct_schema(struct: StructSpec) -> dict[str, object]:
    properties: dict[str, object] = {}
    required: list[str] = []
    for field in struct.fields:
        properties[field.name] = field.schema
        if field.required:
            required.append(field.name)
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }
