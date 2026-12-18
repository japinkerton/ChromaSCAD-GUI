# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""ChromaSCAD parameters: read a model's Customizer parameters and edit its parameter sets.

No Tk here: chromascad_editor.py draws this, and the tests drive it directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

LOCK_PREFIX = "CC_"  # ChromaSCAD's color-control parameters, locked in the editor by default

NUMBER_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
SECTION_RE = re.compile(r"^\s*/\*\s*\[([^\]]*)\]\s*\*/")
ASSIGN_RE = re.compile(r"^\s*([A-Za-z_$]\w*)\s*=\s*")
DEFINITION_RE = re.compile(r"^\s*(module|function)\b")


@dataclass(frozen=True)
class Param:
    """One Customizer parameter. `default` is the text a parameter set stores for it."""
    name: str
    default: str
    kind: str  # "number" | "bool" | "string" | "vector"
    section: str
    description: str
    options: tuple[tuple[str, str], ...] = ()  # (value, label) for a dropdown
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    max_length: int | None = None

    @property
    def locked(self) -> bool:
        return self.name.startswith(LOCK_PREFIX)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def is_number(text: str) -> bool:
    return bool(NUMBER_RE.match(text.strip()))


def read_string(text: str, start: int) -> tuple[str, int] | None:
    """The string literal opening at text[start] (a quote): (value, index after it)."""
    out, i = [], start + 1
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
            i += 2
        elif c == '"':
            return "".join(out), i + 1
        else:
            out.append(c)
            i += 1
    return None


def split_statement(line: str, start: int) -> tuple[str, str] | None:
    """From the value's start, return (value text, the rest after ';'), honoring strings."""
    i = start
    while i < len(line):
        c = line[i]
        if c == '"':
            got = read_string(line, i)
            if got is None:
                return None
            i = got[1]
            continue
        if c == ";":
            return line[start:i].strip(), line[i + 1:]
        if line.startswith("//", i):
            return None
        i += 1
    return None


def literal(value: str) -> tuple[str, str] | None:
    """(kind, stored text) for a literal default, or None for an expression."""
    if is_number(value):
        return "number", value
    if value in ("true", "false"):
        return "bool", value
    if value.startswith('"'):
        got = read_string(value, 0)
        if got and got[1] == len(value):
            return "string", got[0]
        return None
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        items = [s.strip() for s in inner.split(",")] if inner else []
        if all(is_number(s) for s in items):
            return "vector", "[" + ", ".join(items) + "]"
    return None


def split_items(inner: str) -> list[str]:
    """Split a dropdown list on commas, leaving commas inside quotes alone."""
    items, cur, quoted = [], [], False
    for c in inner:
        if c == '"':
            quoted = not quoted
        if c == "," and not quoted:
            items.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
    items.append("".join(cur).strip())
    return [s for s in items if s]


def unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1]
    return text


def widget_hint(kind: str, hint: str) -> dict:
    """Customizer widget fields from the comment after an assignment."""
    hint = hint.strip()
    if kind in ("bool", "vector") or not hint:
        return {}
    if hint.startswith("[") and hint.endswith("]"):
        inner = hint[1:-1].strip()
        parts = [s.strip() for s in inner.split(":")]
        if kind == "number" and "," not in inner and parts and all(is_number(s) for s in parts):
            nums = [float(s) for s in parts]
            if len(nums) == 1:
                return {"minimum": 0.0, "maximum": nums[0]}
            if len(nums) == 2:
                return {"minimum": nums[0], "maximum": nums[1]}
            if len(nums) == 3:
                return {"minimum": nums[0], "step": nums[1], "maximum": nums[2]}
            return {}
        options = []
        for item in split_items(inner):
            if item.startswith('"'):
                got = read_string(item, 0)
                value, rest = (got[0], item[got[1]:].strip()) if got else (unquote(item), "")
                label = unquote(rest[1:]) if rest.startswith(":") else value
            elif ":" in item:
                value, label = (unquote(s) for s in item.split(":", 1))
            else:
                value = label = unquote(item)
            options.append((value, label))
        return {"options": tuple(options)}
    if is_number(hint):
        if kind == "number":
            return {"step": float(hint)}
        if kind == "string" and hint.isdigit():
            return {"max_length": int(hint)}
    return {}


def code_only(line: str, in_block: bool) -> tuple[str, bool]:
    """The line with comments and string contents removed, and whether a /* */ is still open."""
    out, i = [], 0
    while i < len(line):
        if in_block:
            end = line.find("*/", i)
            if end < 0:
                return "".join(out), True
            in_block, i = False, end + 2
        elif line.startswith("/*", i):
            in_block, i = True, i + 2
        elif line.startswith("//", i):
            break
        elif line[i] == '"':
            got = read_string(line, i)
            i = got[1] if got else len(line)
        else:
            out.append(line[i])
            i += 1
    return "".join(out), in_block


def parse_params(text: str) -> list[Param]:
    """The Customizer parameters in a .scad's text, in file order."""
    params: list[Param] = []
    section, hidden = "", False
    depth, in_block = 0, False
    previous = ""
    for line in text.splitlines():
        at_top = depth == 0 and not in_block
        if at_top:
            if m := SECTION_RE.match(line):
                section = m.group(1).strip()
                hidden = section.lower() == "hidden"
            elif DEFINITION_RE.match(line):
                break
            elif not hidden and (m := ASSIGN_RE.match(line)):
                split = split_statement(line, m.end())
                found = literal(split[0]) if split else None
                if found:
                    kind, default = found
                    rest = split[1].strip()
                    hint = rest[2:] if rest.startswith("//") else ""
                    prev = previous.strip()
                    desc = prev[2:].strip() if prev.startswith("//") else ""
                    params.append(Param(m.group(1), default, kind, section, desc, **widget_hint(kind, hint)))
        code, in_block = code_only(line, in_block)
        depth = max(depth + code.count("{") - code.count("}"), 0)
        previous = line
    return params


def scad_params(scad: Path) -> list[Param]:
    return parse_params(scad.read_text(encoding="utf-8-sig", errors="replace"))


def check_value(param: Param, value: str) -> str | None:
    """Why `value` can't be stored for `param`, or None when it's fine."""
    if param.kind == "number" and not is_number(value):
        return "not a number"
    if param.kind == "bool" and value not in ("true", "false"):
        return "must be true or false"
    if param.kind == "vector":
        v = value.strip()
        inner = v[1:-1].strip() if v.startswith("[") and v.endswith("]") else None
        if inner is None or (inner and not all(is_number(s) for s in inner.split(","))):
            return "must be a list of numbers, like [1, 2, 3]"
    return None
