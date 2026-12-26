# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_gui.py. Skipped when Tk or a display isn't available.

Run from the chromascad folder:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import gc
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import FAILING_COLOR_2, THREE_COLORS, TempDirCase, cs, cube_stl, needs_openscad

try:
    import tkinter as tk
    # Don't probe by opening and closing a window: on macOS a later Tk window then crashes.
    HAVE_TK = sys.platform in ("darwin", "win32") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
except ImportError:
    HAVE_TK = False

if HAVE_TK:
    import chromascad_editor as ed
    import chromascad_gui as g


@unittest.skipUnless(HAVE_TK, "Tk or a display is not available")
class GuiCase(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self._saved = (g.STATE_PATH, g.DEFAULT_ROOT)
        g.STATE_PATH = self.tmp / "state" / "gui_state.json"  # never touch the user's settings
        g.DEFAULT_ROOT = self.tmp
        self.root = None
        self.app = None

    def tearDown(self) -> None:
        if self.app and self.root:
            if self.app.running:
                self.app.cancel()
                self.wait(lambda: not self.app.running)
            self.app.quit()
            self.collect()
        g.STATE_PATH, g.DEFAULT_ROOT = self._saved
        super().tearDown()

    def open(self, model: Path | None) -> "g.App":
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = g.App(self.root, model)
        self.pump(0.1)
        return self.app

    def reopen(self, model: Path | None) -> "g.App":
        self.app.quit()
        self.collect()
        return self.open(model)

    @staticmethod
    def collect() -> None:
        # A closed window's widgets form reference cycles. Free them now, on this thread:
        # left to the garbage collector, a preview worker thread can end up freeing them,
        # and Tk objects freed off the main thread print "main thread is not in main loop".
        gc.collect()

    def pump(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)

    def wait(self, condition, timeout: float = 120) -> None:
        end = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > end:
                self.fail("timed out waiting for the GUI")
            self.root.update()
            time.sleep(0.01)

    def render(self) -> str:
        self.app.render()
        self.wait(lambda: not self.app.running)
        return self.app.status_label.cget("text")


class HelperTests(GuiCase):
    def test_pretty_shortens_home(self):
        self.assertEqual(g.pretty(Path.home() / "a" / "b"), str(Path("~") / "a" / "b"))
        self.assertEqual(g.pretty(g.ICLOUD / "x"), str(Path("iCloud Drive") / "x"))

    def test_output_folders_use_the_same_safe_names_as_the_cli(self):
        scad = self.model(THREE_COLORS, sets={"../odd": {}, "plain": {}})
        self.assertEqual(g.output_set_folders([scad]), {"_odd", "plain"})

    def test_set_count_label(self):
        self.assertEqual(g.set_count_label(self.model(THREE_COLORS, name="a.scad")), "—")
        self.assertEqual(g.set_count_label(self.model(THREE_COLORS, name="b.scad", sets={"x": {}, "y": {}})), "2")


class ArgsTests(GuiCase):
    def setUp(self) -> None:
        super().setUp()
        self.scad = self.model(THREE_COLORS, sets={"a": {}, "b": {}, "c": {}})
        self.open(self.scad)

    def args(self) -> list[str]:
        return self.app.build_args()[3:]  # drop python, -u, and the CLI path

    def test_all_sets_selected_renders_everything(self):
        self.assertEqual(self.args(), [str(self.scad), "--3mf", "--no-merge", "--subfolders"])

    def test_subset_of_sets(self):
        self.app.set_vars["b"].set(False)
        self.assertEqual(self.args()[1:5], ["-s", "a", "-s", "c"])

    def test_no_sets_selected_is_refused(self):
        self.app.check_all(False)
        self.assertIsNone(self.app.build_args())
        self.assertIn("at least one", self.app.status_label.cget("text"))

    def test_options_map_to_flags(self):
        self.app.out_var.set(str(self.tmp / "out"))
        self.app.jobs_var.set("3")
        self.app.keep_stl_var.set(False)
        self.app.subfolders_var.set(False)
        self.app.verbose_var.set(True)
        self.assertEqual(self.args()[1:], ["-o", str(self.tmp / "out"), "-j", "3", "--3mf", "--no-merge",
                                           "--no-stl", "--flat", "-v"])

    def test_turning_off_the_3mf_forces_stls_on(self):
        self.app.keep_stl_var.set(False)
        self.app.threemf_var.set(False)
        self.app.sync_stl_option()
        self.assertTrue(self.app.keep_stl_var.get())
        self.assertIn("--no-3mf", self.args())
        self.assertNotIn("--no-stl", self.args())

    def test_merge_option(self):
        self.app.merge_var.set(True)
        self.assertIn("--merge", self.args())
        # with only the merged 3MF, Keep STLs still applies
        self.app.threemf_var.set(False)
        self.app.keep_stl_var.set(False)
        self.app.sync_stl_option()
        self.assertFalse(self.app.keep_stl_var.get())
        self.assertEqual(self.args()[1:], ["--no-3mf", "--merge", "--no-stl", "--subfolders"])

    def test_merge_is_greyed_out_without_parameter_sets(self):
        self.app.merge_var.set(True)
        self.app.threemf_var.set(False)
        self.app.keep_stl_var.set(False)
        self.app.open_model(self.model(THREE_COLORS, name="plain.scad"))
        self.assertIn("disabled", self.app.merge_chk.state())
        self.assertTrue(self.app.keep_stl_var.get())  # nothing else to keep, so STLs are forced on
        self.assertEqual(self.args()[1:], ["--no-3mf", "--no-merge", "--subfolders"])
        self.app.open_model(self.scad)
        self.assertNotIn("disabled", self.app.merge_chk.state())
        self.assertTrue(self.app.merge_var.get())  # the choice survives the detour

    def test_merge_choice_is_remembered(self):
        self.app.merge_var.set(True)
        self.reopen(self.scad)
        self.assertTrue(self.app.merge_var.get())

    def test_bad_jobs_value_is_refused(self):
        self.app.jobs_var.set("lots")
        self.assertIsNone(self.app.build_args())


class BrowserTests(GuiCase):
    def test_tree_shows_models_and_hides_their_output_folders(self):
        scad = self.model(THREE_COLORS, sets={"big": {}}, folder=self.tmp / "proj")
        (self.tmp / "proj" / "big").mkdir()
        (self.tmp / "proj" / "notes").mkdir()
        self.open(scad)
        proj = str(self.tmp / "proj")
        self.assertEqual(self.app.tree.selection(), (str(scad),))
        children = [Path(c).name for c in self.app.tree.get_children(proj)]
        self.assertEqual(children, ["notes", "model.scad"])

    def test_edits_to_the_json_are_picked_up(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        self.open(scad)
        self.app.set_vars["a"].set(False)
        time.sleep(0.05)  # make sure the file's modification time changes
        scad.with_suffix(".json").write_text(json.dumps(
            {"fileFormatVersion": "1", "parameterSets": {"a": {}, "new": {}}}), encoding="utf-8")
        self.app.poll_files()
        self.assertEqual(list(self.app.set_vars), ["a", "new"])
        self.assertFalse(self.app.set_vars["a"].get())  # earlier choice kept
        self.assertTrue(self.app.set_vars["new"].get())

    def test_polling_never_runs_two_timers(self):
        self.open(self.model(THREE_COLORS))
        self.app.poll_files()
        self.app.poll_files()
        pending = [self.root.tk.call("after", "info", i) for i in self.root.tk.splitlist(self.root.tk.call("after", "info"))]
        self.assertEqual(sum("poll_files" in str(script) for script in pending), 1)

    def test_shortcuts_work_with_caps_lock(self):
        self.open(self.model(THREE_COLORS))
        for key in ("r", "R", "o", "O"):
            self.assertTrue(self.root.bind_all(f"<{g.MOD}-{key}>"), key)


@needs_openscad
class RenderTests(GuiCase):
    def test_render_repeatedly(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "5"}})
        self.open(scad)
        for _ in range(3):
            self.assertIn("6 ok, 0 empty, 0 failed", self.render())
        self.assertFalse(self.app.log_open)  # a good render leaves the log shut
        self.assertTrue((self.tmp / "b" / "model_b.3mf").is_file())
        self.assertIn(f"wrote {Path('b', 'model_b.3mf')}", self.app.log_text.get("1.0", "end"))  # b\ on Windows

    def test_render_with_merge(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "5"}})
        self.open(scad)
        self.app.merge_var.set(True)
        self.assertIn("6 ok, 0 empty, 0 failed", self.render())
        self.assertTrue((self.tmp / "model_all_sets.3mf").is_file())
        self.assertIn("wrote model_all_sets.3mf", self.app.log_text.get("1.0", "end"))

    def test_auto_render_on_save(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        self.open(scad)
        self.app.auto_var.set(True)
        stl = self.tmp / "a" / "model_a_1.stl"
        self.assertFalse(stl.exists())
        scad.write_text(THREE_COLORS.replace("SIZE = 10", "SIZE = 12"), encoding="utf-8")
        self.wait(lambda: self.app.render_no == 1 and not self.app.running, timeout=60)
        self.assertIn("3 ok, 0 empty, 0 failed", self.app.status_label.cget("text"))
        self.assertIn("saved", self.app.log_text.get("1.0", "2.0"))
        self.assertEqual(max(v[0] for v in cs.read_stl(stl)[0]), 12)

    def test_failure_is_reported(self):
        self.open(self.model(FAILING_COLOR_2))
        status = self.render()
        self.assertTrue(status.startswith("✗"), status)
        self.assertIn("deliberate failure", self.app.log_text.get("1.0", "end"))

    def test_failure_opens_the_log(self):
        self.open(self.model(FAILING_COLOR_2))
        self.assertFalse(self.app.log_open)
        self.render()
        self.assertTrue(self.app.log_open)

    def test_failure_keeps_a_dragged_log_height(self):
        self.open(self.model(FAILING_COLOR_2))
        self.root.deiconify()
        self.root.geometry("860x640")
        self.app.toggle_log(); self.pump(0.3)
        fitted = self.app.vpanes.sashpos(0)
        dragged = self.app.vpanes.sashpos(0, fitted - 60)  # the user drags the log taller
        self.pump(0.3)
        self.assertNotEqual(dragged, fitted)
        self.assertEqual(self.app.vpanes.sashpos(0), dragged)
        self.render()
        self.pump(0.3)
        self.assertTrue(self.app.log_open)
        self.assertEqual(self.app.vpanes.sashpos(0), dragged)

    def test_cancel(self):
        source = "CC_COLOR_COUNT = 1;\nCC_COLOR = 0;\nminkowski() { cube(10); sphere(2, $fn = 400); }\n"
        self.open(self.model(source))
        self.app.render()
        self.pump(0.3)
        self.assertTrue(self.app.render_btn.cget("text").startswith("Cancel"))
        self.app.primary_action()
        self.wait(lambda: not self.app.running, timeout=20)
        self.assertIn("Cancelled", self.app.status_label.cget("text"))
        self.assertFalse(self.app.log_open)  # cancelling isn't a failure
        self.assertTrue(self.app.render_btn.cget("text").startswith("Render"))
        self.assertFalse(self.app.progress.winfo_ismapped())


class LogColourTests(GuiCase):
    def tag_of(self, line: str) -> str | None:
        self.app.clear_log()
        self.app.handle_line(line + "\n")
        tags = [t for t in ("ok", "warn", "err", "dim", "bold") if self.app.log_text.tag_ranges(t)]
        self.assertLessEqual(len(tags), 1, tags)
        return tags[0] if tags else None

    def test_only_real_errors_are_red(self):
        self.open(None)
        self.assertEqual(self.tag_of("       Status:     NoError"), "dim")  # OpenSCAD's all-clear
        self.assertEqual(self.tag_of("    Top level object is a 3D object (manifold):"), "dim")
        self.assertEqual(self.tag_of("    ERROR: Assertion 'false' failed: \"deliberate failure\""), "err")
        self.assertEqual(self.tag_of("chromascad: error: no such file: a.scad"), "err")
        self.assertEqual(self.tag_of("Traceback (most recent call last):"), "err")
        self.assertEqual(self.tag_of("FileNotFoundError: [Errno 2] No such file"), "err")
        self.assertEqual(self.tag_of("[2/6] set=a color=2 failed (0.1s)"), "err")
        self.assertEqual(self.tag_of("    WARNING: Ignoring unknown variable 'x'"), "warn")
        self.assertEqual(self.tag_of("[1/6] set=a color=1 ok (0.1s)"), None)
        self.assertEqual(self.tag_of("wrote a/model_a.3mf"), "ok")


class AutoRenderTests(GuiCase):
    """The timing rules, with the render itself replaced by a stand-in."""

    def setUp(self) -> None:
        super().setUp()
        self.scad = self.model(THREE_COLORS, sets={"a": {}})
        self.open(self.scad)
        self.renders = mock.patch.object(self.app, "render").start()
        self.addCleanup(mock.patch.stopall)
        self.stamp = time.time()

    def save(self) -> None:
        self.stamp += 10  # a clearly newer modification time, as a save would give
        os.utime(self.scad, (self.stamp, self.stamp))

    def test_off_by_default_and_saving_only_reloads(self):
        self.assertFalse(self.app.auto_var.get())
        self.save()
        self.app.poll_files()
        self.app.poll_files()
        self.renders.assert_not_called()
        self.assertEqual(self.app.mtimes, g.file_mtimes(self.scad))  # the change was still picked up

    def test_a_save_renders_once_after_it_settles(self):
        self.app.auto_var.set(True)
        self.save()
        self.app.poll_files()
        self.renders.assert_not_called()  # first sighting: wait in case it's still being written
        self.app.poll_files()
        self.renders.assert_called_once_with(auto=True)
        self.app.poll_files()
        self.app.poll_files()
        self.assertEqual(self.renders.call_count, 1)

    def test_a_file_still_changing_waits(self):
        self.app.auto_var.set(True)
        self.save()
        self.app.poll_files()
        self.save()
        self.app.poll_files()
        self.renders.assert_not_called()
        self.app.poll_files()
        self.renders.assert_called_once_with(auto=True)

    def test_a_save_during_a_render_renders_afterwards(self):
        self.app.auto_var.set(True)
        self.app.proc = object()  # pretend a render is running
        try:
            self.save()
            self.app.poll_files()
            self.app.poll_files()
            self.renders.assert_not_called()
        finally:
            self.app.proc = None
        self.app.poll_files()
        self.app.poll_files()
        self.renders.assert_called_once_with(auto=True)

    def test_choice_is_remembered(self):
        self.app.auto_var.set(True)
        self.app.auto_toggled()
        self.assertIn("saved", self.app.status_label.cget("text"))
        self.reopen(self.scad)
        self.assertTrue(self.app.auto_var.get())


class ViewTests(GuiCase):
    def test_compact_view_round_trip_and_restore(self):
        scad = self.model(THREE_COLORS)
        self.open(scad)
        self.root.deiconify()
        self.pump(0.2)
        self.app.toggle_compact()
        self.pump(0.2)
        self.assertTrue(self.app.compact)
        self.assertFalse(self.app.customize_btn.winfo_ismapped())
        self.assertTrue(self.app.render_btn.winfo_ismapped())
        self.assertEqual(self.app.view_btn.cget("text"), "Full view")
        self.reopen(scad)
        self.assertTrue(self.app.compact)  # remembered
        self.app.toggle_compact()
        self.assertFalse(self.app.compact)
        self.assertEqual(self.app.view_btn.cget("text"), "Compact view")
        state = json.loads(g.STATE_PATH.read_text(encoding="utf-8"))
        self.assertTrue(state["compact"])
        self.assertNotIn("1x1", state.get("geometry", ""))

    def test_log_toggle_and_remembered(self):
        scad = self.model(THREE_COLORS)
        self.open(scad)
        self.root.deiconify(); self.pump(0.2)
        self.assertFalse(self.app.log_text.winfo_ismapped())
        self.assertEqual(self.app.log_btn.cget("text"), "Log ▴")
        self.app.toggle_log(); self.pump(0.2)
        self.assertTrue(self.app.log_text.winfo_ismapped())
        self.assertEqual(self.app.log_btn.cget("text"), "Log ▾")
        self.reopen(scad)
        self.assertTrue(self.app.log_open)

    def test_compact_keeps_log_and_output_state(self):
        scad = self.model(THREE_COLORS)
        self.open(scad)
        self.root.deiconify(); self.pump(0.2)
        self.app.toggle_log(); self.app.toggle_output()
        self.app.set_compact(True); self.pump(0.2)
        self.assertFalse(self.app.right_panel.winfo_ismapped())
        self.assertTrue(self.app.log_text.winfo_ismapped())
        self.app.set_compact(False); self.pump(0.2)
        self.assertTrue(self.app.right_panel.winfo_ismapped())
        self.assertTrue(self.app.keep_stl_chk.winfo_ismapped())
        self.assertTrue(self.app.customize_btn.winfo_ismapped())


class LayoutTests(GuiCase):
    def test_render_button_counts_ticked_sets(self):
        self.open(self.model(THREE_COLORS, sets={"a": {}, "b": {}, "c": {}}))
        self.assertTrue(self.app.render_btn.cget("text").startswith("Render 3 sets"))
        self.app.set_vars["b"].set(False)
        self.assertTrue(self.app.render_btn.cget("text").startswith("Render 2 sets"))
        self.app.set_vars["c"].set(False)
        self.assertTrue(self.app.render_btn.cget("text").startswith("Render 1 set"))

    def test_render_button_without_json(self):
        self.open(self.model(THREE_COLORS))
        self.assertEqual(self.app.render_btn.cget("text"), f"Render   {g.MOD_LABEL}R")

    def test_output_summary(self):
        self.open(self.model(THREE_COLORS, sets={"a": {}}))
        a = self.app
        a.out_var.set(""); a.threemf_var.set(True); a.merge_var.set(False)
        self.assertEqual(a.output_summary(), "Next to model · 3MF per set")
        a.merge_var.set(True)
        self.assertEqual(a.output_summary(), "Next to model · One 3MF with all sets")
        a.merge_var.set(False); a.threemf_var.set(False)
        self.assertEqual(a.output_summary(), "Next to model · STLs only")
        a.threemf_var.set(True); a.out_var.set(str(self.tmp / "renders"))
        self.assertEqual(a.output_summary(), "renders · 3MF per set")
        self.assertEqual(a.output_summary_var.get(), "renders · 3MF per set")

    def test_output_section_opens_and_is_remembered(self):
        scad = self.model(THREE_COLORS)
        self.open(scad)
        self.root.deiconify(); self.pump(0.2)
        self.assertFalse(self.app.keep_stl_chk.winfo_ismapped())
        self.app.toggle_output(); self.pump(0.2)
        self.assertTrue(self.app.keep_stl_chk.winfo_ismapped())
        self.reopen(scad)
        self.assertTrue(self.app.output_open.get())

    def test_clicking_a_set_previews_it(self):
        self.open(self.model(THREE_COLORS, sets={"a": {}, "b": {}}))
        self.app.set_rows["b"].event_generate("<Button-1>")
        self.pump(0.1)
        self.assertEqual(self.app.preview.current, "b")
        self.assertEqual(self.app.preview.note_var.get(), g.PreviewPane.NOT_RENDERED)
        self.assertTrue(self.app.set_vars["a"].get() and self.app.set_vars["b"].get())  # ticks untouched

    def test_everything_fits_at_minimum_size(self):
        names = {f"Set number {i}": {} for i in range(25)}
        self.open(self.model(THREE_COLORS, sets=names))
        self.app.title_var.set("a model with a very long name indeed " * 3)
        self.root.deiconify()
        self.root.geometry("860x560"); self.app.toggle_output(); self.pump(0.3)
        for frame in (self.app.toolbar, self.app.statusbar):
            self.assertLessEqual(frame.winfo_reqwidth(), frame.winfo_width(), frame)
        self.assertLessEqual(self.root.winfo_reqheight(), 560)
        self.assertLessEqual(self.root.winfo_reqwidth(), 860)

    def test_one_wheel_notch_scrolls_the_set_list_a_little(self):
        names = {f"Set number {i}": {} for i in range(25)}
        self.open(self.model(THREE_COLORS, sets=names))
        self.root.deiconify()
        self.root.geometry("860x560"); self.pump(0.3)
        first, last = self.app.sets_canvas.yview()
        self.assertEqual(first, 0.0)
        self.assertLess(last, 1.0)  # the list doesn't all fit
        self.app.on_sets_wheel(SimpleNamespace(delta=-120))  # one notch down
        moved = self.app.sets_canvas.yview()[0]
        self.assertGreater(moved, 0.0)
        self.assertLess(moved, last / 2)  # well under a page (one page is `last`)
        self.assertLess(self.app.sets_canvas.yview()[1], 1.0)  # and nowhere near the end
        self.app.on_sets_wheel(SimpleNamespace(delta=120))  # and back up
        self.assertEqual(self.app.sets_canvas.yview()[0], 0.0)

    @unittest.skipUnless(tk.TkVersion >= 9.0 if HAVE_TK else False, "Tk 9 sends <TouchpadScroll>")
    def test_trackpad_scrolls_the_set_list(self):
        names = {f"Set number {i}": {} for i in range(25)}
        self.open(self.model(THREE_COLORS, sets=names))
        self.root.deiconify()
        self.root.geometry("860x560"); self.pump(0.3)
        self.app.sets_box.event_generate("<Enter>"); self.root.update()
        self.assertTrue(self.root.bind_all("<TouchpadScroll>"))
        dy = -30  # fingers moved up 30 pixels: the list moves down
        self.app.on_sets_touchpad(SimpleNamespace(delta=dy & 0xffff))
        self.assertGreater(self.app.sets_canvas.yview()[0], 0.0)

    def test_log_and_output_both_open_fit_at_minimum_size(self):
        # The right panel doesn't propagate its size, so clipping inside it never shows in
        # winfo_reqheight(); compare where widgets actually end instead.
        names = {f"Set number {i}": {} for i in range(25)}
        scad = self.model(THREE_COLORS, sets=names)
        self.open(scad)
        self.root.deiconify()
        self.root.geometry("860x560"); self.app.toggle_output(); self.app.toggle_log(); self.pump(0.3)

        def check():
            jobs = a.output_body.pack_slaves()[-1]  # the Jobs row, the section's last widget
            self.assertTrue(jobs.winfo_ismapped())
            self.assertLessEqual(jobs.winfo_rooty() + jobs.winfo_height(),
                                 panel.winfo_rooty() + panel.winfo_height())
            self.assertGreaterEqual(a.sets_box.winfo_height(), 60)
            self.assertTrue(a.log_text.winfo_ismapped())
            self.assertGreater(a.log_text.winfo_height(), 20)  # a few lines of it still show
            self.assertLessEqual(a.vpanes.winfo_rooty() + a.vpanes.winfo_height(), a.statusbar.winfo_rooty())

        panel, a = self.app.right_panel, self.app
        check()
        # Dragging the log taller than there's room for still leaves the panel whole.
        a.vpanes.sashpos(0, 50); self.pump(0.3)
        check()
        # Opening the Output section with the log already open makes room too.
        a.toggle_output(); a.toggle_log(); self.pump(0.2)
        a.toggle_log(); self.pump(0.2); a.toggle_output(); self.pump(0.3)
        check()
        # And so does starting up with both remembered open.
        self.reopen(scad); self.root.deiconify(); self.pump(0.5)
        panel, a = self.app.right_panel, self.app
        self.assertEqual(self.root.winfo_width(), 860)
        check()


def reddish(rgb) -> bool:
    return rgb[0] > 1.5 * rgb[1] and rgb[0] > 1.5 * rgb[2]


@unittest.skipUnless(HAVE_TK, "Tk or a display is not available")
class PreviewPaneTests(GuiCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = tk.Tk()
        self.root.geometry("420x320")
        self.pane = g.PreviewPane(self.root, self.root)
        self.pane.pack(fill="both", expand=True)
        self.pump(0.2)

    def tearDown(self) -> None:
        self.root.destroy()
        self.root = None
        super().tearDown()

    def plans(self, names=("default",), colors=(1, 2, 3)) -> list:
        scad = self.model(THREE_COLORS)
        plans = cs.plan(scad, "openscad", scad.with_suffix(".json"), {n: {} for n in names},
                        self.tmp / "out", True, 3)
        for plan in plans:
            for job in plan.jobs:
                if job.color in colors:
                    cube_stl(job.stl, (0, 0, 2 * job.color), 12 / job.color)
        return plans

    def settled(self) -> None:
        self.wait(lambda: self.pane.shown_generation == self.pane.generation, timeout=10)

    def test_show_draws_a_picture(self):
        self.pane.show(self.plans())
        self.settled()
        self.assertIsNotNone(self.pane.picture)
        self.assertEqual(self.pane.picture.width, self.pane.canvas.winfo_width())
        self.assertEqual(sorted(self.pane.swatches), [1, 2, 3])

    def test_nothing_rendered_message(self):
        self.pane.show(self.plans(colors=()))
        self.settled()
        self.assertIsNone(self.pane.picture)
        self.assertEqual(self.pane.note_var.get(), "Nothing rendered yet.")

    def test_select_keeps_choice_across_renders(self):
        self.pane.show(self.plans(("a", "b")))
        self.settled()
        self.assertEqual(self.pane.current, "a")
        self.pane.select("b")
        self.settled()
        self.pane.show(self.plans(("a", "b", "c")))
        self.settled()
        self.assertEqual(self.pane.current, "b")
        self.assertIsNotNone(self.pane.picture)
        self.pane.show(self.plans(("a",)))
        self.settled()
        self.assertEqual(self.pane.current, "a")

    def test_selecting_an_unrendered_set_says_so(self):
        self.pane.show(self.plans(("a",)))
        self.settled()
        self.pane.select("zzz")
        self.settled()
        self.assertEqual(self.pane.current, "zzz")
        self.assertIsNone(self.pane.picture)
        self.assertEqual(self.pane.canvas.find_all(), ())
        self.assertEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)

    def test_switching_sets_never_shows_the_old_picture(self):
        self.pane.show(self.plans(("a", "b"), colors=(1,)))
        self.settled()
        self.assertIsNotNone(self.pane.picture)
        self.pane.select("b")  # not drawn yet: nothing of a's may stay up under b's name
        self.assertTrue(self.pane.picture is None, "a's picture is still up")  # no 1 MB repr
        self.assertEqual(self.pane.canvas.find_all(), ())
        self.assertEqual(self.pane.swatches, {})
        self.assertNotEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)
        self.settled()
        self.assertIsNotNone(self.pane.picture)
        self.assertNotEqual(self.pane.canvas.find_all(), ())
        self.assertEqual(sorted(self.pane.swatches), [1, 2, 3])

    def test_unrendered_to_rendered_drops_the_not_rendered_note(self):
        self.pane.show(self.plans(("a",)))
        self.settled()
        self.pane.select("zzz")
        self.settled()
        self.assertEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)
        self.pane.select("a")
        self.assertNotEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)
        self.settled()
        self.assertIsNotNone(self.pane.picture)
        self.assertNotEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)

    def test_select_before_any_render(self):
        self.pane.select("a")
        self.settled()
        self.assertEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)

    def test_swatch_click_hides_part(self):
        self.pane.show(self.plans())
        self.settled()
        pic = self.pane.picture
        self.assertTrue(any(reddish(pv_pixel(pic, x, y)) for x, y in sample(pic)))
        self.pane.swatches[1].event_generate("<Button-1>", x=5, y=5)
        self.settled()
        self.assertEqual(self.pane.hidden, {1})
        pic = self.pane.picture
        self.assertFalse(any(reddish(pv_pixel(pic, x, y)) for x, y in sample(pic)))

    def test_empty_color_swatch_is_crossed_out_and_inert(self):
        self.pane.show(self.plans(colors=(1, 3)))
        self.settled()
        self.assertIn(2, self.pane.swatches)
        self.pane.swatches[2].event_generate("<Button-1>", x=5, y=5)
        self.pump(0.1)
        self.assertEqual(self.pane.hidden, set())

    def test_stale_result_is_dropped(self):
        real, calls, made = g.pv.render, [], {}
        lock = threading.Lock()
        def slow_first(parts, *args, **kw):
            with lock:
                calls.append(parts)
                n = len(calls)
            if n == 1:
                time.sleep(0.4)
            made[n] = real(parts, *args, **kw)
            return made[n]
        with mock.patch.object(g.pv, "render", slow_first):
            self.pane.show(self.plans(("a",), colors=(1,)))
            self.pane.show(self.plans(("b",), colors=(2,)))
            self.settled()
            self.pump(0.6)  # let the slow first render finish too
        self.assertIn(1, made)  # the slow first render did finish...
        self.assertIsNot(self.pane.picture, made[1])  # ...but was never shown
        self.assertEqual(sorted(self.pane.swatches), [1, 2, 3])
        pic = self.pane.picture
        self.assertFalse(any(reddish(pv_pixel(pic, x, y)) for x, y in sample(pic)))  # set b has no red part

    def test_tiny_pane_skips_render(self):
        self.root.geometry("30x30")
        self.pump(0.3)
        with mock.patch.object(g.pv, "render") as render:
            self.pane.show(self.plans())
            self.pump(0.5)
        render.assert_not_called()

    def test_picture_is_redrawn_after_being_squeezed_out(self):
        self.pane.show(self.plans(("a",), colors=(1,)))
        self.settled()
        self.root.geometry("200x30")
        self.pump(0.4)
        self.pane.show(self.plans(("b",), colors=(2,)))
        self.pump(0.4)
        self.root.geometry("420x320")
        self.pump(0.5)
        self.settled()
        pic = self.pane.picture
        self.assertIsNotNone(pic)
        self.assertFalse(any(reddish(pv_pixel(pic, x, y)) for x, y in sample(pic)))  # b has no red part

    def test_read_error_is_retried(self):
        real, calls = g.pv.load_parts, []
        def flaky(plan, *args, **kw):
            calls.append(plan)
            if len(calls) == 1:
                raise OSError("file busy")
            return real(plan, *args, **kw)
        with mock.patch.object(g.pv, "load_parts", flaky):
            self.pane.show(self.plans())
            self.settled()
            self.assertIn("file busy", self.pane.note_var.get())
            self.pane.redraw()
            self.settled()
        self.assertEqual(len(calls), 2)
        self.assertIsNotNone(self.pane.picture)

    def test_clear_shows_every_color_again(self):
        self.pane.show(self.plans())
        self.settled()
        self.pane.toggle(1)
        self.assertEqual(self.pane.hidden, {1})
        self.pane.clear()
        self.assertEqual(self.pane.hidden, set())

    def test_mark_stale_and_clear(self):
        self.pane.show(self.plans())
        self.settled()
        self.pane.mark_stale()
        self.assertIn("from previous render", self.pane.note_var.get())
        self.assertIsNotNone(self.pane.picture)
        self.pane.clear()
        self.assertEqual(self.pane.note_var.get(), "Nothing rendered yet.")
        self.assertIsNone(self.pane.picture)
        self.assertEqual(self.pane.set_names, [])
        self.assertEqual(self.pane.swatches, {})


class AppPreviewTests(GuiCase):
    def open_shown(self, scad: Path) -> "g.App":
        self.open(scad)
        self.root.deiconify()  # a withdrawn window has no size to draw into
        self.pump(0.3)
        return self.app

    def picture_after_render(self):
        self.render()
        self.wait(lambda: self.app.preview.shown_generation == self.app.preview.generation, timeout=20)
        return self.app.preview.picture

    def test_opening_another_model_clears_preview(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        app = self.open_shown(scad)
        plans = cs.plan(scad, "openscad", scad.with_suffix(".json"), {"a": {}}, self.tmp, True, 3)
        cube_stl(plans[0].jobs[0].stl, (0, 0, 0), 10)
        app.preview.show(plans)
        self.wait(lambda: app.preview.picture is not None, timeout=10)
        app.open_model(scad)  # the same model again keeps it
        self.assertIsNotNone(app.preview.picture)
        app.open_model(self.model(THREE_COLORS, name="other.scad"))
        self.assertIsNone(app.preview.picture)
        self.assertEqual(app.preview.note_var.get(), "Nothing rendered yet.")

    @needs_openscad
    def test_preview_after_render(self):
        self.open_shown(self.model(THREE_COLORS, sets={"small": {}, "large": {"SIZE": "20"}}))
        self.assertIsNotNone(self.picture_after_render())
        self.assertEqual(self.app.preview.set_names, ["small", "large"])
        self.assertEqual(sorted(self.app.preview.swatches), [1, 2, 3])

    @needs_openscad
    def test_failed_render_marks_preview_stale(self):
        scad = self.model(THREE_COLORS)
        self.open_shown(scad)
        self.app.set_log(True)  # a failure opens the log; open it now so the preview isn't resized and redrawn
        self.pump(0.3)
        before = self.picture_after_render()
        self.assertIsNotNone(before)
        scad.write_text(FAILING_COLOR_2, encoding="utf-8")
        self.render()
        self.pump(0.3)
        self.assertIs(self.app.preview.picture, before)
        self.assertIn("from previous render", self.app.preview.note_var.get())

    @needs_openscad
    def test_old_output_is_not_shown_as_new(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        self.open_shown(scad)
        self.app.keep_stl_var.set(False)
        self.assertIsNotNone(self.picture_after_render())
        scad.write_text("CC_COLOR_COUNT = 3;\nCC_COLOR = 0;\n", encoding="utf-8")  # every color empty
        self.assertIsNone(self.picture_after_render())
        self.assertEqual(self.app.preview.note_var.get(), "Nothing rendered yet.")

    @needs_openscad
    def test_preview_finds_flat_output_with_odd_set_name(self):
        self.open_shown(self.model(THREE_COLORS, sets={"a/b": {}}))
        self.app.subfolders_var.set(False)
        self.assertIsNotNone(self.picture_after_render())

    @needs_openscad
    def test_preview_without_kept_stls(self):
        self.open_shown(self.model(THREE_COLORS, sets={"a": {}}))
        self.app.keep_stl_var.set(False)
        self.assertIsNotNone(self.picture_after_render())
        self.assertFalse(any(self.tmp.rglob("*.stl")))

    @needs_openscad
    def test_preview_with_only_the_merged_3mf(self):
        self.open_shown(self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "20"}}))
        self.app.threemf_var.set(False)
        self.app.merge_var.set(True)
        self.app.keep_stl_var.set(False)
        self.assertIsNotNone(self.picture_after_render())
        self.assertEqual([f for f in self.files() if f.endswith((".stl", ".3mf"))], ["model_all_sets.3mf"])
        self.assertEqual(sorted(self.app.preview.swatches), [1, 2, 3])

    def test_compact_view_keeps_preview(self):
        self.open_shown(self.model(THREE_COLORS))
        self.app.set_compact(True)
        self.pump(0.2)
        self.assertTrue(self.app.preview.winfo_ismapped())

    def test_swatches_fit_in_compact_view(self):
        self.open_shown(self.model(THREE_COLORS))
        self.app.set_compact(True)
        self.pump(0.3)
        pane, row = self.app.preview, self.app.preview.swatch_row
        self.assertGreaterEqual(row.winfo_height(), 20)
        self.assertLessEqual(row.winfo_rooty() + row.winfo_height(), pane.winfo_rooty() + pane.winfo_height())
        self.assertGreater(pane.canvas.winfo_height(), 40)


def pv_pixel(pic, x, y):
    return g.pv.pixel(pic, x, y)


def sample(pic):
    return [(x, y) for y in range(0, pic.height, 3) for x in range(0, pic.width, 3)]


class DeleteOutputsTests(GuiCase):
    def setUp(self) -> None:
        super().setUp()
        self.scad = self.model(THREE_COLORS, sets={"a": {}, "b": {}})
        for name in ("a/model_a_1.stl", "b/model_b_1.stl"):
            cube_stl(self.tmp / name, (0, 0, 0), 1)
        cube_stl(self.tmp / "extra.stl", (0, 0, 0), 1)
        self.open(self.scad)

    def dialog(self):
        self.app.delete_outputs()
        self.pump(0.1)
        return self.app.clean_win

    def meshes(self) -> list[str]:
        return [f for f in self.files() if f.endswith(".stl")]

    def menu_state(self) -> str:
        return str(self.app.file_menu.entrycget("Delete Outputs…", "state"))

    def test_lists_model_outputs_even_for_unticked_sets(self):
        self.app.set_vars["b"].set(False)
        d = self.dialog()
        self.assertFalse(d.all_var.get())
        text = d.list_text.get("1.0", "end")
        self.assertIn("model_a_1.stl", text)
        self.assertIn("model_b_1.stl", text)
        self.assertNotIn("extra.stl", text)
        self.assertIn("2 files", d.summary_var.get())

    def test_ticking_the_box_updates_the_list_and_delete_removes_them(self):
        d = self.dialog()
        d.all_chk.invoke()
        self.assertIn("extra.stl", d.list_text.get("1.0", "end"))
        d.delete_btn.invoke()
        self.assertEqual(self.meshes(), [])
        self.assertIn("Deleted 3 files", self.app.status_label.cget("text"))
        self.assertFalse(d.winfo_exists())

    def test_cancel_deletes_nothing_and_the_box_is_not_remembered(self):
        d = self.dialog()
        d.all_chk.invoke()
        d.cancel_btn.invoke()
        self.assertEqual(len(self.meshes()), 3)
        self.assertFalse(self.dialog().all_var.get())

    def test_kept_imports_are_listed(self):
        self.scad.write_text('import("extra.stl");', encoding="utf-8")
        d = self.dialog()
        d.all_chk.invoke()
        self.assertIn("Keeping extra.stl", d.list_text.get("1.0", "end"))
        d.delete_btn.invoke()
        self.assertEqual(self.meshes(), ["extra.stl"])

    def test_nothing_to_delete(self):
        self.app.out_var.set(str(self.tmp / "empty"))
        d = self.dialog()
        self.assertEqual(str(d.delete_btn.cget("state")), "disabled")

    def test_unavailable_during_a_render(self):
        self.assertEqual(self.menu_state(), "normal")
        with mock.patch.object(g.App, "running", True):
            self.app.update_clean_menu()
            self.assertEqual(self.menu_state(), "disabled")
            self.app.delete_outputs()
            self.assertIsNone(self.app.clean_win)

    def test_render_started_while_open_blocks_delete(self):
        d = self.dialog()
        with mock.patch.object(g.App, "running", True):
            d.delete_btn.invoke()
        self.assertEqual(len(self.meshes()), 3)
        self.assertIn("render is running", d.summary_var.get())

    def test_preview_no_longer_shows_deleted_files(self):
        self.app.preview.show(self.app.preview_plans())
        self.dialog().delete_btn.invoke()
        self.assertEqual(self.app.preview.plans, {})
        self.assertEqual(self.app.preview.current, "a")

    def test_unavailable_without_a_model(self):
        self.app.model = None
        self.app.update_clean_menu()
        self.assertEqual(self.menu_state(), "disabled")


class EditorIntegrationTests(GuiCase):
    def setUp(self) -> None:
        super().setUp()
        # Any unsaved-changes prompt left at the end of a test answers "Discard".
        patcher = mock.patch.object(ed.messagebox, "askyesnocancel", return_value=False)
        self.ask_discard = patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.ask_discard.return_value = False  # a test may have answered Cancel; quit must go through
        super().tearDown()

    def open_with_editor(self, sets: dict | None = None, name: str = "model.scad"):
        scad = self.model(THREE_COLORS, name=name, sets={"a": {}} if sets is None else sets)
        self.open(scad)
        self.app.open_editor()
        self.pump(0.05)
        return scad

    def test_customize_opens_editor_on_open_model(self):
        scad = self.open_with_editor()
        self.assertEqual(self.app.editor_win.editor.scad, scad)
        for key in ("e", "E"):
            self.assertTrue(self.root.bind_all(f"<{g.MOD}-{key}>"), key)

    def test_editor_follows_model_switch(self):
        self.open_with_editor()
        other = self.model(THREE_COLORS, name="other.scad", sets={"x": {}})
        self.app.open_model(other)
        self.assertEqual(self.app.editor_win.editor.scad, other)
        self.assertEqual(self.app.editor_win.set_var.get(), "x")

    def test_model_switch_with_unsaved_edits_can_be_cancelled(self):
        scad = self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        other = self.model(THREE_COLORS, name="other.scad", sets={"x": {}})
        self.ask_discard.return_value = None
        self.app.open_model(other)
        self.assertEqual(self.app.model, scad)
        self.assertEqual(self.app.editor_win.editor.scad, scad)
        self.assertTrue(self.app.editor_win.editor.dirty)

    def test_save_updates_set_list(self):
        self.open_with_editor()
        with mock.patch.object(ed.simpledialog, "askstring", return_value="fresh"):
            self.app.editor_win.do_new()
        self.assertTrue(self.app.editor_win.do_save())
        self.assertEqual(list(self.app.set_vars), ["a", "fresh"])

    def write_sets(self, scad, sets: dict) -> None:
        time.sleep(0.05)  # make sure the file's modification time changes
        scad.with_suffix(".json").write_text(json.dumps({"fileFormatVersion": "1", "parameterSets": sets}),
                                             encoding="utf-8")

    def test_external_change_without_edits_reloads(self):
        scad = self.open_with_editor()
        self.write_sets(scad, {"a": {"SIZE": "4"}})
        with mock.patch.object(ed.messagebox, "askyesno") as ask:
            self.app.poll_files()
        ask.assert_not_called()
        self.assertEqual(self.app.editor_win.rows["SIZE"].var.get(), "4")

    def test_external_change_with_edits_asks(self):
        scad = self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        self.write_sets(scad, {"a": {"SIZE": "4"}})
        with mock.patch.object(ed.messagebox, "askyesno", return_value=False) as ask:
            self.app.poll_files()
            self.app.poll_files()
        ask.assert_called_once()
        self.assertEqual(self.app.editor_win.rows["SIZE"].var.get(), "7")
        self.assertTrue(self.app.editor_win.editor.dirty)

    def test_own_save_is_not_external(self):
        self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        with mock.patch.object(ed.messagebox, "askyesno") as ask:
            self.assertTrue(self.app.editor_win.do_save())
            self.app.poll_files()
        ask.assert_not_called()

    def test_scad_change_updates_editor_params(self):
        scad = self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        time.sleep(0.05)
        scad.write_text("EXTRA = 1;\n" + THREE_COLORS, encoding="utf-8")
        self.app.poll_files()
        self.assertIn("EXTRA", self.app.editor_win.rows)
        self.assertEqual(self.app.editor_win.rows["SIZE"].var.get(), "7")

    @needs_openscad
    def test_render_with_unsaved_edits_warns(self):
        self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        self.app.render()
        self.assertIn("unsaved", self.app.status_label.cget("text"))
        self.wait(lambda: not self.app.running)

    def test_unlock_resets_when_reopened(self):
        self.open_with_editor()
        self.app.editor_win.unlock_var.set(True)
        self.app.editor_win.close()
        self.app.open_editor()
        self.assertFalse(self.app.editor_win.unlock_var.get())

    def test_editor_fault_does_not_stop_polling(self):
        self.open_with_editor()
        with mock.patch.object(self.app.editor_win, "file_changed", side_effect=RuntimeError("boom")):
            self.app.poll_files()
        pending = [self.root.tk.call("after", "info", i) for i in self.root.tk.splitlist(self.root.tk.call("after", "info"))]
        self.assertEqual(sum("poll_files" in str(script) for script in pending), 1)

    def test_quit_with_unsaved_edits_can_be_cancelled(self):
        self.open_with_editor()
        self.app.editor_win.rows["SIZE"].var.set("7")
        self.ask_discard.return_value = None
        self.app.quit()
        self.assertTrue(self.root.winfo_exists())


if __name__ == "__main__":
    unittest.main()
