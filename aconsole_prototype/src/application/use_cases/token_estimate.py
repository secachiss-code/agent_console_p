"""Estimate the tokens of a text without the tokenizer of a provider.

Words are weighed by their alphabet and length. Compared with the public
``o200k_base`` on the documents and the code of this project (25.12.2026) the
estimate was within about 12 %; for dense JSON it was up to 25 % too low, and an
older tokenizer made about 1.5 times more tokens of Russian text.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"[A-Za-z]+|[\u0400-\u04ff]+|\d+|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
                   + r"|\n+|[^\w\s]|\w")


def estimate_tokens(text: str) -> int:
    total = 0.0
    for match in _WORD.finditer(text):
        word = match.group()
        first = word[0]
        if first.isascii() and first.isalpha():
            total += 1 + 0.12 * max(0, len(word) - 6)
        elif "\u0400" <= first <= "\u04ff":
            total += 1 + 0.25 * max(0, len(word) - 4)
        elif first.isdigit():
            total += (len(word) + 2) // 3
        elif first == "\n":
            total += 0.7
        elif first in "|-=*#\"":
            total += 0.55
        else:
            total += 0.65
    return round(total + 0.49) if total else 0
