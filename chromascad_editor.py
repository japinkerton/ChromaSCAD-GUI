# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""ChromaSCAD parameter editor: a Customizer-style window for a model's parameter sets.

The window draws a chromascad_params.SetEditor and saves to the same <model>.json that
OpenSCAD's Customizer uses.
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import font, messagebox, simpledialog, ttk
from typing import Callable

import chromascad as cs
import chromascad_params as cp

MAC = sys.platform == "darwin"
WINDOWS = os.name == "nt"
MOD = "Command" if MAC else "Control"
MOD_LABEL = "⌘" if MAC else "Ctrl+"
OK, WARN, ERR, DIM = "#43a047", "#fb8c00", "#e53935", "#8a8a8a"

WHEEL_NOTCH = 120  # <MouseWheel> delta per notch: Tk 9 everywhere, and Tk 8.6 on Windows
SMALL_WHEEL_DELTAS = MAC and tk.TkVersion < 9.0  # Tk 8.6 on macOS sends about ±1 per notch


def wheel_units(delta: int) -> int:
    """How many units one <MouseWheel> event scrolls, down positive. At least one, so a
    high-resolution wheel that sends a fraction of a notch at a time still moves."""
    if not delta:
        return 0
    if SMALL_WHEEL_DELTAS:
        return -delta
    units = int(-delta / WHEEL_NOTCH)
    return units or (1 if delta < 0 else -1)


def scroll_canvas_wheel(canvas: tk.Canvas, event) -> None:
    """Scroll a canvas for a <MouseWheel> event, unless it all fits."""
    if canvas.yview() != (0.0, 1.0):
        canvas.yview_scroll(wheel_units(event.delta), "units")


def scroll_canvas_touchpad(canvas: tk.Canvas, event) -> None:
    """Scroll a canvas by the pixels of a Tk 9 <TouchpadScroll> (two-finger trackpad) event.
    %D packs both deltas, x in the high 16 bits, y in the low 16 (tk::PreciseScrollDeltas)."""
    low = event.delta & 0xFFFF
    dy = low - 0x10000 if low >= 0x8000 else low
    first, last = canvas.yview()
    if not dy or (first, last) == (0.0, 1.0):
        return
    region = canvas.cget("scrollregion").split()
    total = float(region[3]) - float(region[1]) if len(region) == 4 else 0.0
    if total > 0:
        canvas.yview_moveto(first - dy / total)


def bind_all_wheel(widget: tk.Misc, on_wheel: Callable, on_touchpad: Callable) -> None:
    """Send wheel and trackpad scrolling, wherever the pointer is, to these handlers."""
    widget.bind_all("<MouseWheel>", on_wheel)
    try:
        widget.bind_all("<TouchpadScroll>", on_touchpad)
    except tk.TclError:  # Tk 8.6 has no such event; its trackpad sends <MouseWheel>
        pass


def unbind_all_wheel(widget: tk.Misc) -> None:
    widget.unbind_all("<MouseWheel>")
    try:
        widget.unbind_all("<TouchpadScroll>")
    except tk.TclError:
        pass


DEFAULT_GEOMETRY = "520x640"
UNSECTIONED = "Parameters"  # OpenSCAD's name for parameters before any /* [Section] */


@dataclass
class Row:
    param: cp.Param
    var: tk.Variable
    inputs: list[tk.Widget]
    name_label: ttk.Label | None = None
    reset_btn: ttk.Button | None = None
    elements: list[tk.StringVar] = field(default_factory=list)  # vector element boxes


class EditorWindow(tk.Toplevel):
    def __init__(self, master: tk.Misc, state: dict, on_saved: Callable[[], None]):
        super().__init__(master)
        self.withdraw()  # shown by the main window when asked for
        self.state = state
        self.on_saved = on_saved
        self.editor: cp.SetEditor | None = None
        self.rows: dict[str, Row] = {}
        self.descriptions: list[ttk.Label] = []
        self.name_width = 0
        self.set_var = tk.StringVar()
        self.unlock_var = tk.BooleanVar(value=False)
        self.hint_var = tk.StringVar()
        self.dirty_var = tk.StringVar()
        self._loading = False

        self.title("Customize")
        self.minsize(420, 320)
        self.geometry(state.get("editor_geometry") or DEFAULT_GEOMETRY)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.bold_font = font.nametofont("TkDefaultFont").copy()
        self.bold_font.configure(weight="bold")
        style = ttk.Style(self)
        for kind in ("TEntry", "TSpinbox", "TCombobox"):
            style.configure(f"Bad.{kind}", foreground=ERR)

        self.build_ui()
        for key in ("s", "S"):
            self.bind(f"<{MOD}-{key}>", lambda e: self.do_save())
        self.unlock_var.trace_add("write", lambda *_: self.update_states())

    # ----------------------------------------------------------------- UI --

    def build_ui(self) -> None:
        # The set picker gets a row of its own and the buttons go under it, so both fit
        # the narrowest window.
        top = ttk.Frame(self, padding=(8, 8, 8, 0))
        top.pack(fill="x")
        ttk.Label(top, text="Set:").pack(side="left")
        self.set_box = ttk.Combobox(top, textvariable=self.set_var, state="readonly", width=10)
        self.set_box.pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.set_box.bind("<<ComboboxSelected>>", lambda e: self.show_set())
        self.set_buttons = ttk.Frame(self, padding=(8, 4, 8, 4))
        self.set_buttons.pack(fill="x")
        self.new_btn = ttk.Button(self.set_buttons, text="New", command=self.do_new)
        self.dup_btn = ttk.Button(self.set_buttons, text="Duplicate…", command=self.do_duplicate)
        self.rename_btn = ttk.Button(self.set_buttons, text="Rename…", command=self.do_rename)
        self.delete_btn = ttk.Button(self.set_buttons, text="Delete", command=self.do_delete)
        for b in (self.new_btn, self.dup_btn, self.rename_btn, self.delete_btn):
            b.pack(side="left", padx=(0, 4))

        # Wraps to fit the narrowest window, and to the window's width once it's drawn.
        self.hint_label = ttk.Label(self, textvariable=self.hint_var, foreground=DIM, wraplength=380,
                                    padding=(8, 0, 8, 4))
        self.hint_label.pack(fill="x")

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, padx=(8, 0))
        self.canvas = tk.Canvas(mid, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, padding=(0, 0, 8, 8))
        self.body_id = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.on_canvas_resize)
        self.canvas.bind("<Enter>", lambda e: bind_all_wheel(self, self.on_wheel, self.on_touchpad))
        self.canvas.bind("<Leave>", lambda e: unbind_all_wheel(self))

        bottom = ttk.Frame(self, padding=(8, 6, 8, 8))
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.dirty_var, foreground=WARN).pack(side="left")
        self.save_btn = ttk.Button(bottom, text=f"Save   {MOD_LABEL}S", command=self.do_save)
        self.save_btn.pack(side="right")
        self.close_btn = ttk.Button(bottom, text="Close", command=self.close)
        self.close_btn.pack(side="right", padx=(0, 6))
        self.revert_btn = ttk.Button(bottom, text="Revert", command=self.do_revert)
        self.revert_btn.pack(side="right", padx=(0, 6))

    def on_canvas_resize(self, event) -> None:
        self.canvas.itemconfigure(self.body_id, width=event.width)
        self.hint_label.configure(wraplength=max(event.width - 8, 200))
        for desc in self.descriptions:
            desc.configure(wraplength=max(event.width - 40, 120))

    def on_wheel(self, event) -> None:
        scroll_canvas_wheel(self.canvas, event)

    def on_touchpad(self, event) -> None:
        scroll_canvas_touchpad(self.canvas, event)

    # ------------------------------------------------------------ loading --

    def load(self, scad: Path | None) -> None:
        """Show `scad`'s parameter sets (None clears the window). Color control locks again."""
        self.unlock_var.set(False)
        self.editor = cp.SetEditor(scad) if scad else None
        self.title(f"Customize — {scad.stem}" if scad else "Customize")
        self.set_var.set(next(iter(self.editor.sets), "") if self.editor else "")
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the rows from the editor (after the .scad or the .json changed)."""
        for w in self.body.winfo_children():
            w.destroy()
        self.rows = {}
        self.descriptions = []
        ed = self.editor
        if ed and self.set_var.get() not in ed.sets:
            self.set_var.set(next(iter(ed.sets), ""))
        self.set_box.configure(values=list(ed.sets) if ed else [])
        if ed:
            self.build_rows(ed.params)
        self.show_set()

    def build_rows(self, params: list[cp.Param]) -> None:
        sections: dict[str, list[cp.Param]] = {}
        for p in params:
            sections.setdefault(p.section or UNSECTIONED, []).append(p)
        first_locked = next((p for p in params if p.locked), None)
        # One column for the names, so every input box starts at the same place.
        self.name_width = max((self.bold_font.measure(p.name) for p in params), default=0) + 44
        for title, members in sections.items():
            header = ttk.Frame(self.body)
            header.pack(fill="x", pady=(8, 2))
            content = ttk.Frame(self.body, padding=(14, 0, 0, 0))
            content.pack(fill="x")
            toggle = ttk.Button(header, text=f"▾  {title}", style="Toolbutton")
            toggle.configure(command=lambda c=content, t=toggle, n=title, h=header: self.toggle_section(c, t, n, h))
            toggle.pack(side="left")
            if first_locked and first_locked in members:
                ttk.Checkbutton(content, text="Unlock color control", variable=self.unlock_var).pack(anchor="w", pady=(0, 4))
            for p in members:
                self.build_row(content, p)

    def toggle_section(self, content: ttk.Frame, toggle: ttk.Button, title: str, header: ttk.Frame) -> None:
        if content.winfo_manager():
            content.pack_forget()
            toggle.configure(text=f"▸  {title}")
        else:
            content.pack(fill="x", after=header)
            toggle.configure(text=f"▾  {title}")

    def build_row(self, parent: ttk.Frame, p: cp.Param) -> None:
        frame = ttk.Frame(parent)
        frame.pack(fill="x", pady=(2, 4))
        line = ttk.Frame(frame)
        line.pack(fill="x")
        line.columnconfigure(0, minsize=self.name_width)
        line.columnconfigure(1, weight=1)
        left = ttk.Frame(line)
        left.grid(row=0, column=0, sticky="w")
        name = ttk.Label(left, text=p.name)
        name.pack(side="left")
        reset = ttk.Button(left, text="↺", width=2, style="Toolbutton",
                           command=lambda: self.reset_row(p.name))
        reset.pack(side="left", padx=(2, 8))
        holder = ttk.Frame(line)
        holder.grid(row=0, column=1, sticky="ew")
        var = tk.StringVar()
        inputs: list[tk.Widget] = []
        elements: list[tk.StringVar] = []
        if p.options:
            box = ttk.Combobox(holder, textvariable=var, state="readonly",
                               values=[label for _, label in p.options])
            box.pack(side="right", fill="x", expand=True)
            inputs.append(box)
        elif p.kind == "bool":
            inputs.append(ttk.Checkbutton(holder, variable=var, onvalue="true", offvalue="false"))
            inputs[0].pack(side="right")
        elif p.kind == "vector":
            count = len(p.default.strip("[]").split(",")) if p.default.strip("[] ") else 0
            for _ in range(count):
                ev = tk.StringVar()
                entry = ttk.Entry(holder, textvariable=ev, width=7)
                entry.pack(side="left", padx=(0, 4))
                ev.trace_add("write", lambda *_, n=p.name: self.vector_edited(n))
                elements.append(ev)
                inputs.append(entry)
        elif p.kind == "number" and p.maximum is not None:
            step = p.step or (0.1 if "." in p.default else 1)
            spin = ttk.Spinbox(holder, textvariable=var, from_=p.minimum or 0, to=p.maximum, increment=step)
            spin.pack(side="right", fill="x", expand=True)
            inputs.append(spin)
        else:
            entry = ttk.Entry(holder, textvariable=var)
            if p.max_length:
                entry.configure(validate="key", validatecommand=(
                    self.register(lambda s, n=p.max_length: len(s) <= n), "%P"))
            entry.pack(side="right", fill="x", expand=True)
            inputs.append(entry)
        if p.description:
            desc = ttk.Label(frame, text=p.description, foreground=DIM, justify="left",
                             wraplength=max(self.canvas.winfo_width() - 40, 440))
            self.descriptions.append(desc)
            desc.pack(anchor="w", fill="x")
        var.trace_add("write", lambda *_, n=p.name: self.edited(n))
        self.rows[p.name] = Row(p, var, inputs, name, reset, elements)

    # ------------------------------------------------------------ showing --

    @property
    def current(self) -> str | None:
        name = self.set_var.get()
        return name if self.editor and name in self.editor.sets else None

    def show_set(self) -> None:
        """Fill every row from the selected set (or the defaults when there's none)."""
        ed = self.editor
        values = ed.values(self.current) if self.current else {p.name: p.default for p in (ed.params if ed else [])}
        self._loading = True
        try:
            for name, row in self.rows.items():
                self.put(row, values[name])
        finally:
            self._loading = False
        self.update_hint()
        self.update_states()

    def put(self, row: Row, value: str) -> None:
        p = row.param
        if row.elements:
            parts = [s.strip() for s in value.strip().strip("[]").split(",")] if value.strip("[] ") else []
            for ev, part in zip(row.elements, parts + [""] * len(row.elements)):
                ev.set(part)
        labels = dict(p.options)
        row.var.set(labels.get(value, value) if p.options else value)

    def value_of(self, row: Row) -> str:
        if row.elements:
            return "[" + ", ".join(ev.get().strip() for ev in row.elements) + "]"
        text = row.var.get()
        if row.param.options:
            by_label = {label: value for value, label in row.param.options}
            return by_label.get(text, text)
        return text

    def update_hint(self) -> None:
        ed = self.editor
        colour = DIM
        if not ed:
            text = "Open a model in the main window."
        elif ed.error:
            text, colour = ed.error, ERR
        elif ed.scad_error:
            text, colour = (f"{ed.scad_error}. If it's in iCloud Drive it may still be downloading; "
                            "ChromaSCAD keeps trying."), ERR
        elif not ed.params:
            text = "No Customizer parameters found in this model."
        elif not ed.sets:
            text = "No parameter sets yet. Click New to make one."
        else:
            text = ""
        self.hint_var.set(text)
        self.hint_label.configure(foreground=colour)
        if text:
            self.hint_label.pack(fill="x", after=self.set_buttons)
        else:
            self.hint_label.pack_forget()

    def update_states(self) -> None:
        """Enable what can be used now, mark edited rows, and show the unsaved note."""
        ed = self.editor
        usable = bool(ed and not ed.error)
        has_set = usable and self.current is not None
        for row in self.rows.values():
            editable = has_set and (not row.param.locked or self.unlock_var.get())
            for w in row.inputs:
                state = ("readonly" if isinstance(w, ttk.Combobox) else "normal") if editable else "disabled"
                w.configure(state=state)
            differs = has_set and ed.differs(self.current, row.param.name)
            row.name_label.configure(font=self.bold_font if differs else "TkDefaultFont")
            row.reset_btn.configure(state="normal" if differs and editable else "disabled")
            self.mark_validity(row)
        self.new_btn.configure(state="normal" if usable and ed.params else "disabled")
        for b in (self.dup_btn, self.rename_btn, self.delete_btn):
            b.configure(state="normal" if has_set else "disabled")
        self.save_btn.configure(state="normal" if usable and ed.sets else "disabled")
        self.revert_btn.configure(state="normal" if ed else "disabled")
        self.dirty_var.set("Unsaved changes" if ed and ed.dirty else "")

    def mark_validity(self, row: Row) -> None:
        bad = cp.check_value(row.param, self.value_of(row)) is not None
        for w in row.inputs:
            base = {ttk.Spinbox: "TSpinbox", ttk.Combobox: "TCombobox", ttk.Entry: "TEntry"}.get(type(w))
            if base:
                w.configure(style=f"Bad.{base}" if bad else base)

    # ------------------------------------------------------------ editing --

    def edited(self, name: str) -> None:
        if self._loading or not self.current:
            return
        row = self.rows[name]
        self.editor.set_value(self.current, name, self.value_of(row))
        self.update_states()

    def vector_edited(self, name: str) -> None:
        if not self._loading:
            self.edited(name)

    def reset_row(self, name: str) -> None:
        if self.current:
            self.editor.reset_value(self.current, name)
            self.show_set()

    def ask_name(self, title: str, initial: str) -> str | None:
        return simpledialog.askstring(title, "Name for the set:", initialvalue=initial, parent=self)

    def set_action(self, title: str, initial: str, action: Callable[[str], str]) -> None:
        name = self.ask_name(title, initial)
        if name is None:
            return
        try:
            created = action(name)
        except ValueError as e:
            messagebox.showerror("ChromaSCAD", str(e), parent=self)
            return
        self.set_var.set(created)
        self.refresh()

    def do_new(self) -> None:
        if self.editor and not self.editor.error:
            self.set_action("New set", "New set", self.editor.new_set)

    def do_duplicate(self) -> None:
        if src := self.current:
            self.set_action("Duplicate set", f"{src} copy", lambda n: self.editor.duplicate_set(src, n))

    def do_rename(self) -> None:
        if old := self.current:
            self.set_action("Rename set", old, lambda n: self.editor.rename_set(old, n))

    def do_delete(self) -> None:
        name = self.current
        if not name:
            return
        if not messagebox.askyesno("ChromaSCAD", f"Delete the set '{name}'?\nIt's removed from the file when you save.",
                                   parent=self):
            return
        try:
            self.editor.delete_set(name)
        except ValueError as e:
            messagebox.showerror("ChromaSCAD", str(e), parent=self)
            return
        self.set_var.set(next(iter(self.editor.sets)))
        self.refresh()

    def do_save(self) -> bool:
        if not self.editor:
            return False
        try:
            self.editor.save()
        except (ValueError, cs.ChromaError) as e:
            messagebox.showerror("ChromaSCAD", f"The parameter sets weren't saved.\n\n{e}", parent=self)
            return False
        self.update_states()
        self.on_saved()
        return True

    def do_revert(self) -> None:
        if self.editor:
            self.editor.reload()
            self.refresh()

    # ------------------------------------------------------ outside events --

    def confirm_discard(self) -> bool:
        """Before unsaved edits would be lost: True to go ahead, False to stay."""
        if not self.editor or not self.editor.dirty:
            return True
        answer = messagebox.askyesnocancel(
            "ChromaSCAD", f"Save your changes to the parameter sets of {self.editor.scad.name}?", parent=self)
        if answer is None:
            return False
        if answer:
            return self.do_save()
        self.do_revert()
        return True

    def file_changed(self) -> None:
        """The .scad or .json may have changed on disk. A new .scad re-reads the parameters;
        a new .json reloads, or asks first when there are unsaved edits."""
        ed = self.editor
        if not ed:
            return
        if ed.scad_changed():
            self.params_changed()
        if not ed.changed_on_disk():
            return
        if ed.dirty and not messagebox.askyesno(
                "ChromaSCAD", f"{ed.json_path.name} changed on disk. Reload it and discard your edits?\n\n"
                              "Choose No to keep editing; saving will then replace the file.", parent=self):
            ed.mark_seen()
            return
        self.do_revert()

    def params_changed(self) -> None:
        """The .scad changed: re-read its parameters, keeping the working sets."""
        if self.editor and self.editor.reload_params():
            self.refresh()

    def show(self) -> None:
        """Bring the window up. Color control is locked again every time it opens."""
        self.unlock_var.set(False)
        self.deiconify()
        self.lift()
        self.focus_set()

    def close(self) -> None:
        if not self.confirm_discard():
            return
        self.remember_geometry()
        self.withdraw()

    def remember_geometry(self) -> None:
        if self.winfo_ismapped():
            self.state["editor_geometry"] = self.geometry()
