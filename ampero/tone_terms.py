"""Tabela de expressões de timbre em coreano (ampero/tone_terms.md), lida a cada chamada.

Módulo puro: não toca em MIDI nem no aparelho. Só biblioteca padrão.
"""
from __future__ import annotations

import os
import re

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tone_terms.md")

_SUFFIXES = ("거린다", "거리다", "하다", "한다", "다")
_SEPARATOR_CELL = re.compile(r"^:?-+:?$")
NOT_FOUND_NOTE = (
    "The expression is not in the table. Ask the user what they mean, and once confirmed, "
    "propose adding a row to the table."
)


def load(path: str = DEFAULT_PATH) -> dict:
    """Read the table. Returns {"rules", "rows", "warnings"}; raises ValueError if the file is missing."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        raise ValueError(
            f"Tone terms table not found at {path}: the table file does not exist yet."
        ) from None

    rules_lines: list[str] = []
    rows: list[dict] = []
    warnings: list[str] = []
    group: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            group = stripped[3:].strip()
            continue
        if group is None:
            if stripped.startswith("# "):
                continue  # document title, not part of the rules
            rules_lines.append(line)
            continue
        if not stripped.startswith("|"):
            continue
        body = stripped[1:]
        if body.endswith("|"):
            body = body[:-1]
        cells = [c.strip() for c in body.split("|")]
        if len(cells) != 5:
            warnings.append(f"Skipped row with {len(cells)} cells (need 5) in group '{group}': {stripped}")
            continue
        if cells[0] == "표현" or all(_SEPARATOR_CELL.match(c) for c in cells):
            continue
        expressions = [e.strip() for e in cells[0].split(",") if e.strip()]
        rows.append({
            "group": group,
            "expressions": expressions,
            "state": cells[1],
            "first": cells[2],
            "ask": None if cells[3] == "없음" else cells[3],
            "source": cells[4],
        })
    return {"rules": "\n".join(rules_lines).strip(), "rows": rows, "warnings": warnings}


def _index(rows: list[dict]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for row in rows:
        index.setdefault(row["group"], []).extend(row["expressions"])
    return index


def _stem(expression: str) -> str:
    s = re.sub(r"\s+", "", expression)
    for suffix in _SUFFIXES:
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[: -len(suffix)]
    return s


def _candidates(stem: str) -> list[str]:
    if len(stem) < 3:
        return [stem] if stem else []
    floor = max(2, len(stem) - 2)
    return [stem[:n] for n in range(len(stem), floor - 1, -1)]


def _row_matches(row: dict, squeezed: str) -> bool:
    for expression in row["expressions"]:
        if any(c in squeezed for c in _candidates(_stem(expression))):
            return True
    return False


def lookup(words: str | None, path: str = DEFAULT_PATH) -> dict:
    """Best-effort match of the user's words against the table. Always includes the full index."""
    table = load(path)
    index = _index(table["rows"])
    result: dict = {"rules": table["rules"]}
    if not words or not words.strip():
        result["index"] = index
    else:
        squeezed = re.sub(r"\s+", "", words)
        matches = [r for r in table["rows"] if _row_matches(r, squeezed)]
        if matches:
            result["matches"] = matches
            result["note"] = (
                "Best-effort match; Korean conjugation can hide expressions. "
                "Check the index for anything the match missed."
            )
        else:
            result["matches"] = table["rows"]
            result["note"] = NOT_FOUND_NOTE
        result["index"] = index
    if table["warnings"]:
        result["warnings"] = table["warnings"]
    return result
