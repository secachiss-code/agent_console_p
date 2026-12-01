"""I09: a body edit keeps the interface hash, a signature edit changes it."""

from __future__ import annotations

import hashlib
import json

from application.context.interface_hash import (
    InterfaceHashes,
    Signature,
    hashes,
)

BASE = """def greet(
    name: str,
    *,
    loud: bool = False,
) -> str:
    return name.upper() if loud else name
"""

BODY_EDIT = """def greet(
    name: str,
    *,
    loud: bool = False,
) -> str:
    return name.strip()
"""

SIGNATURE_EDIT = """def greet(
    name: bytes,
    *,
    loud: bool = False,
) -> str:
    return name.upper() if loud else name
"""

BROKEN = """def greet(
    name: str,
):
return name
"""

BASE_SIGNATURES = (
    Signature(
        qualname="greet",
        parameters=("name: str", "*", "loud: bool = False"),
        annotations=("name: str", "loud: bool", "return: str"),
        defaults=(None, False),
        exports=("greet",),
    ),
)

SIGNATURE_EDIT_SIGNATURES = (
    Signature(
        qualname="greet",
        parameters=("name: bytes", "*", "loud: bool = False"),
        annotations=("name: bytes", "loud: bool", "return: str"),
        defaults=(None, False),
        exports=("greet",),
    ),
)

HELPER_SIGNATURES = (
    *BASE_SIGNATURES,
    Signature(
        qualname="helper",
        parameters=("value: int",),
        annotations=("value: int", "return: int"),
        defaults=(None,),
        exports=("helper",),
    ),
)


def _raw(source: str) -> bytes:
    return source.encode("utf-8")


def test_body_hash_is_sha256_of_the_raw_bytes() -> None:
    result = hashes(_raw(BASE), BASE_SIGNATURES)

    assert isinstance(result, InterfaceHashes)
    assert result.body_hash == hashlib.sha256(_raw(BASE)).hexdigest()
    assert result.body == result.body_hash
    assert result.interface == result.interface_hash
    assert result.interface_hash is not None
    assert len(result.interface_hash) == 64
    assert result[0] == result.body_hash
    assert result[1] == result.interface_hash


def test_canonical_interface_is_stable_json() -> None:
    result = hashes(_raw(BASE), BASE_SIGNATURES)
    expected = hashlib.sha256(
        json.dumps(
            [
                {
                    "annotations": ["name: str", "loud: bool", "return: str"],
                    "defaults": [None, False],
                    "exports": ["greet"],
                    "parameters": ["name: str", "*", "loud: bool = False"],
                    "qualname": "greet",
                }
            ],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    assert result.interface_hash == expected


def test_a_body_edit_changes_only_the_body_hash() -> None:
    base = hashes(_raw(BASE), BASE_SIGNATURES)
    edited = hashes(_raw(BODY_EDIT), BASE_SIGNATURES)

    assert edited.body_hash != base.body_hash
    assert edited.interface_hash == base.interface_hash


def test_a_signature_edit_changes_both_hashes() -> None:
    base = hashes(_raw(BASE), BASE_SIGNATURES)
    edited = hashes(_raw(SIGNATURE_EDIT), SIGNATURE_EDIT_SIGNATURES)

    assert edited.body_hash != base.body_hash
    assert edited.interface_hash != base.interface_hash


def test_reordering_signatures_does_not_change_the_interface() -> None:
    first = hashes(_raw(BASE), HELPER_SIGNATURES)
    second = hashes(_raw(BASE), tuple(reversed(HELPER_SIGNATURES)))

    assert first.body_hash == second.body_hash
    assert first.interface_hash == second.interface_hash
    assert first.interface_hash is not None


def test_invalid_ast_never_produces_an_interface_hash() -> None:
    valid = hashes(_raw(BASE), BASE_SIGNATURES)
    broken = hashes(_raw(BROKEN), BASE_SIGNATURES)

    assert broken.body_hash == hashlib.sha256(_raw(BROKEN)).hexdigest()
    assert broken.body_hash != valid.body_hash
    assert broken.interface_hash is None
    assert broken.interface_hash != valid.interface_hash
