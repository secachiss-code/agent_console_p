"""Serialize use of tree-sitter bindings that do not declare free-threading support."""

from threading import Lock

parse_lock = Lock()
