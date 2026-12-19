# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad.py: unit tests plus end-to-end runs against a real OpenSCAD.

Run from the chromascad folder:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import (EMPTY_COLOR_2, FAILING_COLOR_2, NO_COLORS, NS, THREE_COLORS, TempDirCase, cs,
                     mesh_objects, needs_openscad, read_3mf)


# --------------------------------------------------------------------------- #
# Unit tests
# --------------------------------------------------------------------------- #

class ParamSetTests(TempDirCase):
    def test_no_json_gives_one_default_set(self):
        json_path, sets = cs.load_param_sets(self.model(THREE_COLORS))
        self.assertIsNone(json_path)
        self.assertEqual(sets, {cs.DEFAULT_SET: {}})

    def test_sets_are_read_in_order(self):
        scad = self.model(THREE_COLORS, sets={"b": {"SIZE": "5"}, "a": {}})
        json_path, sets = cs.load_param_sets(scad)
        self.assertEqual(json_path, scad.with_suffix(".json"))
        self.assertEqual(list(sets), ["b", "a"])

    def test_invalid_json_is_a_clear_error(self):
        scad = self.model(THREE_COLORS)
        scad.with_suffix(".json").write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(cs.ChromaError, "invalid JSON"):
            cs.load_param_sets(scad)

    def test_json_without_sets_is_an_error(self):
        scad = self.model(THREE_COLORS, sets={})
        with self.assertRaisesRegex(cs.ChromaError, "no parameterSets"):
            cs.load_param_sets(scad)


class ConfigTests(TempDirCase):
    """config.json is read from the ChromaSCAD folder, then from the per-user folder,
    whose keys win. The app on macOS carries its own copy of the folder, so settings
    that should survive rebuilding it go in the per-user file."""

    def load(self, folder=None, user=None):
        paths = []
        for name, text in (("folder", folder), ("user", user)):
            path = self.tmp / name / "config.json"
            if text is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            paths.append(path)
        with mock.patch.object(cs, "config_paths", return_value=paths):
            return cs.load_config()

    def test_defaults_when_neither_file_exists(self):
        self.assertEqual(self.load(), cs.DEFAULT_CONFIG)

    def test_folder_file_alone(self):
        self.assertEqual(self.load(folder='{"jobs": 3}')["jobs"], 3)

    def test_user_file_alone(self):
        self.assertEqual(self.load(user='{"merge_sets": true}')["merge_sets"], True)

    def test_user_file_wins_key_by_key(self):
        cfg = self.load(folder='{"jobs": 3, "openscad_path": "/a"}', user='{"openscad_path": "/b"}')
        self.assertEqual((cfg["jobs"], cfg["openscad_path"]), (3, "/b"))

    def test_bad_json_names_the_file(self):
        with self.assertRaises(cs.ChromaError) as caught:
            self.load(folder='{"jobs": 3}', user="{oops")
        self.assertIn(str(self.tmp / "user" / "config.json"), str(caught.exception))

    def test_config_paths_are_the_folder_then_the_user_folder(self):
        self.assertEqual(cs.config_paths(), [cs.SCRIPT_DIR / "config.json", cs.user_dir() / "config.json"])

    def test_user_folder_on_macos(self):
        with mock.patch.object(cs.sys, "platform", "darwin"):
            self.assertEqual(cs.user_dir(), Path.home() / "Library" / "Application Support" / "ChromaSCAD")


class ColorCountTests(TempDirCase):
    def test_scad_default(self):
        self.assertEqual(cs.scad_default_color_count(self.model(THREE_COLORS)), 3)

    def test_scad_default_ignores_comments_and_accepts_tight_spacing(self):
        scad = self.model("// CC_COLOR_COUNT = 9;\nCC_COLOR_COUNT=4; // four\n")
        self.assertEqual(cs.scad_default_color_count(scad), 4)

    def test_scad_default_with_byte_order_mark(self):
        # PowerShell 5.1 and older Notepad save UTF-8 with a BOM; OpenSCAD accepts it.
        scad = self.tmp / "bom.scad"
        scad.write_bytes(b"\xef\xbb\xbfCC_COLOR_COUNT = 2;\n")
        self.assertEqual(cs.scad_default_color_count(scad), 2)

    def test_missing_scad_default(self):
        self.assertIsNone(cs.scad_default_color_count(self.model(NO_COLORS)))

    def test_precedence_override_then_set_then_scad_then_one(self):
        self.assertEqual(cs.color_count({"CC_COLOR_COUNT": "4"}, 2, 3, "s"), 2)
        self.assertEqual(cs.color_count({"CC_COLOR_COUNT": "4"}, None, 3, "s"), 4)
        self.assertEqual(cs.color_count({"CC_COLOR_COUNT": 5}, None, 3, "s"), 5)  # JSON number
        self.assertEqual(cs.color_count({}, None, 3, "s"), 3)
        self.assertEqual(cs.color_count({}, None, None, "s"), 1)

    def test_calculated_scad_default_is_reported(self):
        scad = self.model("COLORS = 3;\nCC_COLOR_COUNT = COLORS + 1;\nCC_COLOR = 0;\ncube(1);\n")
        self.assertEqual(cs.scad_default_color_count(scad), "COLORS + 1")
        with self.assertRaisesRegex(cs.ChromaError, "COLORS \\+ 1.*not a plain number"):
            cs.color_count({}, None, "COLORS + 1", "s")
        # A set value or -c still wins, so a calculated default isn't a dead end.
        self.assertEqual(cs.color_count({"CC_COLOR_COUNT": "2"}, None, "COLORS + 1", "s"), 2)
        self.assertEqual(cs.color_count({}, 4, "COLORS + 1", "s"), 4)

    def test_calculated_scad_default_fails_the_cli(self):
        scad = self.model("CC_COLOR_COUNT = len([1, 2]);\nCC_COLOR = 0;\ncube(1);\n")
        proc = self.run_cli(scad, "--list")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not a plain number", proc.stderr)
        self.assertNotIn("single color", proc.stdout)

    def test_non_integer_set_value_is_an_error(self):
        with self.assertRaisesRegex(cs.ChromaError, "not an integer"):
            cs.color_count({"CC_COLOR_COUNT": "three"}, None, 3, "s")


class PlanTests(TempDirCase):
    def test_json_sets_with_subfolders(self):
        scad = self.model(THREE_COLORS, sets={"small": {"CC_COLOR_COUNT": "2"}, "big": {}})
        json_path, sets = cs.load_param_sets(scad)
        plans = cs.plan(scad, "openscad", json_path, sets, self.tmp, True, None)
        self.assertEqual([(p.name, p.colors) for p in plans], [("small", 2), ("big", 3)])
        self.assertEqual(plans[0].threemf, self.tmp / "small" / "model_small.3mf")
        self.assertEqual([j.stl.name for j in plans[1].jobs], ["model_big_1.stl", "model_big_2.stl", "model_big_3.stl"])
        cmd = plans[0].jobs[1].cmd
        self.assertEqual(cmd[cmd.index("-P") + 1], "small")
        self.assertIn("CC_COLOR=2", cmd)
        self.assertEqual(cmd[-1], str(scad))

    def test_flat_layout(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        json_path, sets = cs.load_param_sets(scad)
        plans = cs.plan(scad, "openscad", json_path, sets, self.tmp, False, None)
        self.assertEqual(plans[0].out_dir, self.tmp)

    def test_no_json_names_and_no_param_flags(self):
        scad = self.model(THREE_COLORS)
        json_path, sets = cs.load_param_sets(scad)
        plans = cs.plan(scad, "openscad", json_path, sets, self.tmp, True, None)
        self.assertEqual(plans[0].threemf, self.tmp / "model.3mf")
        self.assertEqual(plans[0].jobs[0].stl, self.tmp / "model_1.stl")
        self.assertNotIn("-p", plans[0].jobs[0].cmd)

    def test_set_names_cannot_escape_the_output_folder(self):
        scad = self.model(THREE_COLORS, sets={"../escape": {}, "a/b": {}, 'what?:*"<>|': {}})
        json_path, sets = cs.load_param_sets(scad)
        out = self.tmp / "out"
        for subfolders in (True, False):
            for p in cs.plan(scad, "openscad", json_path, sets, out, subfolders, None):
                for path in [p.threemf] + [j.stl for j in p.jobs]:
                    self.assertTrue(path.resolve().is_relative_to(out.resolve()), path)
                    # one folder per set, or none: never deeper
                    self.assertEqual(len(path.resolve().relative_to(out.resolve()).parts), 2 if subfolders else 1, path)
                    self.assertFalse(set('<>:"|?*') & set(path.name), path.name)  # illegal on Windows

    def test_distinct_set_names_never_share_output_files(self):
        scad = self.model(THREE_COLORS, sets={"a/b": {}, "a_b": {}, "a:b": {}})
        json_path, sets = cs.load_param_sets(scad)
        for subfolders in (True, False):
            plans = cs.plan(scad, "openscad", json_path, sets, self.tmp, subfolders, None)
            outputs = [p.threemf for p in plans] + [j.stl for p in plans for j in p.jobs]
            self.assertEqual(len(outputs), len(set(outputs)), outputs)

    def test_zero_colors_is_an_error(self):
        scad = self.model(THREE_COLORS, sets={"a": {"CC_COLOR_COUNT": "0"}})
        json_path, sets = cs.load_param_sets(scad)
        with self.assertRaisesRegex(cs.ChromaError, ">= 1"):
            cs.plan(scad, "openscad", json_path, sets, self.tmp, True, None)


def binary_stl(path: Path, triangles: list) -> None:
    data = bytearray(b"\0" * 80 + struct.pack("<I", len(triangles)))
    for tri in triangles:
        data += struct.pack("<3f", 0, 0, 0)
        for v in tri:
            data += struct.pack("<3f", *v)
        data += b"\0\0"
    path.write_bytes(bytes(data))


SQUARE = [((0, 0, 0), (1, 0, 0), (1, 1, 0)), ((0, 0, 0), (1, 1, 0), (0, 1, 0))]


class StlAnd3mfTests(TempDirCase):
    def test_binary_stl_shares_vertices(self):
        stl = self.tmp / "a.stl"
        binary_stl(stl, SQUARE)
        verts, faces = cs.read_stl(stl)
        self.assertEqual(len(verts), 4)
        self.assertEqual(len(faces), 2)

    def test_ascii_stl(self):
        stl = self.tmp / "a.stl"
        lines = ["solid t"]
        for tri in SQUARE:
            lines += ["facet normal 0 0 1", "outer loop"]
            lines += [f"vertex {x} {y} {z}" for x, y, z in tri]
            lines += ["endloop", "endfacet"]
        stl.write_text("\n".join(lines + ["endsolid t"]), encoding="ascii")
        verts, faces = cs.read_stl(stl)
        self.assertEqual((len(verts), len(faces)), (4, 2))

    def test_binary_stl_merges_points_equal_to_five_decimals(self):
        # 0.0, -0.0 and 0.000001 are different bytes but the same point to 5 decimals.
        stl = self.tmp / "a.stl"
        binary_stl(stl, [((0.0, 0, 0), (1, 0, 0), (1, 1, 0)),
                         ((-0.0, 0, 0), (1, 1, 0), (0, 1, 0)),
                         ((0.000001, 0, 0), (0, 1, 0), (0, 1, 1))])
        verts, faces = cs.read_stl(stl)
        self.assertEqual(len(verts), 5)
        self.assertEqual([f[0] for f in faces], [0, 0, 0])
        self.assertEqual(verts[0], (0.0, 0.0, 0.0))

    def test_binary_stl_vertex_order_is_first_seen(self):
        stl = self.tmp / "a.stl"
        binary_stl(stl, [((2, 0, 0), (0, 3, 0), (0, 0, 4)), ((0, 0, 4), (0, 3, 0), (5, 5, 5))])
        verts, faces = cs.read_stl(stl)
        self.assertEqual(verts, [(2, 0, 0), (0, 3, 0), (0, 0, 4), (5, 5, 5)])
        self.assertEqual(faces, [(0, 1, 2), (2, 1, 3)])

    def test_degenerate_triangles_are_dropped(self):
        stl = self.tmp / "a.stl"
        binary_stl(stl, SQUARE + [((0, 0, 0), (0, 0, 0), (1, 1, 0))])
        self.assertEqual(len(cs.read_stl(stl)[1]), 2)

    def test_3mf_has_one_object_with_a_part_per_color(self):
        a, b = self.tmp / "a.stl", self.tmp / "b.stl"
        binary_stl(a, SQUARE)
        binary_stl(b, [((0, 0, 1), (1, 0, 1), (1, 1, 1))])
        out = self.tmp / "x.3mf"
        cs.write_3mf(out, [(1, a), (3, b)], 'name with "quotes" & <brackets>')
        model = read_3mf(out)
        meshes = mesh_objects(model)
        self.assertEqual([o.get("name") for o in meshes], ["color_1", "color_3"])
        self.assertEqual(len(meshes[0].findall(".//m:vertex", NS)), 4)
        self.assertEqual(len(model.findall(".//m:basematerials/m:base", NS)), 2)
        parent = [o for o in model.iterfind("m:resources/m:object", NS) if o.find("m:components", NS) is not None]
        self.assertEqual(len(parent), 1)
        self.assertEqual(parent[0].get("name"), 'name with "quotes" & <brackets>')
        self.assertEqual(len(parent[0].findall(".//m:component", NS)), 2)
        self.assertEqual(model.find("m:build/m:item", NS).get("objectid"), parent[0].get("id"))
        self.assertFalse(out.with_suffix(".3mf.tmp").exists())

    def test_3mf_is_byte_identical_across_runs(self):
        a = self.tmp / "a.stl"
        binary_stl(a, SQUARE)
        first, second = self.tmp / "1.3mf", self.tmp / "2.3mf"
        cs.write_3mf(first, [(1, a)], "m")
        time.sleep(2.1)  # zip timestamps have 2-second resolution: make sure the clock has moved on
        cs.write_3mf(second, [(1, a)], "m")
        self.assertEqual(first.read_bytes(), second.read_bytes())


    def test_merged_3mf_has_an_object_per_set_laid_out_in_a_row(self):
        a, b, c = self.tmp / "a.stl", self.tmp / "b.stl", self.tmp / "c.stl"
        binary_stl(a, SQUARE)                                               # x 0..1
        binary_stl(b, [((0, 0, 1), (1, 0, 1), (1, 1, 1))])                  # x 0..1
        binary_stl(c, [((-5, 2, 0), (5, 2, 0), (5, 9, 0))])                 # x -5..5, y 2..9
        out = self.tmp / "all.3mf"
        cs.write_3mf_objects(out, [("m small", [(1, a), (2, b)]), ("m large", [(2, c)])], "m", spread=True)
        model = read_3mf(out)
        parents = [o for o in model.iterfind("m:resources/m:object", NS) if o.find("m:components", NS) is not None]
        self.assertEqual([o.get("name") for o in parents], ["m small", "m large"])
        self.assertEqual([len(o.findall(".//m:component", NS)) for o in parents], [2, 1])
        # one shared material list, and each part points at its own color
        self.assertEqual([m.get("name") for m in model.iterfind(".//m:basematerials/m:base", NS)],
                         ["color_1", "color_2"])
        self.assertEqual([(o.get("name"), o.get("pindex")) for o in mesh_objects(model)],
                         [("color_1", "0"), ("color_2", "1"), ("color_2", "1")])
        # the first set stays put; the second starts MERGE_GAP to its right, on the same row
        items = model.findall("m:build/m:item", NS)
        self.assertEqual([i.get("objectid") for i in items], [o.get("id") for o in parents])
        moves = [[float(v) for v in i.get("transform").split()[9:]] for i in items]
        self.assertEqual(moves, [[0, 0, 0], [1 + cs.MERGE_GAP + 5, -2, 0]])

    def test_single_set_3mf_is_not_moved(self):
        a = self.tmp / "a.stl"
        binary_stl(a, SQUARE)
        cs.write_3mf(self.tmp / "x.3mf", [(1, a)], "m")
        self.assertIsNone(read_3mf(self.tmp / "x.3mf").find("m:build/m:item", NS).get("transform"))


class RunJobTests(TempDirCase):
    """run_job() must read OpenSCAD's messages from stdout too: Windows' openscad.com
    writes them there. A Python one-liner stands in for OpenSCAD, so this runs anywhere."""

    def job(self, code: str) -> cs.Job:
        return cs.Job("default", 1, self.tmp / "out.stl", [sys.executable, "-c", code])

    def test_error_on_stdout_is_a_failure(self):
        r = cs.run_job(self.job("print('ERROR: Assertion failed: \"deliberate failure\"')"))
        self.assertEqual(r.status, "failed")
        self.assertIn("deliberate failure", r.output)

    def test_empty_marker_on_stdout_is_empty_even_with_exit_1(self):
        r = cs.run_job(self.job("import sys; print('Current top level object is empty.'); sys.exit(1)"))
        self.assertEqual(r.status, "empty")

    def test_warning_on_stdout_is_kept(self):
        code = ("import pathlib; pathlib.Path(r'%s').write_bytes(b'x' * 84); "
                "print('WARNING: Ignoring unknown variable')") % (self.tmp / "out.stl")
        r = cs.run_job(self.job(code))
        self.assertEqual(r.status, "ok")
        self.assertIn("WARNING: Ignoring unknown variable", r.output)

    def test_messages_on_stderr_still_count(self):  # macOS and Linux OpenSCAD
        r = cs.run_job(self.job("import sys; print('ERROR: boom', file=sys.stderr)"))
        self.assertEqual(r.status, "failed")
        self.assertIn("boom", r.output)


class ShellJoinTests(unittest.TestCase):
    CMD = [r"C:\Program Files\OpenSCAD\openscad.com", "-P", "big one", "-D", "CC_COLOR=1"]

    def test_windows_uses_double_quotes(self):
        with mock.patch.object(cs, "WINDOWS", True):
            self.assertEqual(cs.shell_join(self.CMD),
                             r'"C:\Program Files\OpenSCAD\openscad.com" -P "big one" -D CC_COLOR=1')

    def test_elsewhere_uses_posix_quoting(self):
        with mock.patch.object(cs, "WINDOWS", False):
            self.assertEqual(cs.shell_join(["/usr/bin/openscad", "-P", "big one"]),
                             "/usr/bin/openscad -P 'big one'")


class ArgumentTests(TempDirCase):
    def test_no_stl_with_no_3mf_is_rejected(self):
        r = self.run_cli(self.model(THREE_COLORS), "--no-stl", "--no-3mf")
        self.assertEqual(r.returncode, 2)
        self.assertIn("would produce nothing", r.stderr)

    def test_merge_alone_is_enough_output(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        r = self.run_cli(scad, "--no-stl", "--no-3mf", "--merge", "--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("model_all_sets.3mf", r.stdout)

    def test_merge_without_sets_and_nothing_else_is_rejected(self):
        r = self.run_cli(self.model(THREE_COLORS), "--no-stl", "--no-3mf", "--merge", "--list")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--merge needs parameter sets", r.stderr)

    def test_merged_3mf_cannot_overwrite_a_set_output(self):
        scad = self.model(THREE_COLORS, sets={"all_sets": {}})
        r = self.run_cli(scad, "--flat", "--merge", "--list")
        self.assertEqual(r.returncode, 2)
        self.assertIn("would overwrite", r.stderr)
        self.assertEqual(self.run_cli(scad, "--merge", "--list").returncode, 0)  # subfolders keep them apart

    def test_jobs_and_colors_must_be_positive(self):
        scad = self.model(THREE_COLORS)
        self.assertEqual(self.run_cli(scad, "-j", "0").returncode, 2)
        self.assertEqual(self.run_cli(scad, "-c", "0").returncode, 2)

    def test_missing_model(self):
        r = self.run_cli(self.tmp / "nope.scad")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no such file", r.stderr)

    def test_unknown_set(self):
        r = self.run_cli(self.model(THREE_COLORS, sets={"a": {}}), "-s", "zzz")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown parameter set", r.stderr)

    def test_bad_openscad_path(self):
        r = self.run_cli(self.model(THREE_COLORS), "--openscad", str(self.tmp / "missing-openscad"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("OpenSCAD not found", r.stderr)


# --------------------------------------------------------------------------- #
# End-to-end with OpenSCAD
# --------------------------------------------------------------------------- #

@needs_openscad
class RenderTests(TempDirCase):
    def test_three_colors_no_json(self):
        r = self.run_cli(self.model(THREE_COLORS))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(), ["model.3mf", "model.scad", "model_1.stl", "model_2.stl", "model_3.stl"])
        meshes = mesh_objects(read_3mf(self.tmp / "model.3mf"))
        self.assertEqual(len(meshes), 3)
        # every part matches its STL exactly
        for i, obj in enumerate(meshes, 1):
            verts, faces = cs.read_stl(self.tmp / f"model_{i}.stl")
            self.assertEqual(len(obj.findall(".//m:vertex", NS)), len(verts))
            self.assertEqual(len(obj.findall(".//m:triangle", NS)), len(faces))

    def test_parameter_sets_subfolders_and_flat(self):
        sets = {"small": {"SIZE": "4"}, "two": {"CC_COLOR_COUNT": "2"}}
        scad = self.model(THREE_COLORS, sets=sets, folder=self.tmp / "m")
        r = self.run_cli(scad, "-o", self.tmp / "sub")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(self.tmp / "sub"), [
            "small/model_small.3mf", "small/model_small_1.stl", "small/model_small_2.stl",
            "small/model_small_3.stl", "two/model_two.3mf", "two/model_two_1.stl", "two/model_two_2.stl"])
        r = self.run_cli(scad, "-o", self.tmp / "flat", "--flat", "-s", "two")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(self.tmp / "flat"), ["model_two.3mf", "model_two_1.stl", "model_two_2.stl"])

    def test_parameter_values_reach_openscad(self):
        scad = self.model(THREE_COLORS, sets={"small": {"SIZE": "4"}, "large": {"SIZE": "40"}})
        self.assertEqual(self.run_cli(scad, "--no-3mf", "-c", "1").returncode, 0)
        small = max(v[0] for v in cs.read_stl(self.tmp / "small" / "model_small_1.stl")[0])
        large = max(v[0] for v in cs.read_stl(self.tmp / "large" / "model_large_1.stl")[0])
        self.assertEqual((small, large), (4, 40))

    def test_empty_color_is_a_warning_and_left_out_of_the_3mf(self):
        r = self.run_cli(self.model(EMPTY_COLOR_2))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("color 2 produced no geometry", r.stdout)
        self.assertNotIn("model_2.stl", self.files())
        self.assertEqual([o.get("name") for o in mesh_objects(read_3mf(self.tmp / "model.3mf"))], ["color_1", "color_3"])

    def test_failed_color_exits_1_shows_the_error_and_skips_the_3mf(self):
        r = self.run_cli(self.model(FAILING_COLOR_2))
        self.assertEqual(r.returncode, 1)
        self.assertIn("deliberate failure", r.stdout)
        self.assertIn("skipping 3MF", r.stdout)
        self.assertNotIn("model.3mf", self.files())

    def test_failed_top_level_assert_is_a_failure(self):
        # OpenSCAD still exports geometry and exits 0 here; the ERROR line is the only signal.
        r = self.run_cli(self.model(THREE_COLORS + 'assert(SIZE < 5, "SIZE too big");\n'))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("SIZE too big", r.stdout)
        self.assertEqual(self.files(), ["model.scad"])  # no STLs or 3MF from a failed model

    def test_warnings_are_shown_for_successful_renders(self):
        r = self.run_cli(self.model(THREE_COLORS + "x = undefined_thing + 1;\n"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WARNING: Ignoring unknown variable", r.stdout)

    def test_model_without_colors_renders_as_one(self):
        r = self.run_cli(self.model(NO_COLORS))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("single color", r.stdout)
        self.assertEqual(len(mesh_objects(read_3mf(self.tmp / "model.3mf"))), 1)

    def test_no_stl_keeps_only_the_3mf(self):
        r = self.run_cli(self.model(THREE_COLORS), "--no-stl")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(), ["model.3mf", "model.scad"])

    def test_no_3mf_keeps_only_stls(self):
        self.assertEqual(self.run_cli(self.model(THREE_COLORS), "--no-3mf").returncode, 0)
        self.assertNotIn("model.3mf", self.files())

    def test_list_and_dry_run_write_nothing(self):
        scad = self.model(THREE_COLORS, sets={"a": {}})
        for flag in ("--list", "--dry-run"):
            r = self.run_cli(scad, flag)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.files(), ["model.json", "model.scad"])
        self.assertIn("model_a_3.stl", self.run_cli(scad, "--list").stdout)
        self.assertEqual(self.run_cli(scad, "--dry-run").stdout.count("CC_COLOR="), 3)

    def test_stale_output_is_never_mistaken_for_fresh(self):
        scad = self.model(EMPTY_COLOR_2)
        (self.tmp / "model_2.stl").write_bytes(b"stale")
        self.assertEqual(self.run_cli(scad).returncode, 0)
        self.assertNotIn("model_2.stl", self.files())

    def test_paths_with_spaces_and_accents(self):
        folder = self.tmp / "my models ü"
        scad = self.model(THREE_COLORS, name="badge one é.scad", sets={"big one": {}}, folder=folder)
        r = self.run_cli(scad)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("big one/badge one é_big one.3mf", self.files(folder))

    def test_awkward_set_names_render_inside_the_output_folder(self):
        scad = self.model(THREE_COLORS, sets={"../escape": {}, "a/b": {}}, folder=self.tmp / "m")
        r = self.run_cli(scad, "-o", self.tmp / "m" / "out", "-c", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        outside = [f for f in self.files() if not f.startswith("m/")]
        self.assertEqual(outside, [])

    def test_job_count_does_not_change_results(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "6"}})
        self.assertEqual(self.run_cli(scad, "-o", self.tmp / "one", "-j", "1").returncode, 0)
        self.assertEqual(self.run_cli(scad, "-o", self.tmp / "many", "-j", "8").returncode, 0)
        one, many = self.files(self.tmp / "one"), self.files(self.tmp / "many")
        self.assertEqual(one, many)
        for f in one:
            self.assertEqual((self.tmp / "one" / f).read_bytes(), (self.tmp / "many" / f).read_bytes(), f)

    def test_bundled_demo_renders(self):
        demo = Path(__file__).resolve().parent.parent / "examples" / "demo.scad"
        r = self.run_cli(demo, "-o", self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("6 ok, 0 empty, 0 failed", r.stdout)

    def test_merge_puts_every_set_in_one_3mf(self):
        sets = {"small": {"SIZE": "4"}, "two": {"CC_COLOR_COUNT": "2"}}
        scad = self.model(THREE_COLORS, sets=sets, folder=self.tmp / "m")
        r = self.run_cli(scad, "-o", self.tmp / "out", "--merge")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        files = self.files(self.tmp / "out")
        self.assertIn("model_all_sets.3mf", files)
        self.assertIn("small/model_small.3mf", files)  # the per-set files are still made
        model = read_3mf(self.tmp / "out" / "model_all_sets.3mf")
        parents = [o for o in model.iterfind("m:resources/m:object", NS) if o.find("m:components", NS) is not None]
        self.assertEqual([o.get("name") for o in parents], ["model small", "model two"])
        self.assertEqual([len(o.findall(".//m:component", NS)) for o in parents], [3, 2])
        # each part is the same mesh as that set's own STL
        parts = mesh_objects(model)
        stls = [f"small/model_small_{i}.stl" for i in (1, 2, 3)] + [f"two/model_two_{i}.stl" for i in (1, 2)]
        for obj, stl in zip(parts, stls):
            verts, _ = cs.read_stl(self.tmp / "out" / stl)
            self.assertEqual(len(obj.findall(".//m:vertex", NS)), len(verts), stl)

    def test_merge_only_with_no_stl(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "6"}})
        r = self.run_cli(scad, "--merge", "--no-3mf", "--no-stl")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.files(), ["model.json", "model.scad", "model_all_sets.3mf"])

    def test_merge_leaves_out_a_failed_set(self):
        scad = self.model(THREE_COLORS + 'assert(SIZE < 50, "SIZE too big");\n',
                          sets={"ok": {}, "bad": {"SIZE": "99"}})
        r = self.run_cli(scad, "--merge")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("leaving 'bad' out of the merged 3MF", r.stdout)
        model = read_3mf(self.tmp / "model_all_sets.3mf")
        names = [o.get("name") for o in model.iterfind("m:resources/m:object", NS) if o.find("m:components", NS) is not None]
        self.assertEqual(names, ["model ok"])

    def test_merge_without_sets_is_a_note(self):
        r = self.run_cli(self.model(THREE_COLORS), "--merge")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--merge needs parameter sets", r.stdout)
        self.assertNotIn("model_all_sets.3mf", self.files())

    def test_merged_3mf_is_byte_identical_across_runs(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b": {"SIZE": "6"}})
        self.assertEqual(self.run_cli(scad, "--merge", "-o", self.tmp / "1").returncode, 0)
        time.sleep(2.1)
        self.assertEqual(self.run_cli(scad, "--merge", "-o", self.tmp / "2").returncode, 0)
        self.assertEqual((self.tmp / "1" / "model_all_sets.3mf").read_bytes(),
                         (self.tmp / "2" / "model_all_sets.3mf").read_bytes())


if __name__ == "__main__":
    unittest.main()
