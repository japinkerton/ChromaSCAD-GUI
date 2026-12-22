# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""ChromaSCAD parameters: read a model's Customizer parameters and edit its parameter sets.

No Tk here: chromascad_editor.py draws this, and the tests drive it directly.
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import chromascad as cs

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


# --------------------------------------------------------------------------- #
# Editing parameter sets
# --------------------------------------------------------------------------- #

def same_value(param: Param, a: str, b: str) -> bool:
    if a == b:
        return True
    if param.kind == "number" and is_number(a) and is_number(b):
        return float(a) == float(b)
    if param.kind == "vector" and check_value(param, a) is None and check_value(param, b) is None:
        nums = [[float(x) for x in v.strip()[1:-1].split(",") if x.strip()] for v in (a, b)]
        return nums[0] == nums[1]
    return False


def as_text(value) -> str:
    """A set's value as OpenSCAD stores it. Hand-written files may hold real JSON numbers or booleans."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value)


class SetEditor:
    """A working copy of a model's parameter sets (<model>.json), in OpenSCAD's format.

    Values are kept as the strings the file stores, so anything not edited is written
    back exactly as it was read."""

    def __init__(self, scad: Path):
        self.scad = scad
        self.json_path = scad.with_suffix(".json")
        self.params: list[Param] = []
        self.sets: dict[str, dict[str, str]] = {}
        self.error: str | None = None
        self.scad_error: str | None = None  # why the .scad couldn't be read; retried until it can
        self._loaded: dict[str, dict[str, str]] = {}
        self._doc: dict = {}
        self._stamp: int | None = None
        self._scad_stamp: int | None = None
        self.reload()

    # ------------------------------------------------------------- files --

    def disk_stamp(self) -> int | None:
        try:
            return self.json_path.stat().st_mtime_ns
        except OSError:
            return None

    def reload(self) -> None:
        """Re-read the .scad and the .json, dropping any unsaved edits."""
        self.reload_params()
        self.error, self._doc, sets = None, {}, {}
        self._stamp = self.disk_stamp()
        if self.json_path.exists():
            try:
                doc = json.loads(self.json_path.read_text(encoding="utf-8"))
                found = doc.get("parameterSets") if isinstance(doc, dict) else None
                if not found or not isinstance(found, dict):
                    raise cs.ChromaError(f"{self.json_path}: no parameterSets found")
                for name, values in found.items():
                    if values is not None and not isinstance(values, dict):
                        raise cs.ChromaError(f"{self.json_path}: set '{name}' isn't a list of parameters")
                self._doc = doc
                sets = {name: {k: as_text(v) for k, v in (values or {}).items()} for name, values in found.items()}
            except json.JSONDecodeError as e:
                self.error = f"{self.json_path}: invalid JSON ({e})"
            except UnicodeDecodeError:
                self.error = f"{self.json_path}: not a UTF-8 text file"
            except (cs.ChromaError, OSError) as e:
                self.error = str(e)
        self.sets = sets
        self._loaded = copy.deepcopy(sets)

    def reload_params(self) -> bool:
        """Re-read only the .scad's parameters, keeping the working sets. True if what the
        window shows changed: the parameters, or whether the .scad could be read."""
        before = (self.params, self.scad_error)
        self._scad_stamp = self.scad_stamp()
        try:
            self.params = scad_params(self.scad)
            self.scad_error = None
        except OSError as e:
            # Gone or unreadable for now, e.g. an iCloud Drive file that hasn't downloaded
            # yet: keep what was read last, say why, and try again on the next check.
            self.scad_error = f"Couldn't read {self.scad.name}: {e.strerror or e}"
        return (self.params, self.scad_error) != before

    def scad_stamp(self) -> int | None:
        try:
            return self.scad.stat().st_mtime_ns
        except OSError:
            return None

    def scad_changed(self) -> bool:
        return self.scad_error is not None or self.scad_stamp() != self._scad_stamp

    def changed_on_disk(self) -> bool:
        return self.disk_stamp() != self._stamp

    def mark_seen(self) -> None:
        """Accept the file on disk as it is now, so the next save overwrites it."""
        self._stamp = self.disk_stamp()

    # ------------------------------------------------------------ values --

    @property
    def dirty(self) -> bool:
        return self.sets != self._loaded

    def param(self, name: str) -> Param:
        return next(p for p in self.params if p.name == name)

    def values(self, set_name: str) -> dict[str, str]:
        stored = self.sets[set_name]
        return {p.name: stored.get(p.name, p.default) for p in self.params}

    def set_value(self, set_name: str, name: str, value: str) -> None:
        stored = self.sets[set_name]
        original = self._loaded.get(set_name, {})
        if name not in original and value == self.param(name).default:
            stored.pop(name, None)  # back to an unlisted default: not an edit
        else:
            stored[name] = value

    def reset_value(self, set_name: str, name: str) -> None:
        self.set_value(set_name, name, self.param(name).default)

    def differs(self, set_name: str, name: str) -> bool:
        """Whether the set's value isn't the default. Numbers compare by value, since OpenSCAD
        saves 0.4 as "0.40000000000000002"."""
        return not same_value(self.param(name), self.values(set_name)[name], self.param(name).default)

    # -------------------------------------------------------------- sets --

    def name_problem(self, name: str) -> str | None:
        name = name.strip()
        if not name:
            return "Enter a name for the set."
        if name in self.sets:
            return f"There's already a set called '{name}'."
        return None

    def _checked(self, name: str) -> str:
        if problem := self.name_problem(name):
            raise ValueError(problem)
        return name.strip()

    def new_set(self, name: str) -> str:
        name = self._checked(name)
        self.sets[name] = {p.name: p.default for p in self.params}
        return name

    def duplicate_set(self, source: str, name: str) -> str:
        name = self._checked(name)
        self.sets[name] = dict(self.sets[source])
        return name

    def rename_set(self, old: str, name: str) -> str:
        name = self._checked(name)
        self.sets = {(name if k == old else k): v for k, v in self.sets.items()}
        return name

    def delete_set(self, name: str) -> None:
        if len(self.sets) <= 1:
            raise ValueError("A model's parameter file needs at least one set, so the last set can't be deleted.")
        del self.sets[name]

    # -------------------------------------------------------------- save --

    def invalid_values(self) -> list[str]:
        problems = []
        for set_name in self.sets:
            for name, value in self.values(set_name).items():
                if problem := check_value(self.param(name), value):
                    problems.append(f"Set '{set_name}': {name}: {problem}")
        return problems

    def save(self) -> None:
        if self.error:
            raise cs.ChromaError(f"Not saving over a file that couldn't be read. {self.error}")
        if problems := self.invalid_values():
            raise ValueError("\n".join(problems))
        if not self.sets:
            raise ValueError("There are no parameter sets to save.")
        built = {}
        for set_name, stored in self.sets.items():
            merged = {**stored, **self.values(set_name)}
            built[set_name] = {k: merged[k] for k in sorted(merged)}
        doc = dict(self._doc) if self._doc else {"fileFormatVersion": "1"}
        doc.setdefault("fileFormatVersion", "1")
        doc["parameterSets"] = built
        text = json.dumps(doc, indent=4, ensure_ascii=False) + "\n"
        tmp = self.json_path.with_name(self.json_path.name + ".tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.json_path)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise cs.ChromaError(f"Couldn't write {self.json_path}: {e}")
        self._doc = doc
        self.sets = copy.deepcopy(built)
        self._loaded = copy.deepcopy(built)
        self._stamp = self.disk_stamp()
