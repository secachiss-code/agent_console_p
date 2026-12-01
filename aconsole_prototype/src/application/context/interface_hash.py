"""Separate an implementation edit from an interface edit (I09).

Two digests answer two different invalidation questions:

* ``body_hash`` is SHA-256 over the exact source bytes. Any edit, including a
  comment or a single body statement, produces a different digest.
* ``interface_hash`` is SHA-256 over canonical JSON of the verified
  declarations. A body-only edit keeps the same digest, so a cached skeleton
  and its graph edges stay reusable. A changed annotation, default, parameter,
  export, or qualname produces a different digest.

Canonical JSON is independent of the order in which signatures are supplied:
declarations are sorted before serialization. A module whose bytes do not
parse as Python has no trustworthy interface. In that case
:func:`hashes` still returns the body digest but sets ``interface_hash`` to
``None`` instead of manufacturing a value that could match a previous hit.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple, cast

__all__ = [
    "InterfaceHashes",
    "Signature",
    "canonical_interface",
    "hashes",
]


class InterfaceHashes(NamedTuple):
    """The pair of digests kept for one file revision.

    The named-tuple shape keeps ``result.body_hash`` and tuple unpacking both
    usable. ``body`` and ``interface`` are short aliases for callers that use
    the card's vocabulary.
    """

    body_hash: str
    interface_hash: str | None

    @property
    def body(self) -> str:
        """Alias for :attr:`body_hash`."""
        return self.body_hash

    @property
    def interface(self) -> str | None:
        """Alias for :attr:`interface_hash`."""
        return self.interface_hash


@dataclass(frozen=True, slots=True, init=False)
class Signature:
    """One verified declaration that participates in the interface digest.

    The five canonical fields are ``qualname``, ``parameters``,
    ``annotations``, ``defaults``, and ``exports``. They deliberately stay
    independent of the body: changing a return statement must not touch any of
    them.

    A few common input spellings are accepted so an I02-I05 parser record or a
    hand-built test fixture can be passed without an adapter. ``signature``
    (or ``declaration``) is kept as an extra canonical field for callers that
    already have a normalized declaration string.
    """

    qualname: str
    parameters: tuple[object, ...]
    annotations: tuple[object, ...]
    defaults: tuple[object, ...]
    exports: tuple[object, ...]
    declaration: str
    valid: bool
    extras: tuple[tuple[str, object], ...]

    def __init__(
        self,
        qualname: str = "",
        parameters: object = (),
        annotations: object = (),
        defaults: object = (),
        exports: object = (),
        *,
        name: str = "",
        params: object = (),
        args: object = (),
        arguments: object = (),
        types: object = (),
        annotation: object = None,
        returns: object = None,
        return_type: object = None,
        default_values: object = (),
        exported: object = (),
        public: object = (),
        signature: str = "",
        declaration: str = "",
        valid: bool = True,
        is_valid: bool = True,
        **extra: object,
    ) -> None:
        resolved_qualname = qualname or name
        if not resolved_qualname:
            raw_qualname = extra.pop("qualname", "")
            resolved_qualname = raw_qualname if isinstance(raw_qualname, str) else ""

        parameter_items = _items(parameters)
        for alias in (params, args, arguments):
            if parameter_items:
                break
            parameter_items = _items(alias)

        annotation_items = _items(annotations)
        if not annotation_items:
            annotation_items = _items(types)
            if annotation is not None:
                annotation_items += _items(annotation)
        for returned in (returns, return_type):
            if returned is not None:
                annotation_items = _without_duplicate(annotation_items, returned)

        default_items = _items(defaults)
        if not default_items:
            default_items = _items(default_values)

        export_items = _items(exports)
        for alias in (exported, public):
            if export_items:
                break
            export_items = _items(alias)

        object.__setattr__(self, "qualname", resolved_qualname)
        object.__setattr__(self, "parameters", parameter_items)
        object.__setattr__(self, "annotations", annotation_items)
        object.__setattr__(self, "defaults", default_items)
        object.__setattr__(self, "exports", export_items)
        object.__setattr__(self, "declaration", declaration or signature)
        object.__setattr__(self, "valid", bool(valid and is_valid))
        object.__setattr__(
            self,
            "extras",
            tuple(sorted((str(key), value) for key, value in extra.items())),
        )


def hashes(
    source: bytes | str,
    signatures: tuple[Signature, ...] | None,
) -> InterfaceHashes:
    """Return ``(body_hash, interface_hash)`` for one file revision.

    ``source`` is hashed as supplied: for ``bytes`` the digest is exactly
    ``sha256(source).hexdigest()``. ``interface_hash`` is ``None`` when the
    source has no valid Python AST or when a supplied declaration is marked
    invalid, because such a revision must not be treated as an interface hit.
    """
    raw = source.encode("utf-8") if isinstance(source, str) else bytes(source)
    body_hash = hashlib.sha256(raw).hexdigest()

    declarations = () if signatures is None else tuple(signatures)
    if not _is_valid_python(raw):
        return InterfaceHashes(body_hash=body_hash, interface_hash=None)
    if any(not _signature_is_valid(signature) for signature in declarations):
        return InterfaceHashes(body_hash=body_hash, interface_hash=None)

    canonical = canonical_interface(declarations)
    interface_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return InterfaceHashes(body_hash=body_hash, interface_hash=interface_hash)


def canonical_interface(signatures: Iterable[Signature]) -> str:
    """Serialize verified declarations as deterministic canonical JSON.

    Declarations are sorted by their complete canonical form, so permuting the
    input never changes the result. Exports are sorted as a set-like list;
    parameter, annotation, and default order is preserved because it is part of
    the callable interface.
    """
    rendered = sorted(_signature_json(signature) for signature in signatures)
    return json.dumps(
        [json.loads(text) for text in rendered],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _signature_json(signature: object) -> str:
    payload, valid = _signature_payload(signature)
    if not valid:
        payload["invalid"] = True
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _signature_payload(signature: object) -> tuple[dict[str, object], bool]:
    if isinstance(signature, Signature):
        payload: dict[str, object] = {
            "qualname": signature.qualname,
            "parameters": _json_value(signature.parameters),
            "annotations": _json_value(signature.annotations),
            "defaults": _json_value(signature.defaults),
            "exports": _json_value(sorted(signature.exports, key=_stable_text)),
        }
        if signature.declaration:
            payload["declaration"] = signature.declaration
        if signature.extras:
            payload["extra"] = _json_value(dict(signature.extras))
        return payload, signature.valid

    if isinstance(signature, str):
        return {
            "qualname": "",
            "parameters": [],
            "annotations": [],
            "defaults": [],
            "exports": [],
            "declaration": signature,
        }, True

    if isinstance(signature, Mapping):
        return _mapping_payload(cast("Mapping[str, object]", signature))

    return _object_payload(signature)


def _mapping_payload(signature: Mapping[str, object]) -> tuple[dict[str, object], bool]:
    values = {str(key): value for key, value in signature.items()}
    payload: dict[str, object] = {
        "qualname": _first_text(values, "qualname", "name"),
        "parameters": _json_value(
            _first_value(values, "parameters", "params", "args", "arguments")
        ),
        "annotations": _json_value(_first_value(values, "annotations", "types", "annotation")),
        "defaults": _json_value(_first_value(values, "defaults", "default_values")),
        "exports": _json_value(
            _sorted_items(_first_value(values, "exports", "exported", "public"))
        ),
    }
    declaration = _first_text(values, "declaration", "signature")
    if declaration:
        payload["declaration"] = declaration
    known = {
        "qualname",
        "name",
        "parameters",
        "params",
        "args",
        "arguments",
        "annotations",
        "types",
        "annotation",
        "returns",
        "return_type",
        "defaults",
        "default_values",
        "exports",
        "exported",
        "public",
        "declaration",
        "signature",
        "valid",
        "is_valid",
        "id",
        "path",
        "kind",
        "start_byte",
        "end_byte",
        "start_line",
        "end_line",
    }
    extras = {key: value for key, value in values.items() if key not in known}
    if extras:
        payload["extra"] = _json_value(extras)
    returned = _first_value(values, "returns", "return_type")
    if returned is not None:
        annotations = list(_as_list(payload["annotations"]))
        annotations.append(_json_value(returned))
        payload["annotations"] = annotations
    valid = _truth(values.get("valid")) and _truth(values.get("is_valid", True))
    return payload, valid


def _object_payload(signature: object) -> tuple[dict[str, object], bool]:
    values: dict[str, object] = {}
    raw_fields = getattr(signature, "__dataclass_fields__", None)
    if isinstance(raw_fields, Mapping):
        for raw_name in cast("Mapping[str, object]", raw_fields):
            name = str(raw_name)
            values[name] = _attribute(signature, name)
    if not values:
        for name in (
            "qualname",
            "name",
            "parameters",
            "params",
            "args",
            "arguments",
            "annotations",
            "types",
            "annotation",
            "returns",
            "return_type",
            "defaults",
            "default_values",
            "exports",
            "exported",
            "public",
            "declaration",
            "signature",
            "valid",
            "is_valid",
        ):
            if hasattr(signature, name):
                values[name] = _attribute(signature, name)
    if values:
        return _mapping_payload(values)
    return {
        "qualname": "",
        "parameters": [],
        "annotations": [],
        "defaults": [],
        "exports": [],
        "declaration": repr(signature),
    }, True


def _signature_is_valid(signature: object) -> bool:
    if isinstance(signature, Signature):
        return signature.valid
    if isinstance(signature, Mapping):
        values = {str(key): value for key, value in cast("Mapping[str, object]", signature).items()}
        return _truth(values.get("valid")) and _truth(values.get("is_valid", True))
    raw_fields = getattr(signature, "__dataclass_fields__", None)
    if isinstance(raw_fields, Mapping):
        for raw_name in cast("Mapping[str, object]", raw_fields):
            name = str(raw_name)
            if name in {"valid", "is_valid"}:
                return _truth(_attribute(signature, name))
        return True
    for name in ("valid", "is_valid"):
        if hasattr(signature, name):
            return _truth(_attribute(signature, name))
    return True


def _is_valid_python(raw: bytes) -> bool:
    try:
        _ = ast.parse(raw)
    except SyntaxError, ValueError, TypeError:
        return False
    return True


def _attribute(value: object, name: str) -> object:
    return cast("object", getattr(value, name))


def _items(value: object) -> tuple[object, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)):
        return (value,)
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return tuple((str(key), item) for key, item in mapping.items())
    if isinstance(value, Iterable):
        return tuple(value)
    return (value,)


def _without_duplicate(items: tuple[object, ...], candidate: object) -> tuple[object, ...]:
    for item in items:
        if item == candidate:
            return items
    return (*items, candidate)


def _first_value(values: Mapping[str, object], *names: str) -> object:
    for name in names:
        if name in values and values[name] not in (None, (), []):
            return values[name]
    return None


def _first_text(values: Mapping[str, object], *names: str) -> str:
    value = _first_value(values, *names)
    return value if isinstance(value, str) else ""


def _truth(value: object) -> bool:
    return False if value is None else bool(value)


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return list(cast("list[object]", value))
    if value is None:
        return []
    return [value]


def _sorted_items(value: object) -> tuple[object, ...]:
    return tuple(sorted(_items(value), key=_stable_text))


def _stable_text(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(_json_value(value), ensure_ascii=False, sort_keys=True)


def _json_value(value: object) -> object:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return {
            str(key): _json_value(item)
            for key, item in sorted(
                mapping.items(),
                key=lambda pair: _stable_text(pair[0]),
            )
        }
    if isinstance(value, (set, frozenset)):
        items = cast("Iterable[object]", value)
        return [_json_value(item) for item in sorted(items, key=_stable_text)]
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in cast("Iterable[object]", value)]
    if isinstance(value, Signature):
        return _signature_payload(value)[0]
    return repr(value)
