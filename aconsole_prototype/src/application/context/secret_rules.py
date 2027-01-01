"""Recognize keys, tokens and passwords in text: one set of rules for every place.

Text goes to a web model, into a log or onto the screen. The rules look at the
shape of known keys and at the name beside a value. Code such as
``token: str`` must stay readable, so a value next to a loose name counts only
when it looks like a secret itself.
"""

from __future__ import annotations

import re

_PEM = re.compile(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?-----END \1-----", re.DOTALL)
_HEADER = re.compile(r"(?im)^(?:authorization|x-api-key)[ \t]*:[^\r\n]*")
_SCHEME = re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]{12,}=*")
_NAMED = re.compile(
    r"""(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\\?["']?\s*[:=]\s*"""
    + r"""(?:\\?"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}]+)""")
_LOOSE_NAME = (r"""\b[\w-]{0,40}(?:secret|token|passwd|passphrase|pwd|credential|"""
               + r"""(?:api|access|private|signing|encryption|secret|auth)[_-]?key)[\w-]{0,40}""")
_QUOTED = re.compile(rf"""(?i){_LOOSE_NAME}\\?["']?\s*[:=]\s*\\?["'][^\s"'\\{{}}]{{8,}}\\?["']""")
_BARE = re.compile(
    rf"""(?i){_LOOSE_NAME}\\?["']?\s*[:=]\s*"""
    + r"""(?=[A-Za-z_./+-]*\d)(?=[\d_./+-]*[A-Za-z])[A-Za-z0-9_./+=-]{12,}(?![\w(\[.])""")
_ENV_LINE = re.compile(
    r"(?m)^(?:export[ \t]+)?[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|_KEY|_PWD)"
    + r"[A-Z0-9_]*=[^\s#][^\r\n]{5,}")
_KEYS = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|[srp]k_(?:live|test)_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9_]{16,}"
    + r"|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|xox[abeoprs]-[A-Za-z0-9-]{10,}"
    + r"|xapp-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{35}"
    + r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*|npm_[A-Za-z0-9]{36}"
    + r"|hf_[A-Za-z0-9]{30,}|pypi-[A-Za-z0-9_-]{50,}|\d{8,10}:[A-Za-z0-9_-]{35})")
_ADDRESS = re.compile(r"""(://[^\s/:@"'<>{}]{0,80}:)[^\s/@"'<>{}$]{1,200}(?=@)""")

RULES = (_PEM, _HEADER, _SCHEME, _NAMED, _QUOTED, _ENV_LINE, _BARE, _KEYS)


def hide_secrets(text: str, marker: str) -> tuple[str, int]:
    """The text with every secret replaced, and how many there were."""
    count = 0
    for rule in RULES:
        text, found = rule.subn(marker, text)
        count += found
    text, found = _ADDRESS.subn(lambda match: match.group(1) + marker, text)
    return text, count + found
