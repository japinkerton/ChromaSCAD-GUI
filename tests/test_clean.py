# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for deleting outputs: --clean and --clean-all.

Run from the chromascad folder:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import CLI, NO_COLORS, THREE_COLORS, TempDirCase, cs


class CleanCase(TempDirCase):
    def touch(self, *names: str) -> None:
        for name in names:
            p = self.tmp / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"mesh")

    def found(self, scad: Path, everything: bool = False, out: Path | None = None) -> list[str]:
        c = cs.find_outputs(scad, out or self.tmp, everything)
        return sorted(p.relative_to(c.root).as_posix() for p in c.delete)

    def kept(self, scad: Path, everything: bool = False) -> list[str]:
        c = cs.find_outputs(scad, self.tmp, everything)
        return sorted(p.relative_to(c.root).as_posix() for p, _ in c.keep)


class ModelOutputTests(CleanCase):
    def test_both_layouts_any_color_and_merged(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b/c": {}})
        ours = ["a/model_a.3mf", "a/model_a_1.stl", "a/model_a_9.stl", "b_c/model_b_c_1.stl",
                "model_a_1.stl", "model_all_sets.3mf", "model_b_c.3mf"]
        self.touch(*ours, "download.stl", "a/download.stl", "model_a_x.stl", "model_gone_1.stl")
        self.assertEqual(self.found(scad), sorted(ours))

    def test_matches_what_plan_writes(self):
        scad = self.model(THREE_COLORS, sets={"../odd": {}, "CON": {}, "x": {}, "X": {}})
        json_path, sets = cs.load_param_sets(scad)
        for sub in (True, False):
            with self.subTest(subfolders=sub):
                plans = cs.plan(scad, "openscad", json_path, sets, self.tmp, sub, None)
                paths = [p for sp in plans for p in (sp.threemf, *(j.stl for j in sp.jobs))]
                for p in paths:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b"mesh")
                self.assertLessEqual(set(paths), set(cs.find_outputs(scad, self.tmp).delete))

    def test_without_json(self):
        scad = self.model(NO_COLORS)
        self.touch("model.3mf", "model_1.stl", "model.stl", "models_1.stl")
        self.assertEqual(self.found(scad), ["model.3mf", "model_1.stl"])

    def test_renamed_set_in_its_own_folder(self):
        scad = self.model(THREE_COLORS, sets={"new": {}})
        self.touch("old/model_old_1.stl", "old/other_old_1.stl", "old/model_new_1.stl")
        self.assertEqual(self.found(scad), ["old/model_old_1.stl"])

    def test_similarly_named_model_is_left_alone(self):
        self.model(THREE_COLORS, name="model_lid.scad")
        scad = self.model(THREE_COLORS, sets={"lid": {}})
        self.touch("model_lid_1.stl", "model_lid.3mf", "lid/model_lid_1.stl")
        self.assertEqual(self.found(scad), ["lid/model_lid_1.stl"])
        self.assertEqual(self.kept(scad), ["model_lid.3mf", "model_lid_1.stl"])

    def test_broken_json_is_refused(self):
        scad = self.model(THREE_COLORS)
        scad.with_suffix(".json").write_text("{no", encoding="utf-8")
        with self.assertRaisesRegex(cs.ChromaError, "invalid JSON"):
            cs.find_outputs(scad, self.tmp)

    def test_missing_output_folder(self):
        self.assertEqual(self.found(self.model(NO_COLORS), out=self.tmp / "nope"), [])


class EverythingTests(CleanCase):
    def test_reaches_the_folder_and_set_folders_only(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        self.touch("x.STL", "y.3mf", "a/z.stl", "old/model_old_1.stl", "old/w.stl",
                   "library/part.stl", "a/deep/q.stl", "notes.txt", "part.obj")
        self.assertEqual(self.found(scad, True),
                         ["a/z.stl", "old/model_old_1.stl", "old/w.stl", "x.STL", "y.3mf"])

    def test_imports_are_kept(self):
        self.model('import("logo (1).stl"); f = "Plate.STL"; import(file=f);', name="other.scad")
        scad = self.model('import("a/inner.stl");', sets={"a": {"badge": "badge.3mf"}})
        self.touch("logo (1).stl", "plate.stl", "a/inner.stl", "badge.3mf", "junk.stl")
        self.assertEqual(self.found(scad, True), ["junk.stl"])
        self.assertEqual(self.kept(scad, True), ["a/inner.stl", "badge.3mf", "logo (1).stl", "plate.stl"])

    def test_model_output_that_is_imported_is_kept(self):
        self.model('import("model_1.stl");', name="other.scad")
        scad = self.model(NO_COLORS)
        self.touch("model_1.stl", "model_2.stl")
        self.assertEqual(self.found(scad), ["model_2.stl"])

    def test_import_from_a_separate_output_folder(self):
        scad = self.model('import("out/logo.stl");')
        self.touch("out/logo.stl", "out/junk.stl")
        self.assertEqual(self.found(scad, True, self.tmp / "out"), ["junk.stl"])

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_linked_folders_are_not_followed(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        self.touch("library/part.stl")
        (self.tmp / "a").symlink_to(self.tmp / "library")
        self.assertEqual(self.found(scad, True), [])


class DeleteTests(CleanCase):
    def test_empty_set_folders_go_and_others_stay(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {}})
        self.touch("a/model_a_1.stl", "a/.DS_Store", "b/model_b_1.stl", "b/notes.txt")
        deleted, errors = cs.delete_outputs(cs.find_outputs(scad, self.tmp))
        self.assertEqual((len(deleted), errors), (2, []))
        self.assertFalse((self.tmp / "a").exists())
        self.assertEqual(self.files(), ["b/notes.txt", "model.json", "model.scad"])

    def test_output_folder_itself_stays(self):
        scad = self.model(NO_COLORS)
        self.touch("out/model_1.stl")
        cs.delete_outputs(cs.find_outputs(scad, self.tmp / "out"))
        self.assertTrue((self.tmp / "out").is_dir())

    def test_a_locked_file_is_reported_and_the_rest_go(self):
        scad = self.model(NO_COLORS)
        self.touch("model_1.stl", "model_2.stl")
        c = cs.find_outputs(scad, self.tmp)
        real = Path.unlink

        def unlink(path, *args, **kwargs):
            if path.name == "model_1.stl":
                raise PermissionError("in use")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink):
            deleted, errors = cs.delete_outputs(c)
        self.assertEqual([p.name for p in deleted], ["model_2.stl"])
        self.assertIn("model_1.stl", errors[0])


class CliTests(CleanCase):
    def setUp(self) -> None:
        super().setUp()
        self.scad = self.model(NO_COLORS)
        self.touch("model_1.stl", "extra.stl")

    def ask(self, answer: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), str(self.scad), *args], input=answer,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def left(self) -> list[str]:
        return [f for f in self.files() if f.endswith(".stl")]

    def test_yes_answer_deletes(self):
        proc = self.ask("y\n", "--clean")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("model_1.stl", proc.stdout)
        self.assertEqual(self.left(), ["extra.stl"])

    def test_no_answer_or_no_terminal_deletes_nothing(self):
        for answer in ("n\n", "\n", ""):
            with self.subTest(answer=answer):
                proc = self.ask(answer, "--clean-all")
                self.assertEqual(proc.returncode, 1)
                self.assertIn("Nothing deleted", proc.stdout)
                self.assertEqual(self.left(), ["extra.stl", "model_1.stl"])

    def test_dry_run_only_lists_even_with_yes(self):
        proc = self.ask("", "--clean-all", "--dry-run", "--yes")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("extra.stl", proc.stdout)
        self.assertEqual(self.left(), ["extra.stl", "model_1.stl"])

    def test_yes_flag_and_nothing_left(self):
        self.assertEqual(self.ask("", "--clean-all", "--yes").returncode, 0)
        self.assertEqual(self.left(), [])
        proc = self.ask("", "--clean")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No outputs to delete", proc.stdout)

    def test_bad_combinations(self):
        for args in (["--clean", "--clean-all"], ["--yes"], ["--clean", "-s", "a"], ["--clean", "--list"]):
            with self.subTest(args=args):
                self.assertEqual(self.ask("", *args).returncode, 2)
        self.assertEqual(self.left(), ["extra.stl", "model_1.stl"])


if __name__ == "__main__":
    unittest.main()
