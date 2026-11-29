"""I08: keep the target whole and collapse a neighbor's function bodies."""

from __future__ import annotations

import ast

import pytest

from infrastructure.ast.ast_compressor import (
    InvalidPythonModule,
    ParsedPythonModule,
    compress,
)

LEAF = '''"""Leaf helpers."""
from __future__ import annotations

from functools import cache


@cache
async def greet(
    name: str,
    *,
    loud: bool = False,
) -> str:
    """Return a greeting.

    The docstring survives skeletonization.
    """
    return f"HELLO-BODY-LITERAL:{name.upper() if loud else name}"
'''

MAIN = '''from .leaf import greet


def run(
    name: str,
    *,
    loud: bool = False,
) -> str:
    """Call the leaf helper."""
    return greet(name, loud=loud)  # MAIN-BODY-LITERAL
'''

BROKEN = """import os


def broken():
return 1
"""


def test_target_at_distance_zero_is_the_original_source() -> None:
    leaf = ParsedPythonModule.parse("pkg/leaf.py", LEAF)
    main = ParsedPythonModule.parse("pkg/main.py", MAIN)

    assert leaf.is_valid
    assert main.is_valid
    assert compress(leaf, target=True) == LEAF
    assert compress(main, target=True) == MAIN


def test_neighbor_at_distance_one_keeps_interface_and_drops_the_body() -> None:
    leaf = ParsedPythonModule.parse("pkg/leaf.py", LEAF)

    neighbor = compress(leaf, target=False)

    assert "from __future__ import annotations" in neighbor
    assert "from functools import cache" in neighbor
    assert "@cache" in neighbor
    assert (
        "async def greet(\n"
        "    name: str,\n"
        "    *,\n"
        "    loud: bool = False,\n"
        ") -> str:"
    ) in neighbor
    header = LEAF[: LEAF.index('    """Return a greeting.')]
    assert neighbor.startswith(header)
    assert '"""Return a greeting.' in neighbor
    assert "The docstring survives skeletonization." in neighbor
    assert "..." in neighbor
    assert "HELLO-BODY-LITERAL" not in neighbor
    assert "return " not in neighbor
    assert ast.parse(neighbor)


def test_the_other_neighbor_keeps_its_import_and_multiline_signature() -> None:
    main = ParsedPythonModule.parse("pkg/main.py", MAIN)

    neighbor = compress(main, target=False)

    assert "from .leaf import greet" in neighbor
    assert (
        "def run(\n"
        "    name: str,\n"
        "    *,\n"
        "    loud: bool = False,\n"
        ") -> str:"
    ) in neighbor
    assert '"""Call the leaf helper."""' in neighbor
    assert "MAIN-BODY-LITERAL" not in neighbor
    assert "return greet(" not in neighbor
    assert ast.parse(neighbor)


def test_invalid_ast_never_becomes_an_empty_successful_hit() -> None:
    broken = ParsedPythonModule.parse("pkg/broken.py", BROKEN)

    assert not broken.is_valid
    assert broken.tree is None
    assert len(broken.diagnostics) == 1
    assert broken.diagnostics[0].kind == "python_syntax_error"

    with pytest.raises(InvalidPythonModule, match="no reliable interface"):
        _ = compress(broken, target=False)

    # The d=0 target is preserved even when it cannot serve as an interface.
    assert compress(broken, target=True) == BROKEN
