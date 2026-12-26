#!/usr/bin/env python3
# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""ChromaSCAD GUI: browse to an OpenSCAD model and re-render it with one click.

A thin front end over chromascad.py. Renders run the CLI as a subprocess, so the
files, messages, and exit codes are exactly what the command line produces. The
CLI module is imported only to read parameter sets and color counts for display, and
to find and delete a model's outputs.

    python3 chromascad_gui.py [model.scad]        (macOS)
    python chromascad_gui.py [model.scad]         (Windows)
"""

from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, font, messagebox, ttk
except ImportError:
    sys.exit("The ChromaSCAD GUI needs Tk for Python. On Linux install python3-tk "
             "(Debian/Ubuntu) or python3-tkinter (Fedora); the command line tool works without it.")

import chromascad as cs
import chromascad_preview as pv
from chromascad_clean import CleanDialog
from chromascad_editor import (DIM, ERR, MAC, MOD, MOD_LABEL, OK, WARN, WINDOWS, EditorWindow, bind_all_wheel,
                               scroll_canvas_touchpad, scroll_canvas_wheel, unbind_all_wheel)

SCRIPT_DIR = Path(__file__).resolve().parent
CLI = SCRIPT_DIR / "chromascad.py"
DEFAULT_ROOT = Path.home()  # first-run browse folder; File ▸ Browse Folder… changes it


def state_dir() -> Path:
    """Per-user settings folder in each platform's usual place."""
    if MAC:
        return Path.home() / "Library" / "Application Support" / "ChromaSCAD"
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "ChromaSCAD"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "chromascad"


STATE_PATH = state_dir() / "gui_state.json"
MAX_RECENT = 10
POLL_FILES_MS = 1500  # how often to check the open model / JSON for edits
SETTLE_MS = 500  # auto-render waits until a saved file has stopped changing for this long

PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\] .* (ok|empty|failed) \(")
TOTAL_RE = re.compile(r"^Rendering (\d+) job")
# Lines that really are errors: OpenSCAD's ERROR: lines, the CLI's own errors, and a Python
# crash. Matching the bare word would also catch OpenSCAD's "Status: NoError" summary line.
ERROR_LINE_RE = re.compile(r"^(ERROR:|chromascad: error:|Traceback \(|[A-Za-z_.]*(Error|Exception): )")
DUMMY = "dummy:"


# --------------------------------------------------------------------------- #
# Processes
# --------------------------------------------------------------------------- #

# Start the CLI in its own process group so Cancel can stop it and every OpenSCAD it
# launched. On Windows also hide its console window.
if WINDOWS:
    PROCESS_GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
else:
    PROCESS_GROUP = {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop the CLI and every OpenSCAD job it started."""
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass  # already finished


# --------------------------------------------------------------------------- #
# Persistent state
# --------------------------------------------------------------------------- #

def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass  # losing GUI preferences is not worth interrupting the user


ICLOUD = (Path.home() / "iCloudDrive") if WINDOWS else (Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs")


def pretty(path: Path | str) -> str:
    """Shorten a path for display: iCloud Drive/… or ~/… instead of the full prefix."""
    p = Path(path)
    for base, label in ((ICLOUD, "iCloud Drive"), (Path.home(), "~")):
        try:
            return str(Path(label) / p.relative_to(base))
        except ValueError:
            pass
    return str(p)


def output_set_folders(scads: list[Path]) -> set[str]:
    """Names of parameter sets for these models; folders with these names hold ChromaSCAD output."""
    names: set[str] = set()
    for scad in scads:
        try:
            data = json.loads(scad.with_suffix(".json").read_text(encoding="utf-8"))
            names.update(cs.safe_names(list(data.get("parameterSets") or {})).values())
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
    return names


def set_count_label(scad: Path) -> str:
    """Tree column text: number of parameter sets in the model's JSON, if any."""
    js = scad.with_suffix(".json")
    if not js.exists():
        return "—"
    try:
        return str(len(json.loads(js.read_text(encoding="utf-8")).get("parameterSets") or {}))
    except (OSError, json.JSONDecodeError):
        return "?"


def file_mtimes(scad: Path) -> tuple:
    out = []
    for p in (scad, scad.with_suffix(".json")):
        try:
            out.append(p.stat().st_mtime)
        except OSError:
            out.append(None)
    return tuple(out)


# --------------------------------------------------------------------------- #
# Preview
# --------------------------------------------------------------------------- #

class PreviewPane(ttk.Frame):
    """A still picture of the last render's output for the parameter set the
    window selects, with a swatch per color that hides or shows that part."""

    MIN_SIZE = 40  # below this many pixels either way, don't draw
    RESIZE_MS = 200
    NOTHING = "Nothing rendered yet."
    NOT_RENDERED = "This set hasn't been rendered yet."
    LOADING = "Loading…"

    def __init__(self, master: tk.Misc, root: tk.Misc):
        super().__init__(master)
        self.root = root
        self.plans: dict[str, cs.SetPlan] = {}
        self.set_names: list[str] = []
        self.current = ""  # the set being shown
        self.cache: dict[str, dict] = {}  # set name -> parts, for this render
        self.hidden: set[int] = set()
        self.picture: pv.Picture | None = None
        self.generation = 0  # bumped for every redraw; older results are dropped
        self.shown_generation = 0
        self.stale = False
        self.since: float | None = None  # files older than this predate the render
        self.results: queue.Queue = queue.Queue()
        self.draining = False
        self.resize_id: str | None = None
        self.drain_id: str | None = None
        self.requested_size: tuple[int, int] | None = None  # of the newest picture asked for
        self.image: tk.PhotoImage | None = None
        self.swatches: dict[int, tk.Canvas] = {}

        head = ttk.Frame(self)
        head.pack(fill="x")
        self.note_var = tk.StringVar(value=self.NOTHING)
        ttk.Label(head, textvariable=self.note_var, foreground=DIM, anchor="e").pack(
            side="right", fill="x", expand=True)
        self.canvas = tk.Canvas(self, background="#%02x%02x%02x" % pv.BACKGROUND, highlightthickness=1,
                                highlightbackground="#c8c8c8", width=240, height=180)
        self.swatch_row = ttk.Frame(self, height=20)
        self.swatch_row.pack_propagate(False)  # a fixed height, so swatches appearing don't resize the canvas
        self.swatch_row.pack(side="bottom", fill="x", pady=(4, 0))  # packed first: the canvas gives up space, not it
        self.canvas.pack(fill="both", expand=True, pady=(4, 0))
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<Map>", self.on_resize)  # shown again at its old size: no <Configure> comes

    # ------------------------------------------------------ called by App --

    def show(self, plans: list[cs.SetPlan], since: float | None = None) -> None:
        """A new render finished: preview its sets, keeping the current set by name.
        since is when the render started; older files aren't its output."""
        self.since = since
        self.plans = {p.name: p for p in plans}
        self.set_names = list(self.plans)
        self.cache = {}
        self.stale = False
        if self.current not in self.plans:
            self.current = self.set_names[0] if self.set_names else ""
        self.redraw()

    def select(self, name: str) -> None:
        """Show this set; if the last render didn't make it, say so."""
        if name != self.current:  # until its own picture comes, show nothing of the last set's
            self.canvas.delete("all")
            self.picture = self.image = None
            self.build_swatches(self.cache.get(name) or {})  # a set read before: its own colors
            self.note_var.set(self.LOADING)
        self.current = name
        self.redraw()

    def mark_stale(self) -> None:
        self.stale = True
        self.update_note()

    def clear(self) -> None:
        self.generation += 1
        self.shown_generation = self.generation
        self.plans, self.set_names, self.cache = {}, [], {}
        self.hidden = set()
        self.picture = self.image = None
        self.stale = False
        self.current = ""
        self.canvas.delete("all")
        self.build_swatches({})
        self.note_var.set(self.NOTHING)

    # ----------------------------------------------------------- drawing --

    def redraw(self) -> None:
        self.generation += 1
        name = self.current
        plan = self.plans.get(name)
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if not self.canvas.winfo_ismapped():
            width = height = 0  # squeezed out of view: its reported size is stale
        self.requested_size = (width, height)
        if plan is None and name:  # a set the last render didn't make: say so, show nothing
            self.shown_generation = self.generation
            self.canvas.delete("all")
            self.picture = self.image = None
            self.build_swatches({})
            self.note_var.set(self.NOT_RENDERED)
            return
        if plan is None or width < self.MIN_SIZE or height < self.MIN_SIZE:
            self.shown_generation = self.generation
            if plan is not None:  # no room now; drop the old picture so it can't pass for this one
                self.canvas.delete("all")
                self.picture = self.image = None
                if self.note_var.get() == self.LOADING:
                    self.note_var.set("")  # nothing is coming until there's room
            return
        gen, hidden, cached, since = self.generation, set(self.hidden), self.cache.get(name), self.since

        def work() -> None:
            try:
                parts = cached if cached is not None else pv.load_parts(plan, since)
                pic = pv.render(parts, hidden, width, height) if parts else None
                self.results.put((gen, name, parts, pic, None))
            except Exception as e:  # a broken file must not break the pane
                self.results.put((gen, name, {}, None, e))

        threading.Thread(target=work, daemon=True).start()
        if not self.draining:
            self.draining = True
            self.drain_id = self.root.after(50, self.drain)

    def drain(self) -> None:
        try:
            while True:
                gen, name, parts, pic, error = self.results.get_nowait()
                if gen == self.generation:
                    self.display(name, parts, pic, error)
        except queue.Empty:
            pass
        if self.shown_generation != self.generation:
            self.drain_id = self.root.after(50, self.drain)
        else:
            self.draining, self.drain_id = False, None

    def display(self, name: str, parts: dict, pic: pv.Picture | None, error: Exception | None) -> None:
        self.shown_generation = self.generation
        if error is None:  # a failed read is tried again next time
            self.cache[name] = parts
        if set(parts) != set(self.swatches):
            self.build_swatches(parts)
        else:
            for color in parts:
                self.paint_swatch(color, parts[color] is None)
        self.picture = pic
        self.canvas.delete("all")
        if pic is None:
            self.image = None
            self.note_var.set(f"Couldn't read the output: {error}" if error else self.NOTHING)
            return
        self.image = tk.PhotoImage(data=pic.ppm, format="ppm")
        self.canvas.create_image(self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2,
                                 image=self.image)
        self.update_note()

    def update_note(self) -> None:
        if self.picture is None:
            return
        bits = (["simplified"] if self.picture.simplified else []) + (["from previous render"] if self.stale else [])
        self.note_var.set("  ·  ".join(bits))

    def on_resize(self, _event) -> None:
        if self.resize_id:
            self.root.after_cancel(self.resize_id)
        self.resize_id = self.root.after(self.RESIZE_MS, self.resized)

    def resized(self) -> None:
        self.resize_id = None
        if self.plans and (self.canvas.winfo_width(), self.canvas.winfo_height()) != self.requested_size:
            self.redraw()

    def destroy(self) -> None:
        for after_id in (self.resize_id, self.drain_id):
            if after_id:
                self.root.after_cancel(after_id)
        super().destroy()

    # ---------------------------------------------------------- swatches --

    def build_swatches(self, parts: dict) -> None:
        for w in self.swatch_row.winfo_children():
            w.destroy()
        self.swatches = {}
        for color in sorted(parts):
            sw = tk.Canvas(self.swatch_row, width=14, height=14, highlightthickness=0, cursor="hand2")
            sw.pack(side="left", padx=(0 if not self.swatches else 8, 3))
            sw.bind("<Button-1>", lambda e, c=color: self.toggle(c))
            ttk.Label(self.swatch_row, text=str(color), foreground=DIM).pack(side="left")
            self.swatches[color] = sw
            self.paint_swatch(color, parts[color] is None)

    def paint_swatch(self, color: int, empty: bool) -> None:
        sw = self.swatches[color]
        sw.delete("all")
        fill = cs.PALETTE[(color - 1) % len(cs.PALETTE)]
        if empty:
            sw.create_rectangle(1, 1, 13, 13, outline="#9e9e9e", fill="#dddddd")
            sw.create_line(3, 3, 12, 12, fill="#9e9e9e")
            sw.create_line(12, 3, 3, 12, fill="#9e9e9e")
            sw.configure(cursor="")
        elif color in self.hidden:
            sw.create_rectangle(2, 2, 13, 13, outline=fill, width=2)
        else:
            sw.create_rectangle(1, 1, 13, 13, outline="#555555", fill=fill)

    def toggle(self, color: int) -> None:
        if self.cache.get(self.current, {}).get(color) is None:
            return  # an empty color has nothing to hide
        self.hidden ^= {color}
        self.paint_swatch(color, False)
        self.redraw()


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #

class App:
    def __init__(self, root: tk.Tk, initial: Path | None):
        self.root = root
        self.state = load_state()
        try:
            self.cfg = cs.load_config()
            cfg_error = None
        except cs.ChromaError as e:
            self.cfg, cfg_error = dict(cs.DEFAULT_CONFIG), str(e)

        self.model: Path | None = None
        self.last_plans: list[cs.SetPlan] = []
        self.render_since: float | None = None
        self.has_json = False
        self.set_vars: dict[str, tk.BooleanVar] = {}
        self.set_rows: dict[str, ttk.Label] = {}  # set name -> its name label in the list
        self.mtimes: tuple | None = None
        self.proc: subprocess.Popen | None = None
        self.lines: queue.Queue = queue.Queue()
        self.cancelled = False
        self.started = 0.0
        self.render_no = 0
        self.compact = False
        self.pending_mtimes: tuple | None = None  # a change seen, waiting for it to settle
        self.clean_win: CleanDialog | None = None  # the Delete Outputs window, last opened
        self.editor_win: EditorWindow | None = None  # the Customize window, made when first opened

        opts = self.state.get("options", {})
        self.threemf_var = tk.BooleanVar(value=opts.get("threemf", bool(self.cfg.get("render_combined_colors", True))))
        self.merge_var = tk.BooleanVar(value=opts.get("merge", bool(self.cfg.get("merge_sets", False))))
        self.keep_stl_var = tk.BooleanVar(value=opts.get("keep_stl", True))
        self.subfolders_var = tk.BooleanVar(value=opts.get("subfolders", bool(self.cfg.get("separate_subfolders", True))))
        self.verbose_var = tk.BooleanVar(value=opts.get("verbose", False))
        self.auto_var = tk.BooleanVar(value=opts.get("auto_render", False))
        self.jobs_var = tk.StringVar(value=str(opts.get("jobs", self.cfg.get("jobs") or 0)))
        self.out_var = tk.StringVar(value=opts.get("out", ""))
        self.output_open = tk.BooleanVar(value=opts.get("output_open", False))

        browse_root = Path(self.state.get("root") or DEFAULT_ROOT)
        self.browse_root = browse_root if browse_root.is_dir() else DEFAULT_ROOT

        self.build_ui()
        self.build_menu()
        self.populate_root()
        self.sync_stl_option()
        self.set_log(bool(self.state.get("log_open", False)))

        if geo := self.state.get("geometry"):
            self.root.geometry(geo)
        # Long labels must not move the divider; place it once the window is drawn.
        self.root.after_idle(self.place_sash)
        if self.state.get("compact"):
            self.set_compact(True, startup=True)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        start = initial or (Path(self.state["last"]) if self.state.get("last") else None)
        if start and start.is_file():
            self.open_model(start)
        if cfg_error:
            self.log(f"config.json: {cfg_error} (using built-in defaults)\n", "warn")
        self.poll_id = self.root.after(POLL_FILES_MS, self.poll_files)

    # ----------------------------------------------------------------- UI --

    def build_ui(self) -> None:
        self.root.title("ChromaSCAD")
        if not MAC and not WINDOWS and "clam" in ttk.Style().theme_names():
            ttk.Style().theme_use("clam")  # Tk's Linux default theme looks dated
            # clam fills the progress bar in nearly the trough's grey; make it visible.
            ttk.Style().configure("Horizontal.TProgressbar", background="#1e88e5")
        self.root.minsize(860, 560)
        self.root.geometry("1100x720")

        self.bold_font = font.nametofont("TkDefaultFont").copy()
        self.bold_font.configure(weight="bold")

        # Bars first, so the body is what gives up space when the window is small.
        self.build_toolbar()
        self.build_statusbar()
        # The body over the log drawer; the log is added only while it is open.
        self.vpanes = ttk.PanedWindow(self.root, orient="vertical")
        self.vpanes.pack(fill="both", expand=True)
        self.body = ttk.Frame(self.vpanes)
        self.vpanes.add(self.body, weight=1)
        # Not from inside the panes' own layout pass: a sash moved there isn't laid out.
        self.body.bind("<Configure>", lambda e: self.root.after_idle(self.fit_log))
        self.build_log()
        self.build_right_panel()
        self.panes = ttk.PanedWindow(self.body, orient="horizontal")
        self.panes.pack(fill="both", expand=True)
        self.build_sidebar()
        self.preview = PreviewPane(self.panes, self.root)
        self.preview.configure(padding=(8, 8, 8, 8))
        self.panes.add(self.preview, weight=3)

        # Bind both cases: with Caps Lock on, Tk reports the upper-case key.
        for key in ("r", "R"):
            self.root.bind_all(f"<{MOD}-{key}>", lambda e: self.render())
        for key in ("o", "O"):
            self.root.bind_all(f"<{MOD}-{key}>", lambda e: self.open_dialog())
        self.root.bind_all(f"<{MOD}-period>", lambda e: self.cancel())
        self.root.bind_all("<Escape>", lambda e: self.cancel())
        self.root.bind_all(f"<{MOD}-backslash>", lambda e: self.toggle_compact())
        for key in ("e", "E"):
            self.root.bind_all(f"<{MOD}-{key}>", lambda e: self.open_editor())

    def build_toolbar(self) -> None:
        """Model name and folder on the left; Auto-render, Customize… and Render on the right."""
        title_font = font.nametofont("TkDefaultFont").copy()
        size = title_font.cget("size")  # negative = pixels, positive = points
        title_font.configure(size=size + 2 if size > 0 else size - 3, weight="bold")

        bar = ttk.Frame(self.root, padding=(12, 8))
        bar.pack(side="top", fill="x")
        self.toolbar = bar
        self.render_btn = ttk.Button(bar, text=self.render_label(), command=self.primary_action,
                                     state="disabled", default="active")
        self.render_btn.pack(side="right")
        self.customize_btn = ttk.Button(bar, text="Customize…", command=self.open_editor, state="disabled")
        self.customize_btn.pack(side="right", padx=(0, 6))
        self.auto_chk = ttk.Checkbutton(bar, text="Auto-render on save", variable=self.auto_var,
                                        command=self.auto_toggled)
        self.auto_chk.pack(side="right", padx=(0, 12))

        names = ttk.Frame(bar)
        names.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.title_var = tk.StringVar(value="No model open")
        self.path_var = tk.StringVar(value="Pick a .scad file on the left, or File ▸ Open…")
        # width=1: a long name or folder elides instead of widening the window.
        ttk.Label(names, textvariable=self.title_var, font=title_font, width=1).pack(fill="x")
        ttk.Label(names, textvariable=self.path_var, foreground=DIM, width=1).pack(fill="x")
        ttk.Separator(self.root).pack(side="top", fill="x")

    def build_statusbar(self) -> None:
        """Status text on the left; progress while rendering, Show outputs, Log and the view toggle."""
        bar = ttk.Frame(self.root, padding=(10, 4))
        bar.pack(side="bottom", fill="x")
        self.statusbar = bar
        self.view_btn = ttk.Button(bar, text="Compact view", command=self.toggle_compact)
        self.view_btn.pack(side="right")
        self.log_btn = ttk.Button(bar, text="Log ▴", command=self.toggle_log)
        self.log_btn.pack(side="right", padx=(0, 6))
        self.reveal_btn = ttk.Button(bar, text="Show outputs", command=self.reveal, state="disabled")
        self.reveal_btn.pack(side="right", padx=(0, 6))
        # Packed just left of Show outputs while a render runs.
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=1, length=140)
        self.status_label = ttk.Label(bar, text="", anchor="w", width=1)
        self.status_label.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Separator(self.root).pack(side="bottom", fill="x")

    def build_log(self) -> None:
        """The render log, a drawer between the body and the status bar opened by Log ▴."""
        self.log_open = False
        self.log_fitted: tuple | None = None  # (pane height, sash, body's need) fit_log last left
        self.log_frame = ttk.Frame(self.vpanes, padding=(8, 6, 8, 6))
        self.log_text = tk.Text(self.log_frame, wrap="none", font="TkFixedFont", height=10, width=40,
                                state="disabled", borderwidth=1, relief="solid")
        lsb = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=lsb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        for tag, colour in (("ok", OK), ("warn", WARN), ("err", ERR), ("dim", DIM)):
            self.log_text.tag_configure(tag, foreground=colour)
        self.log_text.tag_configure("bold", font=self.bold_font)

    def build_sidebar(self) -> None:
        """The file browser, with Folder… and ↻ in its header."""
        left = ttk.Frame(self.panes, padding=(8, 8, 4, 8))
        bar = ttk.Frame(left)
        bar.pack(fill="x")
        self.root_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.root_var, anchor="w", width=1).pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="↻", width=2, command=self.populate_root).pack(side="right")
        ttk.Button(bar, text="Folder…", command=self.choose_root).pack(side="right", padx=(0, 4))

        tf = ttk.Frame(left)
        tf.pack(fill="both", expand=True, pady=(6, 0))
        self.tree = ttk.Treeview(tf, columns=("sets",), selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("sets", text="Sets")
        self.tree.column("#0", width=160)
        self.tree.column("sets", width=48, anchor="center", stretch=False)
        self.tree.tag_configure("scad", font=self.bold_font)
        tsb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        tsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewOpen>>", self.on_tree_open)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)
        self.panes.add(left, weight=1)
        self.left_pane = left

    def build_right_panel(self) -> None:
        """Parameter sets (a scrolling list) over the collapsible Output section."""
        panel = ttk.Frame(self.body, width=280, padding=(8, 8, 10, 8))
        panel.pack_propagate(False)  # a fixed width; its height follows the body
        panel.pack(side="right", fill="y")
        self.right_panel = panel

        head = ttk.Frame(panel)
        head.pack(side="top", fill="x")
        ttk.Label(head, text="Parameter sets", font=self.bold_font).pack(side="left")
        self.none_btn = ttk.Button(head, text="None", width=5, command=lambda: self.check_all(False))
        self.all_btn = ttk.Button(head, text="All", width=5, command=lambda: self.check_all(True))
        self.none_btn.pack(side="right")
        self.all_btn.pack(side="right", padx=(0, 4))
        self.params_var = tk.StringVar()
        ttk.Label(panel, textvariable=self.params_var, foreground=DIM, wraplength=250).pack(
            side="top", anchor="w")

        self.build_output_section(panel)  # packed at the bottom before the list takes the rest
        ttk.Separator(panel).pack(side="bottom", fill="x", pady=(8, 6))
        self.build_set_list(panel)

    def build_set_list(self, panel: ttk.Frame) -> None:
        box = ttk.Frame(panel)
        box.pack(side="top", fill="both", expand=True, pady=(6, 0))
        self.sets_box = box
        bg = ttk.Style().lookup("TFrame", "background")
        self.sets_canvas = tk.Canvas(box, highlightthickness=0, borderwidth=0, width=1, height=1,
                                     **({"background": bg} if bg else {}))
        self.sets_sb = ttk.Scrollbar(box, orient="vertical", command=self.sets_canvas.yview)
        self.sets_canvas.configure(yscrollcommand=self.sets_scrolled)
        self.sets_canvas.pack(side="left", fill="both", expand=True)
        self.sets_frame = ttk.Frame(self.sets_canvas)
        sets_id = self.sets_canvas.create_window(0, 0, window=self.sets_frame, anchor="nw")
        self.sets_frame.bind("<Configure>", lambda e: self.sets_canvas.configure(
            scrollregion=self.sets_canvas.bbox("all")))
        self.sets_canvas.bind("<Configure>", lambda e: self.sets_canvas.itemconfigure(sets_id, width=e.width))
        box.bind("<Enter>", lambda e: bind_all_wheel(self.root, self.on_sets_wheel, self.on_sets_touchpad))
        box.bind("<Leave>", self.sets_left)

    def sets_scrolled(self, first: str, last: str) -> None:
        """The scrollbar shows only when the sets don't all fit."""
        self.sets_sb.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.sets_sb.pack_forget()
        elif not self.sets_sb.winfo_manager():
            self.sets_sb.pack(side="right", fill="y", before=self.sets_canvas)

    def on_sets_wheel(self, event) -> None:
        scroll_canvas_wheel(self.sets_canvas, event)

    def on_sets_touchpad(self, event) -> None:
        scroll_canvas_touchpad(self.sets_canvas, event)

    def sets_left(self, _event) -> None:
        # Moving onto a row inside the list also counts as leaving it; only a real exit unbinds.
        inside = self.root.winfo_containing(*self.root.winfo_pointerxy())
        if inside is None or not str(inside).startswith(str(self.sets_box)):
            unbind_all_wheel(self.root)

    def build_output_section(self, panel: ttk.Frame) -> None:
        """A one-line summary of the output options; opens to show them all."""
        out = ttk.Frame(panel)
        out.pack(side="bottom", fill="x")
        self.output_btn = ttk.Button(out, text="▸ Output", style="Toolbutton", command=self.toggle_output)
        self.output_btn.pack(anchor="w")
        self.output_summary_var = tk.StringVar()
        ttk.Label(out, textvariable=self.output_summary_var, foreground=DIM, wraplength=250).pack(anchor="w")

        body = self.output_body = ttk.Frame(out)
        folder = ttk.Frame(body)
        folder.pack(fill="x")
        ttk.Label(folder, text="Folder:").pack(side="left")
        self.out_label = ttk.Label(folder, anchor="w", width=1)
        self.out_label.pack(side="left", fill="x", expand=True, padx=(4, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(2, 4))
        ttk.Button(buttons, text="Choose…", command=self.choose_out).pack(side="left")
        ttk.Button(buttons, text="Next to model", command=lambda: self.set_out("")).pack(side="left", padx=(4, 0))
        ttk.Checkbutton(body, text="3MF per set", variable=self.threemf_var,
                        command=self.sync_stl_option).pack(anchor="w")
        self.merge_chk = ttk.Checkbutton(body, text="One 3MF with all sets", variable=self.merge_var,
                                         command=self.sync_stl_option)
        self.merge_chk.pack(anchor="w")
        self.keep_stl_chk = ttk.Checkbutton(body, text="Keep STLs", variable=self.keep_stl_var)
        self.keep_stl_chk.pack(anchor="w")
        ttk.Checkbutton(body, text="Per-set subfolders", variable=self.subfolders_var).pack(anchor="w")
        ttk.Checkbutton(body, text="Verbose", variable=self.verbose_var).pack(anchor="w")
        jobs = ttk.Frame(body)
        jobs.pack(fill="x", pady=(4, 0))
        ttk.Label(jobs, text="Jobs:").pack(side="left")
        ttk.Spinbox(jobs, from_=0, to=256, width=4, textvariable=self.jobs_var).pack(side="left", padx=(4, 4))
        ttk.Label(jobs, text="(0 = all cores)", foreground=DIM).pack(side="left")

        self.out_var.trace_add("write", lambda *_: self.update_out_label())
        for var in (self.out_var, self.threemf_var, self.merge_var):
            var.trace_add("write", lambda *_: self.update_output_summary())
        self.update_out_label()
        self.update_output_summary()
        self.show_output()

    def toggle_output(self) -> None:
        self.output_open.set(not self.output_open.get())
        self.show_output()

    def show_output(self) -> None:
        if self.output_open.get():
            self.output_body.pack(fill="x", pady=(6, 0))
        else:
            self.output_body.pack_forget()
        self.output_btn.configure(text="▾ Output" if self.output_open.get() else "▸ Output")
        self.root.after_idle(self.fit_log)  # the panel's needs changed; once they're measured

    def toggle_log(self) -> None:
        self.set_log(not self.log_open)

    def set_log(self, open_: bool) -> None:
        """Open or close the log drawer above the status bar. Opening gives it its own
        height; asking for it open when it already is leaves a height the user dragged."""
        opening = open_ and not self.log_open
        if open_ != self.log_open:
            if open_:
                self.vpanes.add(self.log_frame, weight=0)
            else:
                self.vpanes.forget(self.log_frame)
            self.log_open = open_
        self.log_btn.configure(text="Log ▾" if open_ else "Log ▴")
        if opening and self.vpanes.winfo_ismapped():  # at startup, the first <Configure> fits it
            self.root.update_idletasks()  # lay the drawer out first, or the sash placed next is lost
            self.fit_log(reset=True)

    def body_min_height(self) -> int:
        """The height the body needs: in full view, all of the right panel with a few set rows."""
        if self.compact:
            return 160  # the preview, a picture big enough to draw, and its color swatches
        panel = self.right_panel
        _, top, _, bottom = (int(str(p)) for p in panel.cget("padding"))
        height = top + bottom
        for w in panel.pack_slaves():
            pady = [int(n) for n in re.findall(r"\d+", str(w.pack_info()["pady"]))]
            height += sum(pady) * (2 if len(pady) == 1 else 1)
            height += 60 if w is self.sets_box else w.winfo_reqheight()
        return height

    def fit_log(self, reset: bool = False) -> None:
        """Keep the open log from squeezing the body below what it needs; the log gives way.
        reset gives the log its own height back, as far as there's room (it was opened, or
        the view changed); otherwise a size the user dragged it to stays."""
        if not self.log_open:
            return
        total, pos = self.vpanes.winfo_height(), self.vpanes.sashpos(0)
        if total <= 1:
            return  # not drawn yet; the body's <Configure> calls again
        need = min(self.body_min_height(), total)
        if not reset and (total, pos, need) == self.log_fitted:
            return  # nothing changed since last time
        want = max(need, (total - self.log_frame.winfo_reqheight()) if reset else pos)
        if want != pos:
            pos = self.vpanes.sashpos(0, want)  # Tk may stop short of it; don't keep asking
        self.log_fitted = (total, pos, need)

    def build_menu(self) -> None:
        menubar = tk.Menu(self.root)
        filem = self.file_menu = tk.Menu(menubar, tearoff=False)
        filem.add_command(label="Open…", accelerator=f"{MOD_LABEL}O", command=self.open_dialog)
        self.recent_menu = tk.Menu(filem, tearoff=False)
        filem.add_cascade(label="Open Recent", menu=self.recent_menu)
        filem.add_separator()
        filem.add_command(label="Browse Folder…", command=self.choose_root)
        filem.add_command(label="Show Outputs in Finder", command=self.reveal)
        filem.add_command(label="Delete Outputs…", command=self.delete_outputs, state="disabled")
        filem.add_separator()
        filem.add_command(label="Customize Parameters…", accelerator=f"{MOD_LABEL}E", command=self.open_editor)
        menubar.add_cascade(label="File", menu=filem)
        renderm = tk.Menu(menubar, tearoff=False)
        renderm.add_command(label="Render", accelerator=f"{MOD_LABEL}R", command=self.render)
        renderm.add_command(label="Cancel", accelerator=f"{MOD_LABEL}.", command=self.cancel)
        renderm.add_separator()
        renderm.add_checkbutton(label="Auto-render on Save", variable=self.auto_var, command=self.auto_toggled)
        menubar.add_cascade(label="Render", menu=renderm)
        viewm = tk.Menu(menubar, tearoff=False)
        self.compact_var = tk.BooleanVar(value=False)
        viewm.add_checkbutton(label="Compact View", accelerator=f"{MOD_LABEL}\\", variable=self.compact_var,
                              command=lambda: self.set_compact(self.compact_var.get()))
        menubar.add_cascade(label="View", menu=viewm)
        self.root.config(menu=menubar)
        self.update_recent_menu()

    def update_recent_menu(self) -> None:
        self.recent_menu.delete(0, "end")
        recent = [p for p in self.state.get("recent", []) if Path(p).is_file()]
        if not recent:
            self.recent_menu.add_command(label="(none)", state="disabled")
        for p in recent:
            self.recent_menu.add_command(label=f"{Path(p).name}  —  {Path(p).parent.name}",
                                         command=lambda p=p: self.open_model(Path(p)))

    # ------------------------------------------------------------ browser --

    def populate_root(self) -> None:
        self.root_var.set(pretty(self.browse_root))
        self.tree.delete(*self.tree.get_children(""))
        self.populate("", self.browse_root)
        if self.model:
            self.select_in_tree(self.model)

    def populate(self, iid: str, folder: Path) -> None:
        self.tree.delete(*self.tree.get_children(iid))
        try:
            entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as e:
            self.tree.insert(iid, "end", iid=DUMMY + "err:" + str(folder), text=f"(can't read: {e.strerror})")
            return
        hidden = output_set_folders([p for p in entries if p.suffix.lower() == ".scad"])
        for p in entries:
            if p.name.startswith(".") or (p.name in hidden and p.is_dir()):
                continue
            if p.is_dir():
                node = self.tree.insert(iid, "end", iid=str(p), text=p.name, values=("",))
                self.tree.insert(node, "end", iid=DUMMY + str(p), text="…")
            elif p.suffix.lower() == ".scad":
                self.tree.insert(iid, "end", iid=str(p), text=p.name,
                                 values=(set_count_label(p),), tags=("scad",))

    def ensure_populated(self, iid: str) -> None:
        kids = self.tree.get_children(iid)
        if len(kids) == 1 and kids[0].startswith(DUMMY):
            self.populate(iid, Path(iid))

    def on_tree_open(self, _event) -> None:
        self.ensure_populated(self.tree.focus())

    def on_tree_select(self, _event) -> None:
        sel = self.tree.selection()
        if sel and sel[0].lower().endswith(".scad") and not sel[0].startswith(DUMMY):
            path = Path(sel[0])
            if path != self.model:
                self.open_model(path)

    def select_in_tree(self, path: Path) -> None:
        try:
            rel = path.relative_to(self.browse_root)
        except ValueError:
            self.tree.selection_set(())
            return
        node = self.browse_root
        for part in rel.parts[:-1]:
            node = node / part
            if not self.tree.exists(str(node)):
                return
            self.ensure_populated(str(node))
            self.tree.item(str(node), open=True)
        if self.tree.exists(str(path)):
            self.tree.selection_set(str(path))
            self.tree.see(str(path))

    def choose_root(self) -> None:
        d = filedialog.askdirectory(initialdir=self.browse_root, title="Folder to browse")
        if d:
            self.browse_root = Path(d)
            self.state["root"] = d
            save_state(self.state)
            self.populate_root()

    # -------------------------------------------------------------- model --

    def open_dialog(self) -> None:
        start = self.model.parent if self.model else self.browse_root
        f = filedialog.askopenfilename(initialdir=start, title="Open OpenSCAD model",
                                       filetypes=[("OpenSCAD", "*.scad"), ("All files", "*")])
        if f:
            self.open_model(Path(f))

    def open_model(self, path: Path) -> None:
        if self.running:
            self.set_status("Finish or cancel the current render before switching models.", WARN)
            if self.model:
                self.select_in_tree(self.model)
            return
        path = path.expanduser().resolve()
        if self.editor_win and path != self.model and not self.editor_win.confirm_discard():
            if self.model:
                self.select_in_tree(self.model)
            return
        if path != self.model:
            self.set_vars = {}
            self.preview.clear()
        self.model = path
        recent = [str(path)] + [p for p in self.state.get("recent", []) if p != str(path)]
        self.state["recent"] = recent[:MAX_RECENT]
        self.state["last"] = str(path)
        save_state(self.state)
        self.update_recent_menu()

        self.title_var.set(path.stem)
        self.path_var.set(pretty(path.parent))
        self.reload_model()
        self.select_in_tree(path)
        self.clear_log()
        self.progress.configure(value=0, maximum=1)
        self.set_status(self.ready_text(), None)
        self.render_btn.configure(state="normal")
        self.reveal_btn.configure(state="normal")
        self.customize_btn.configure(state="normal")
        self.update_clean_menu()
        names = list(self.set_vars) if self.has_json else []
        if names and self.preview.current not in names:
            self.preview_set(names[0])
        if self.editor_win and (not self.editor_win.editor or self.editor_win.editor.scad != path):
            self.editor_win.load(path)

    def reload_model(self) -> None:
        """Re-read parameter sets and color counts, keeping checkbox choices by name."""
        for w in self.sets_frame.winfo_children():
            w.destroy()
        self.mtimes = file_mtimes(self.model)
        try:
            json_path, sets = cs.load_param_sets(self.model)
            scad_default = cs.scad_default_color_count(self.model)
        except (cs.ChromaError, OSError) as e:
            self.has_json = False
            self.params_var.set("")
            self.set_rows = {}
            ttk.Label(self.sets_frame, text=str(e), foreground=ERR, wraplength=250).pack(anchor="w")
            self.sync_stl_option()
            self.update_render_label()
            self.update_output_summary()
            return

        self.has_json = json_path is not None
        self.params_var.set(json_path.name if json_path else "No JSON. Renders the .scad defaults.")
        for b in (self.all_btn, self.none_btn):
            b.configure(state="normal" if self.has_json and len(sets) > 1 else "disabled")
        self.sync_stl_option()

        old = {k: v.get() for k, v in self.set_vars.items()}
        self.set_vars, self.set_rows = {}, {}
        for name, params in sets.items():
            try:
                n = cs.color_count(params, None, scad_default, name)
                desc, colour = f"{n} color{'s' if n != 1 else ''}", None
                if scad_default is None and "CC_COLOR_COUNT" not in params:
                    desc = "1 color (no CC_COLOR_COUNT)"
            except cs.ChromaError:
                desc, colour = "CC_COLOR_COUNT must be a number", ERR
            var = tk.BooleanVar(value=old.get(name, True))
            var.trace_add("write", lambda *_: self.update_render_label())
            self.set_vars[name] = var
            row = ttk.Frame(self.sets_frame)
            row.pack(fill="x", pady=1)
            chk = ttk.Checkbutton(row, variable=var)  # ticks only; the name previews
            chk.pack(side="left")
            if not self.has_json:
                chk.configure(state="disabled")
            count = ttk.Label(row, text=desc, foreground=colour or DIM, cursor="hand2")
            count.pack(side="right", padx=(6, 0))
            label = ttk.Label(row, text=name, anchor="w", width=1, cursor="hand2")
            label.pack(side="left", fill="x", expand=True)
            for w in (label, count):
                w.bind("<Button-1>", lambda e, n=name: self.preview_set(n))
            self.set_rows[name] = label
        self.highlight_row()
        self.update_render_label()
        self.update_output_summary()

    def preview_set(self, name: str) -> None:
        """Show this set in the preview and mark its row."""
        self.preview.select(name)
        self.highlight_row()

    def highlight_row(self) -> None:
        for name, label in self.set_rows.items():
            label.configure(font=self.bold_font if name == self.preview.current else "")

    def render_label(self) -> str:
        if self.running:
            return f"Cancel   {MOD_LABEL}."
        n = sum(v.get() for v in self.set_vars.values()) if self.has_json else 0
        text = f"Render {n} set{'s' if n != 1 else ''}" if n else "Render"
        return f"{text}   {MOD_LABEL}R"

    def update_render_label(self) -> None:
        self.render_btn.configure(text=self.render_label())

    def primary_action(self) -> None:
        """The Render button: Cancel while a render runs."""
        if self.running:
            self.cancel()
        else:
            self.render()

    def check_all(self, value: bool) -> None:
        for v in self.set_vars.values():
            v.set(value)

    def poll_files(self) -> None:
        """Pick up edits to the open .scad / .json (new sets, changed color counts), and
        re-render them when auto-render is on."""
        self.root.after_cancel(self.poll_id)  # a direct call must not start a second timer
        delay = POLL_FILES_MS
        current = file_mtimes(self.model) if self.model else None
        if self.editor_win:
            try:
                self.editor_win.file_changed()
            except Exception as e:  # an editor fault must never stop file watching and auto-render
                self.log(f"Parameter editor: {e}\n", "err")
        if self.model and not self.running and current != self.mtimes:
            if not self.auto_var.get():
                self.pending_mtimes = None
                self.reload_model()
                self.update_set_count()
            elif current != self.pending_mtimes:
                # Saw a change: check again shortly, so a file still being written isn't rendered.
                self.pending_mtimes = current
                delay = SETTLE_MS
            else:
                self.pending_mtimes = None
                self.mtimes = current  # one render per save, even if this one can't start
                self.update_set_count()
                self.render(auto=True)
        self.poll_id = self.root.after(delay, self.poll_files)

    def update_set_count(self) -> None:
        if self.tree.exists(str(self.model)):
            self.tree.set(str(self.model), "sets", set_count_label(self.model))

    def open_editor(self) -> None:
        """Show the Customize window for the open model."""
        if not self.model:
            return
        if not self.editor_win:
            self.editor_win = EditorWindow(self.root, self.state, self.editor_saved)
        if not self.editor_win.editor or self.editor_win.editor.scad != self.model:
            self.editor_win.load(self.model)
        self.editor_win.show()

    def editor_saved(self) -> None:
        self.poll_files()  # show the saved sets now, and auto-render them when that's on

    def auto_toggled(self) -> None:
        self.pending_mtimes = None
        if self.model and not self.running:
            self.set_status(self.ready_text(), None)

    def ready_text(self) -> str:
        if self.auto_var.get():
            return f"Ready. Renders each time the model is saved, or press Render ({MOD_LABEL}R)."
        return f"Ready. Press Render ({MOD_LABEL}R)."

    # ------------------------------------------------------------ options --

    @property
    def merging(self) -> bool:
        """The merged 3MF needs parameter sets; without a JSON the option is greyed out."""
        return self.merge_var.get() and self.has_json

    def sync_stl_option(self) -> None:
        self.merge_chk.configure(state="normal" if self.has_json else "disabled")
        # --no-stl without any 3MF would produce nothing, so STLs are forced on.
        if self.threemf_var.get() or self.merging:
            self.keep_stl_chk.configure(state="normal")
        else:
            self.keep_stl_var.set(True)
            self.keep_stl_chk.configure(state="disabled")

    def set_out(self, value: str) -> None:
        self.out_var.set(value)

    def choose_out(self) -> None:
        start = self.out_var.get() or (self.model.parent if self.model else self.browse_root)
        d = filedialog.askdirectory(initialdir=start, title="Output folder")
        if d:
            self.out_var.set(d)

    def output_summary(self) -> str:
        out = self.out_var.get()
        folder = (Path(out).name or out) if out else "Next to model"
        if self.merging:
            kind = "One 3MF with all sets"
        elif self.threemf_var.get():
            kind = "3MF per set"
        else:
            kind = "STLs only"
        return f"{folder} · {kind}"

    def update_output_summary(self) -> None:
        self.output_summary_var.set(self.output_summary())

    def update_out_label(self) -> None:
        out = self.out_var.get()
        self.out_label.configure(text=pretty(out) if out else "next to the model", foreground="" if out else DIM)

    def out_root(self) -> Path | None:
        if self.out_var.get():
            return Path(self.out_var.get())
        return self.model.parent if self.model else None

    # ------------------------------------------------------------- render --

    @property
    def running(self) -> bool:
        return self.proc is not None

    def build_args(self) -> list[str] | None:
        args = [sys.executable, "-u", str(CLI), str(self.model)]
        if self.has_json:
            chosen = [n for n, v in self.set_vars.items() if v.get()]
            if not chosen:
                self.set_status("Select at least one parameter set.", WARN)
                return None
            if len(chosen) < len(self.set_vars):
                for n in chosen:
                    args += ["-s", n]
        if self.out_var.get():
            args += ["-o", self.out_var.get()]
        try:
            jobs = int(self.jobs_var.get() or 0)
        except ValueError:
            self.set_status("Jobs must be a whole number (0 = all cores).", WARN)
            return None
        if jobs > 0:
            args += ["-j", str(jobs)]
        # Always explicit, so config.json can't silently override what the window shows.
        args.append("--3mf" if self.threemf_var.get() else "--no-3mf")
        args.append("--merge" if self.merging else "--no-merge")
        if (self.threemf_var.get() or self.merging) and not self.keep_stl_var.get():
            args.append("--no-stl")
        args.append("--subfolders" if self.subfolders_var.get() else "--flat")
        if self.verbose_var.get():
            args.append("-v")
        return args

    def render(self, auto: bool = False) -> None:
        if self.running or not self.model:
            return
        if not self.model.is_file():
            self.set_status(f"Model no longer exists: {self.model}", ERR)
            return
        self.reload_model()  # always render what's on disk now
        args = self.build_args()
        if args is None:
            return

        self.last_plans = self.preview_plans()
        self.render_since = time.time()
        self.render_no += 1
        self.clear_log()
        why = "  ·  saved" if auto else ""
        self.log(f"Render #{self.render_no}  ·  {time.strftime('%H:%M:%S')}{why}\n", "bold")
        shown = [Path(sys.executable).name] + args[2:]
        self.log("$ " + cs.shell_join(shown) + "\n\n", "dim")
        try:
            self.proc = subprocess.Popen(
                args, cwd=self.model.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
                **PROCESS_GROUP,
            )
        except OSError as e:
            self.set_status(f"Couldn't start ChromaSCAD: {e}", ERR)
            return
        self.update_clean_menu()
        self.cancelled = False
        self.started = time.monotonic()
        self.progress.configure(value=0, maximum=1)
        if self.editor_win and self.editor_win.editor and self.editor_win.editor.dirty:
            self.set_status("Rendering… (unsaved changes in the editor aren't included)", WARN)
        else:
            self.set_status("Rendering…", None)
        self.render_btn.configure(text=self.render_label(), state="normal")
        self.progress.pack(side="right", padx=(0, 8), after=self.reveal_btn)
        threading.Thread(target=self.read_output, args=(self.proc,), daemon=True).start()
        self.root.after(50, self.drain_output)

    def read_output(self, proc: subprocess.Popen) -> None:
        with proc.stdout:  # closed afterwards, or every render leaks a file handle
            for line in proc.stdout:
                self.lines.put(line)
        proc.wait()
        self.lines.put(None)

    def drain_output(self) -> None:
        finished = False
        try:
            while True:
                line = self.lines.get_nowait()
                if line is None:
                    finished = True
                    break
                self.handle_line(line)
        except queue.Empty:
            pass
        if finished:
            self.finish()
        else:
            self.root.after(50, self.drain_output)

    def handle_line(self, line: str) -> None:
        tag = None
        if m := TOTAL_RE.match(line):
            self.progress.configure(maximum=int(m.group(1)), value=0)
        elif m := PROGRESS_RE.match(line):
            done, total, status = int(m.group(1)), int(m.group(2)), m.group(3)
            self.progress.configure(maximum=total, value=done)
            self.set_status(f"Rendering… {done}/{total}", None)
            tag = {"ok": None, "empty": "warn", "failed": "err"}[status]
        elif line.startswith(("warning:", "skipping 3MF", "skipping the merged", "leaving ")):
            tag = "warn"
        elif line.startswith("wrote "):
            tag = "ok"
        elif ERROR_LINE_RE.match(line.strip()):
            tag = "err"
        elif line.strip().startswith("WARNING:"):
            tag = "warn"
        elif line.startswith("Done in"):
            tag = "bold"
        elif line.startswith("    "):
            tag = "dim"
        if out := self.out_root():
            line = line.replace(str(out.resolve()) + os.sep, "")  # outputs shown relative to the output folder
        self.log(line, tag)

    def finish(self) -> None:
        code = self.proc.returncode
        self.proc = None
        self.update_clean_menu()
        secs = time.monotonic() - self.started
        self.render_btn.configure(text=self.render_label())
        self.progress.pack_forget()
        summary = self.last_line_starting("Done in")
        if self.cancelled:
            self.set_status(f"Cancelled after {secs:.1f}s.", WARN)
        elif code == 0:
            empty = summary and not re.search(r"\b0 empty", summary)
            self.set_status(("⚠ " if empty else "✓ ") + (summary or f"Done in {secs:.1f}s"),
                            WARN if empty else OK)
        elif code == 1:
            self.set_status("✗ " + (summary or "Some renders failed") + "  (see log)", ERR)
        else:
            self.set_status(f"✗ ChromaSCAD stopped with exit code {code}  (see log)", ERR)
        self.log(f"\n[exit {code}]\n", "dim")
        if code == 0 and not self.cancelled:
            self.preview.show(self.last_plans, self.render_since)
            self.highlight_row()
        else:
            self.preview.mark_stale()
            if code != 0 and not self.cancelled:
                self.set_log(True)  # a failure is explained there

    def preview_plans(self) -> list[cs.SetPlan]:
        """The sets this render will produce and where their files go, worked out
        exactly as the command line does, so the preview finds the same files."""
        try:
            json_path, sets = cs.load_param_sets(self.model)
            if json_path:
                sets = {n: p for n, p in sets.items() if n in self.set_vars and self.set_vars[n].get()}
            return cs.plan(self.model, "openscad", json_path, sets, self.out_root(),
                           self.subfolders_var.get(), None)
        except (cs.ChromaError, OSError):
            return []

    def last_line_starting(self, prefix: str) -> str | None:
        text = self.log_text.get("1.0", "end").splitlines()
        for line in reversed(text):
            if line.startswith(prefix):
                return line.strip()
        return None

    def cancel(self) -> None:
        if not self.running:
            return
        self.cancelled = True
        kill_tree(self.proc)
        self.set_status("Cancelling…", WARN)

    def reveal(self) -> None:
        out = self.out_root()
        if not out:
            return
        target = out
        # With subfolders and exactly one set chosen, open that set's folder.
        chosen = [n for n, v in self.set_vars.items() if v.get()]
        if self.has_json and self.subfolders_var.get() and len(chosen) == 1:
            folder = out / cs.safe_names(list(self.set_vars))[chosen[0]]
            if folder.is_dir():
                target = folder
        if not target.is_dir():
            self.set_status(f"Output folder doesn't exist yet: {target}", WARN)
            return
        try:
            if WINDOWS:
                os.startfile(target)
            else:
                subprocess.Popen(["open" if MAC else "xdg-open", str(target)])
        except OSError as e:
            self.set_status(f"Couldn't open {target}: {e}", WARN)

    # ----------------------------------------------------- delete outputs --

    def update_clean_menu(self) -> None:
        self.file_menu.entryconfigure("Delete Outputs…",
                                      state="normal" if self.model and not self.running else "disabled")

    def delete_outputs(self) -> None:
        """List the open model's outputs and offer to delete them."""
        if not self.model or self.running:
            return
        if self.clean_win and self.clean_win.winfo_exists():
            self.clean_win.destroy()  # its list may be out of date
        self.clean_win = CleanDialog(self.root, self.model, self.out_root(), lambda: self.running,
                                     self.outputs_deleted)
        if self.root.winfo_viewable():
            self.clean_win.transient(self.root)
            self.clean_win.wait_visibility()
            self.clean_win.grab_set()  # the model and options can't change under the list

    def outputs_deleted(self, deleted: list[Path]) -> None:
        if not deleted:
            return
        for path in deleted:
            self.log(f"deleted {path}\n", "dim")
        self.set_status(f"Deleted {len(deleted)} file{'' if len(deleted) == 1 else 's'}.", OK)
        self.last_plans = []
        current = self.preview.current
        self.preview.clear()  # its picture was of files that are gone
        if current:
            self.preview_set(current)

    # ------------------------------------------------------------- views --

    def toggle_compact(self) -> None:
        self.set_compact(not self.compact)

    def remember_geometry(self) -> None:
        self.state["geometry_compact" if self.compact else "geometry"] = self.root.geometry()
        if not self.compact:
            self.state["sash"] = self.panes.sashpos(0)

    def place_sash(self) -> None:
        if not self.compact:
            self.panes.sashpos(0, int(self.state.get("sash") or 240))

    def set_compact(self, compact: bool, startup: bool = False) -> None:
        """Compact view: the toolbar without Customize…, the preview and the status bar."""
        self.compact_var.set(compact)
        if compact == self.compact:
            return
        if not startup:  # before the window is drawn its geometry is meaningless
            self.remember_geometry()
        self.compact = compact

        if compact:
            self.panes.forget(self.left_pane)
            self.right_panel.pack_forget()
            self.customize_btn.pack_forget()
        else:
            self.panes.insert(0, self.left_pane, weight=1)
            self.right_panel.pack(side="right", fill="y", before=self.panes)
            self.customize_btn.pack(side="right", padx=(0, 6), before=self.auto_chk)
        self.view_btn.configure(text="Full view" if compact else "Compact view")

        # Restore this view's own size, keeping the window where it is.
        self.root.minsize(*((420, 220) if compact else (860, 560)))
        saved = self.state.get("geometry_compact" if compact else "geometry")
        size = saved.split("+")[0] if saved else ("620x340" if compact else "1100x720")
        if startup and saved:
            self.root.geometry(saved)  # not drawn yet, so use the saved position too
        else:
            self.root.geometry(f"{size}+{self.root.winfo_x()}+{self.root.winfo_y()}")
        if not startup:
            self.root.update_idletasks()  # let the window take its new size before placing the divider
            self.place_sash()
            self.fit_log(reset=True)

    # ---------------------------------------------------------------- log --

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def log(self, text: str, tag: str | None = None) -> None:
        at_end = self.log_text.yview()[1] >= 0.999
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text, (tag,) if tag else ())
        self.log_text.configure(state="disabled")
        if at_end:
            self.log_text.see("end")

    def set_status(self, text: str, colour: str | None) -> None:
        self.status_label.configure(text=text, foreground=colour or "")

    # --------------------------------------------------------------- quit --

    def quit(self) -> None:
        if self.editor_win:
            if not self.editor_win.confirm_discard():
                return
            self.editor_win.remember_geometry()
        if self.running:
            if not messagebox.askyesno("ChromaSCAD", "A render is still running. Stop it and quit?"):
                return
            self.cancel()
        self.root.after_cancel(self.poll_id)
        self.remember_geometry()
        self.state["compact"] = self.compact
        self.state["log_open"] = self.log_open
        self.state["options"] = {
            "threemf": self.threemf_var.get(),
            "merge": self.merge_var.get(),
            "keep_stl": self.keep_stl_var.get(),
            "subfolders": self.subfolders_var.get(),
            "verbose": self.verbose_var.get(),
            "auto_render": self.auto_var.get(),
            "jobs": self.jobs_var.get(),
            "out": self.out_var.get(),
            "output_open": self.output_open.get(),
        }
        save_state(self.state)
        self.root.destroy()


def main() -> None:
    initial = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    root = tk.Tk()
    App(root, initial)
    root.mainloop()


if __name__ == "__main__":
    main()
