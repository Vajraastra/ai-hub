"""Checks for the modular dataset preparation nodes (no ComfyUI needed)."""

import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest

import torch
from PIL import Image

_TMP = tempfile.TemporaryDirectory()
_ROOT = Path(_TMP.name)
(_ROOT / "input").mkdir()
(_ROOT / "output").mkdir()
_stub = types.ModuleType("folder_paths")
_stub.get_input_directory = lambda: str(_ROOT / "input")
_stub.get_output_directory = lambda: str(_ROOT / "output")
_stub.get_annotated_filepath = lambda name: str(_ROOT / "input" / name)
sys.modules["folder_paths"] = _stub

_SPEC = importlib.util.spec_from_file_location(
    "dataset_prepare_under_test", Path(__file__).resolve().parents[1] / "dataset_prepare.py")
m = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m)


def subject(width=40, height=20):
    rgb = torch.rand(1, height, width, 3)
    alpha = torch.zeros(1, height, width)
    alpha[:, 5:15, 10:30] = 1
    return rgb, alpha


class SourceTests(unittest.TestCase):
    def test_folder_walks_in_order_and_wraps(self):
        folder = _ROOT / "lote"
        folder.mkdir()
        for name in ("b.png", "a.jpg", "c.png"):
            Image.new("RGB", (8, 6), "red").save(folder / name)
        (folder / "x.txt").write_text("no")
        node = m.AIHubDatasetSource()
        names = [node.load(m.FOLDER, "", str(folder), i, False)[2] for i in range(4)]
        self.assertEqual(names, ["a", "b", "c", "a"])
        info = node.load(m.FOLDER, "", str(folder), 4, False)[3]
        self.assertIn("2 de 3", info)
        self.assertIn("vuelta 2", info)

    def test_alpha_is_kept_as_opacity(self):
        path = _ROOT / "input" / "t.png"
        Image.new("RGBA", (4, 4), (255, 0, 0, 128)).save(path)
        rgb, alpha, name, _, _, total = m.AIHubDatasetSource().load(m.SINGLE, "t.png", "", 0, False)
        self.assertEqual((name, total), ("t", 1))
        self.assertAlmostEqual(float(alpha.mean()), 128 / 255, places=2)

    def test_missing_folder_is_readable(self):
        with self.assertRaisesRegex(ValueError, "no existe"):
            m.AIHubDatasetSource().load(m.FOLDER, "", str(_ROOT / "nada"), 0, False)


class StageTests(unittest.TestCase):
    def test_cutout_off_forwards_and_on_multiplies(self):
        rgb, alpha = subject()
        out = m.AIHubDatasetCutout().cut(rgb, alpha, False)
        self.assertIs(out[0], rgb)
        fg = torch.zeros_like(alpha)
        fg[:, :, :20] = 1
        _, result = m.AIHubDatasetCutout().cut(rgb, torch.ones_like(alpha), True, fg)
        self.assertEqual(float(result.sum()), 20 * 20)
        with self.assertRaisesRegex(ValueError, "BiRefNet"):
            m.AIHubDatasetCutout().cut(rgb, alpha, True)

    def test_fit_exact_size_and_subject_crop(self):
        rgb, alpha = subject()
        out, op = m.AIHubDatasetFit().fit(rgb, alpha, True, 64, 96, "Contener", 10, True)
        self.assertEqual(tuple(out.shape), (1, 96, 64, 3))
        self.assertEqual(tuple(op.shape), (1, 96, 64))
        self.assertEqual(float(op[0, 0].max()), 0)
        columns = op[0].amax(dim=0).nonzero().flatten()
        self.assertGreaterEqual(int(columns.min()), 6)
        self.assertLessEqual(int(columns.max()), 64 - 6)

    def test_fit_cover_fills_canvas(self):
        rgb = torch.rand(1, 20, 40, 3)
        _, op = m.AIHubDatasetFit().fit(rgb, torch.ones(1, 20, 40), True, 32, 32, "Cubrir y recortar", 0, False)
        self.assertEqual(float(op.min()), 1)

    def test_fit_off_forwards(self):
        rgb, alpha = subject()
        self.assertIs(m.AIHubDatasetFit().fit(rgb, alpha, False, 64, 96, "Contener", 0, True)[0], rgb)


class PromptTests(unittest.TestCase):
    TEXT = "# nota\n\nplaya al amanecer\n  bosque nevado  \ncalle lluviosa\n"

    def test_parse_skips_comments_and_blanks(self):
        self.assertEqual(m.AIHubDatasetPromptList.parse(self.TEXT), ["playa al amanecer", "bosque nevado", "calle lluviosa"])

    def test_order_and_random_are_deterministic(self):
        node = m.AIHubDatasetPromptList()
        ordered = [node.pick(self.TEXT, "", "En orden", s, "", "")[0] for s in range(4)]
        self.assertEqual(ordered, ["playa al amanecer", "bosque nevado", "calle lluviosa", "playa al amanecer"])
        self.assertEqual(node.pick(self.TEXT, "", "Aleatorio", 7, "", ""), node.pick(self.TEXT, "", "Aleatorio", 7, "", ""))
        seen = {node.pick(self.TEXT, "", "Aleatorio", s, "", "")[0] for s in range(40)}
        self.assertEqual(len(seen), 3)

    def test_prefix_suffix_and_file(self):
        file = _ROOT / "p.txt"
        file.write_text("solo uno\n", encoding="utf-8")
        text, _ = m.AIHubDatasetPromptList().pick("ignorado", str(file), "Aleatorio", 1, "empty,", "no people")
        self.assertEqual(text, "empty, solo uno no people")
        with self.assertRaisesRegex(ValueError, "al menos un prompt"):
            m.AIHubDatasetPromptList().pick("# nada", "", "Aleatorio", 0, "", "")


class BackgroundTests(unittest.TestCase):
    def test_size_snaps_and_caps(self):
        node = m.AIHubDatasetBackgroundSize()
        self.assertEqual(node.size(torch.zeros(1, 1248, 832, 3), 16, 1536), (832, 1248))
        self.assertEqual(node.size(torch.zeros(1, 3000, 2000, 3), 16, 1536), (1024, 1536))

    def test_composite_replaces_only_transparent_area(self):
        rgb = torch.full((1, 16, 16, 3), 0.2)
        alpha = torch.zeros(1, 16, 16)
        alpha[:, 4:12, 4:12] = 1
        back = torch.full((1, 8, 8, 3), 0.9)
        out, op, note = m.AIHubDatasetBackground().composite(rgb, alpha, True, 0, 0, back, "playa")
        self.assertEqual(note, "playa")
        self.assertAlmostEqual(float(out[0, 8, 8, 0]), 0.2, places=3)
        self.assertAlmostEqual(float(out[0, 0, 0, 0]), 0.9, places=3)
        self.assertEqual(float(op.min()), 1)
        same = m.AIHubDatasetBackground().composite(rgb, alpha, False, 0, 0)
        self.assertIs(same[0], rgb)
        with self.assertRaisesRegex(ValueError, "fondo"):
            m.AIHubDatasetBackground().composite(rgb, alpha, True, 0, 0)


class SaveTests(unittest.TestCase):
    def test_flatten_transparent_and_numbering(self):
        rgb = torch.zeros(1, 4, 4, 3)
        alpha = torch.zeros(1, 4, 4)
        node = m.AIHubDatasetSave()
        node.save(rgb, alpha, "uno", "datasets/x", "#FF0000", "Sobrescribir", "prompt de prueba")
        with Image.open(_ROOT / "output/datasets/x/uno.png") as saved:
            self.assertEqual(saved.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(saved.text["aihub_fondo"], "prompt de prueba")
        node.save(rgb, alpha, "uno", "datasets/x", "transparente", "Numerar")
        with Image.open(_ROOT / "output/datasets/x/uno_2.png") as saved:
            self.assertEqual(saved.mode, "RGBA")
            self.assertEqual(saved.getpixel((0, 0))[3], 0)

    def test_rejects_escape_and_bad_color(self):
        rgb, alpha = torch.zeros(1, 4, 4, 3), torch.ones(1, 4, 4)
        with self.assertRaisesRegex(ValueError, "relativa"):
            m.AIHubDatasetSave().save(rgb, alpha, "a", "../fuera", "#FFFFFF", "Sobrescribir")
        with self.assertRaisesRegex(ValueError, "#RRGGBB"):
            m.AIHubDatasetSave().save(rgb, alpha, "a", "x", "rojo", "Sobrescribir")


if __name__ == "__main__":
    unittest.main()
