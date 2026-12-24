"""Which tree-sitter nodes start a function, name a scope, or add a path."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Grammar:
    functions: frozenset[str]
    scopes: dict[str, str]
    """Node type of a class-like scope → field that holds its name."""
    points: dict[str, str]


_LOOP, _IF, _CASE, _CATCH, _TERNARY = "loop", "condition", "case", "except", "ternary"

GRAMMARS: dict[str, Grammar] = {
    "typescript": Grammar(
        frozenset({"function_declaration", "generator_function_declaration", "function_expression",
                   "generator_function", "arrow_function", "method_definition", "function"}),
        {"class_declaration": "name", "abstract_class_declaration": "name", "class": "name",
         "interface_declaration": "name", "internal_module": "name"},
        {"if_statement": _IF, "for_statement": _LOOP, "for_in_statement": _LOOP,
         "while_statement": _LOOP, "do_statement": _LOOP, "switch_case": _CASE,
         "catch_clause": _CATCH, "ternary_expression": _TERNARY}),
    "rust": Grammar(
        frozenset({"function_item"}),
        {"impl_item": "type", "trait_item": "name", "mod_item": "name"},
        {"if_expression": _IF, "while_expression": _LOOP, "loop_expression": _LOOP,
         "for_expression": _LOOP, "match_arm": _CASE}),
    "csharp": Grammar(
        frozenset({"method_declaration", "constructor_declaration", "destructor_declaration",
                   "local_function_statement", "accessor_declaration", "operator_declaration",
                   "conversion_operator_declaration"}),
        {"class_declaration": "name", "struct_declaration": "name", "record_declaration": "name",
         "interface_declaration": "name"},
        {"if_statement": _IF, "for_statement": _LOOP, "foreach_statement": _LOOP,
         "while_statement": _LOOP, "do_statement": _LOOP, "switch_section": _CASE,
         "switch_expression_arm": _CASE, "catch_clause": _CATCH,
         "conditional_expression": _TERNARY}),
}
