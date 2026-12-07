"""Token fingerprint of a PL/pgSQL function body (spec §15.6.3.1a, v1).

Why a tokenizer and not whitespace normalisation: collapsing ``\\s+`` would make
``'0 = 0'`` and ``'0=0'`` identical and would also splice string literals. This
module keeps every literal verbatim, understands dollar-quoting with an exact
closing tag and drops comments only outside literals.

Public API:
    fingerprint(text) -> (sha256_hex, token_count)
    file_sha256(path) -> sha256_hex

CLI:
    python3 backend/scripts/fn_body_fingerprint.py --file PATH [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys

# Token kinds
IDENT_Q = "iq"      # "quoted identifier"
IDENT = "i"         # unquoted identifier, folded to lower case
STRING = "s"        # '...' / E'...' / U&'...' / B'...' / X'...'
DOLLAR = "d"        # $tag$ ... $tag$
NUMBER = "n"
OP = "o"
PUNCT = "p"

_WORD = re.compile(r"[A-Za-z_\u0080-\uffff][A-Za-z0-9_$\u0080-\uffff]*")
_NUMBER = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_DOLLAR_TAG = re.compile(r"\$([A-Za-z_\u0080-\uffff][A-Za-z0-9_\u0080-\uffff]*)?\$")
_ESCAPE_PREFIX = re.compile(r"[eEuUbBxX](?=')")


class FingerprintError(ValueError):
    """Raised on an input the tokenizer cannot read (unterminated literal, ...)."""


def _read_single_quoted(text: str, i: int) -> tuple[str, int]:
    """Read '...' starting at text[i] == "'"; '' is an escaped quote."""
    start = i
    i += 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            if i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            return text[start:i + 1], i + 1
        if ch == "\\" and text[start] in "eE":
            i += 2
            continue
        i += 1
    raise FingerprintError("unterminated string literal")


def _read_block_comment(text: str, i: int) -> int:
    """Read a /* ... */ comment with PostgreSQL nesting; return index after it."""
    depth = 1
    i += 2
    n = len(text)
    while i < n:
        if text.startswith("/*", i):
            depth += 1
            i += 2
        elif text.startswith("*/", i):
            depth -= 1
            i += 2
            if depth == 0:
                return i
        else:
            i += 1
    raise FingerprintError("unterminated block comment")


def tokenize(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]

        if ch.isspace():
            i += 1
            continue

        if text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
            continue

        if text.startswith("/*", i):
            i = _read_block_comment(text, i)
            continue

        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise FingerprintError("unterminated quoted identifier")
            tokens.append((IDENT_Q, text[i : j + 1]))
            i = j + 1
            continue

        m = _DOLLAR_TAG.match(text, i)
        if m:
            tag = m.group(0)
            j = text.find(tag, m.end())
            if j < 0:
                raise FingerprintError(f"unterminated dollar-quoted string {tag}")
            tokens.append((DOLLAR, text[m.end() : j]))
            i = j + len(tag)
            continue

        prefix = _ESCAPE_PREFIX.match(text, i)
        if prefix and prefix.end() < n and text[prefix.end()] == "'":
            lit, i = _read_single_quoted(text, prefix.end())
            tokens.append((STRING, prefix.group(0)[0].upper() + lit))
            continue

        if ch == "'":
            lit, i = _read_single_quoted(text, i)
            tokens.append((STRING, lit))
            continue

        m = _WORD.match(text, i)
        if m:
            tokens.append((IDENT, m.group(0).lower()))
            i = m.end()
            continue

        m = _NUMBER.match(text, i)
        if m:
            tokens.append((NUMBER, m.group(0)))
            i = m.end()
            continue

        # Operators and punctuation are kept one character at a time so that
        # `:=`, `<>` and `->` keep their exact spelling and order.
        tokens.append((PUNCT, ch))
        i += 1

    return tokens


def fingerprint(text: str) -> tuple[str, int]:
    """Return (sha256 of the token stream, token count)."""
    tokens = tokenize(text)
    joined = "\x1f".join(f"{kind}:{len(value)}:{value}" for kind, value in tokens)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest(), len(tokens)


def file_sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True, help="function body file")
    ap.add_argument("--json", action="store_true", help="print a JSON object")
    args = ap.parse_args(argv)

    text = open(args.file, encoding="utf-8", newline="").read()
    try:
        fp, count = fingerprint(text)
    except FingerprintError as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2

    payload = {
        "fingerprint_impl": "fn_body_fingerprint/v1",
        "file": args.file,
        "fn_body_sha256": file_sha256(args.file),
        "fn_body_fingerprint_sha256": fp,
        "tokens": count,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
