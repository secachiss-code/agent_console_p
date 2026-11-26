from __future__ import annotations

import ast
from pathlib import Path
from typing import TypeGuard

from contracts.contract_specs_dto import EnumSpec, FieldSpec, StructSpec

type Schema = dict[str, object]

_SCALARS: dict[str, tuple[str, Schema]] = {
    "str": ("string", {"type": "string"}),
    "int": ("number", {"type": "integer"}),
    "float": ("number", {"type": "number"}),
    "bool": ("boolean", {"type": "boolean"}),
}


def parse_contract_file(path: Path) -> tuple[tuple[StructSpec, ...], tuple[EnumSpec, ...]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    enums = tuple(_enum(node) for node in tree.body if _is_str_enum(node))
    enum_names = {item.name for item in enums}
    structs = tuple(_struct(node, enum_names) for node in tree.body if _is_struct(node))
    return structs, enums


def _is_struct(node: ast.stmt) -> TypeGuard[ast.ClassDef]:
    if not isinstance(node, ast.ClassDef):
        return False
    for base in node.bases:
        if isinstance(base, ast.Attribute) and base.attr == "Struct":
            return True
        if isinstance(base, ast.Name) and base.id == "Struct":
            return True
    return False


def _is_str_enum(node: ast.stmt) -> TypeGuard[ast.ClassDef]:
    if not isinstance(node, ast.ClassDef):
        return False
    return any(isinstance(base, ast.Name) and base.id == "StrEnum" for base in node.bases)


def _enum(node: ast.ClassDef) -> EnumSpec:
    values: list[str] = []
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant):
            if isinstance(stmt.value.value, str):
                values.append(stmt.value.value)
    return EnumSpec(name=node.name, values=tuple(values))


def _struct(node: ast.ClassDef, enum_names: set[str]) -> StructSpec:
    fields: list[FieldSpec] = []
    for stmt in node.body:
        if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
            continue
        ts, schema = _type_expr(stmt.annotation, enum_names)
        fields.append(
            FieldSpec(
                name=stmt.target.id,
                ts=ts,
                schema=schema,
                required=not _has_default(stmt),
            )
        )
    return StructSpec(name=node.name, fields=tuple(fields))


def _has_default(stmt: ast.AnnAssign) -> bool:
    return getattr(stmt, "value", None) is not None


def _type_expr(node: ast.expr, enum_names: set[str]) -> tuple[str, Schema]:
    parts = _union_parts(node)
    if len(parts) > 1:
        rendered = [_type_expr(part, enum_names) for part in parts]
        options: list[object] = [item[1] for item in rendered]
        return " | ".join(item[0] for item in rendered), {"anyOf": options}
    part = parts[0]
    if isinstance(part, ast.Constant) and part.value is None:
        return "null", {"type": "null"}
    if isinstance(part, ast.Name):
        if part.id in _SCALARS:
            return _SCALARS[part.id]
        if part.id in enum_names or part.id[:1].isupper():
            return part.id, {"$ref": f"#/$defs/{part.id}"}
        raise ValueError(f"Unsupported annotation name '{part.id}'")
    if isinstance(part, ast.Subscript) and isinstance(part.value, ast.Name):
        return _subscript(part, enum_names)
    raise ValueError(f"Unsupported annotation {ast.dump(part)}")


def _union_parts(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _union_parts(node.left) + _union_parts(node.right)
    return [node]


def _subscript(node: ast.Subscript, enum_names: set[str]) -> tuple[str, Schema]:
    if not isinstance(node.value, ast.Name):
        raise ValueError("generic annotation must be a name")
    if node.value.id == "tuple":
        return _tuple(node.slice, enum_names)
    if node.value.id in {"list", "Sequence"}:
        item_ts, item_schema = _type_expr(node.slice, enum_names)
        return f"readonly {item_ts}[]", {"type": "array", "items": item_schema}
    if node.value.id == "dict":
        if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
            raise ValueError("dict annotation needs two parameters")
        value_ts, value_schema = _type_expr(node.slice.elts[1], enum_names)
        return (
            f"{{ readonly [key: string]: {value_ts} }}",
            {"type": "object", "additionalProperties": value_schema},
        )
    raise ValueError(f"Unsupported generic '{node.value.id}'")


def _tuple(slice_node: ast.expr, enum_names: set[str]) -> tuple[str, Schema]:
    if isinstance(slice_node, ast.Tuple):
        elements = list(slice_node.elts)
        if elements and _is_ellipsis(elements[-1]):
            item_ts, item_schema = _type_expr(elements[0], enum_names)
            return f"readonly {item_ts}[]", {"type": "array", "items": item_schema}
        rendered = [_type_expr(element, enum_names) for element in elements]
        items: list[object] = [item[1] for item in rendered]
        ts = "[" + ", ".join(item[0] for item in rendered) + "]"
        return ts, {"type": "array", "prefixItems": items}
    item_ts, item_schema = _type_expr(slice_node, enum_names)
    return f"readonly {item_ts}[]", {"type": "array", "items": item_schema}


def _is_ellipsis(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis
