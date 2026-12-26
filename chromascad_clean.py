# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Delete Outputs window: lists a model's output files, then deletes them.

chromascad.py decides which files those are, so this window and --clean always agree.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk

import chromascad as cs
from chromascad_editor import DIM, ERR


class CleanDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, scad: Path, out_root: Path, is_running: Callable[[], bool],
                 on_deleted: Callable[[list[Path]], None]):
        super().__init__(master)
        self.scad = scad
        self.out_root = out_root
        self.is_running = is_running
        self.on_deleted = on_deleted
        self.cleanup: cs.Cleanup | None = None
        self.all_var = tk.BooleanVar(self, value=False)  # always starts off
        self.summary_var = tk.StringVar(self)

        self.title("Delete Outputs")
        self.minsize(420, 300)
        self.geometry("520x400")
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"Permanently delete the outputs of {scad.name}?").pack(anchor="w")
        ttk.Label(body, text=f"In {out_root}", foreground=DIM, wraplength=490).pack(anchor="w")

        # Packed from the bottom up, so the list gives way first in a small window.
        buttons = ttk.Frame(body)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=self.destroy, default="active")
        self.cancel_btn.pack(side="right")
        self.delete_btn = ttk.Button(buttons, text="Delete", command=self.delete)
        self.delete_btn.pack(side="right", padx=(0, 8))
        self.summary_label = ttk.Label(body, textvariable=self.summary_var, wraplength=490)
        self.summary_label.pack(side="bottom", anchor="w", pady=(4, 0))
        self.all_chk = ttk.Checkbutton(body, text="Also delete every other STL and 3MF in this folder",
                                       variable=self.all_var, command=self.refresh)
        self.all_chk.pack(side="bottom", anchor="w", pady=(8, 0))

        files = ttk.Frame(body)
        files.pack(fill="both", expand=True, pady=(8, 0))
        scroll = ttk.Scrollbar(files)
        scroll.pack(side="right", fill="y")
        self.list_text = tk.Text(files, height=8, width=40, wrap="none", state="disabled",
                                 yscrollcommand=scroll.set)
        self.list_text.pack(side="left", fill="both", expand=True)
        self.list_text.tag_configure("dim", foreground=DIM)
        scroll.configure(command=self.list_text.yview)

        self.bind("<Return>", lambda _e: self.destroy())  # Return is Cancel, the default button
        self.bind("<Escape>", lambda _e: self.destroy())
        self.refresh()
        self.cancel_btn.focus_set()

    def refresh(self) -> None:
        """List what would be deleted with the box as it is now."""
        try:
            self.cleanup = cs.find_outputs(self.scad, self.out_root, self.all_var.get())
        except (cs.ChromaError, OSError) as e:
            self.cleanup = None
            self.show_list([])
            self.say(str(e), ERR)
        else:
            c = self.cleanup
            self.show_list([(str(p.relative_to(c.root)), "") for p in c.delete]
                           + [(f"Keeping {p.relative_to(c.root)} ({why})", "dim") for p, why in c.keep])
            self.say(c.describe() if c.delete else "There are no outputs to delete.")
        self.delete_btn.configure(state="normal" if self.cleanup and self.cleanup.delete else "disabled")

    def show_list(self, lines: list[tuple[str, str]]) -> None:
        self.list_text.configure(state="normal")
        self.list_text.delete("1.0", "end")
        for text, tag in lines:
            self.list_text.insert("end", text + "\n", tag)
        self.list_text.configure(state="disabled")

    def say(self, text: str, colour: str = "") -> None:
        self.summary_var.set(text)
        self.summary_label.configure(foreground=colour)

    def delete(self) -> None:
        if self.is_running():  # auto-render can start one while this window is open
            self.say("A render is running. Try again when it finishes.", ERR)
            return
        deleted, errors = cs.delete_outputs(self.cleanup)
        self.on_deleted(deleted)
        if errors:
            messagebox.showerror("Delete Outputs", "\n".join(errors[:10]), parent=self)
            self.refresh()
        else:
            self.destroy()
