"""Path facts used by the approval policy (no filesystem access)."""

from __future__ import annotations

import posixpath

_HOST_VIEW = "/run/host"
_SECRET_PARTS = frozenset((".ssh", ".gnupg", ".aws", ".kube", ".docker", ".password-store"))
_SECRET_NAMES = frozenset(("id_rsa", "id_dsa", "id_ed25519", "id_ecdsa", "id_ecdsa_sk",
                           "id_ed25519_sk", ".netrc", ".pgpass", ".npmrc", ".pypirc", ".envrc",
                           ".git-credentials", ".vault-token", "credentials", "auth.json",
                           "service.json"))
_SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx", ".kdbx")
_AGENT_CONFIG_PARTS = frozenset((".claude", ".codex", ".opencode", ".cursor", ".gemini",
                                 ".husky"))
_AGENT_CONFIG_NAMES = frozenset(("opencode.json", "opencode.jsonc", "AGENTS.override.md",
                                 ".mcp.json", ".claude.json", ".envrc"))


def absolute(path: str, base: str) -> str:
    """Return ``path`` as a normalized absolute path, resolving ``~`` to a marker."""
    text = path.strip()
    if text.startswith("~"):
        return "/~" + text[1:]
    if not posixpath.isabs(text):
        text = posixpath.join(base, text)
    return posixpath.normpath(text)


def own_view(text: str, root: str) -> str:
    """Spell the project of ``text`` like ``root``.

    A CLI in a container sees the host's ``/home/...`` as ``/run/host/home/...``.
    Without this the project's own files look like files outside it.
    """
    return text.replace(_HOST_VIEW + root, root) if not root.startswith(_HOST_VIEW) else text


def inside(path: str, root: str) -> bool:
    clean_root = posixpath.normpath(root)
    return path == clean_root or path.startswith(clean_root.rstrip("/") + "/")


def relative(path: str, root: str) -> str:
    return posixpath.relpath(path, posixpath.normpath(root)) if inside(path, root) else path


def is_secret(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1]
    if name.startswith(".env.") and name != ".env.example":
        return True
    if name in _SECRET_NAMES or name.endswith(_SECRET_SUFFIXES):
        return True
    return any(part in _SECRET_PARTS for part in parts)


def is_agent_control(path: str) -> bool:
    """Files that change what an agent may do: its own settings, hooks and git's own files."""
    parts = path.split("/")
    if parts[-1] in _AGENT_CONFIG_NAMES:
        return True
    if any(part in _AGENT_CONFIG_PARTS for part in parts):
        return True
    return "/.git/" in path
