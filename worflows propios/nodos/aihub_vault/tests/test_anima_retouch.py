"""Regression checks for preventing an accidental full-frame retouch."""

import importlib.util
from pathlib import Path
import unittest

import torch


_SPEC = importlib.util.spec_from_file_location(
    "anima_retouch_under_test", Path(__file__).resolve().parents[1] / "anima_retouch.py"
)
module = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(module)


class RetouchMaskTests(unittest.TestCase):
    def setUp(self):
        self.guard = module.AIHubAnimaRetouchMask()
        self.original = torch.zeros((1, 40, 48))
        self.original[:, 12:16, 20:24] = 1
        self.crop_info = {"mask": self.original, "x": 16, "y": 8, "w": 16, "h": 16}
        self.crop_mask = self.original[:, 8:24, 16:32].clone()

    def test_returns_the_same_mask(self):
        validated, = self.guard.validate(self.crop_mask, self.crop_info)
        self.assertIs(validated, self.crop_mask)

    def test_empty_mask_rejects_before_sampling(self):
        with self.assertRaisesRegex(ValueError, "pinta una zona"):
            self.guard.validate(torch.zeros_like(self.crop_mask), self.crop_info)

    def test_stitch_must_have_its_own_localized_mask(self):
        self.original.zero_()
        with self.assertRaisesRegex(ValueError, "pinta una zona"):
            self.guard.validate(self.crop_mask, self.crop_info)

        self.original[:, 8:24, 16:32] = 1
        with self.assertRaisesRegex(ValueError, "todo el recorte"):
            self.guard.validate(self.crop_mask, self.crop_info)

    def test_rejects_malformed_or_nonfinite_inputs(self):
        with self.assertRaisesRegex(ValueError, "mismo editor"):
            self.guard.validate(self.crop_mask, {})
        self.crop_mask[0, 0, 0] = float("nan")
        with self.assertRaisesRegex(ValueError, "inválida"):
            self.guard.validate(self.crop_mask, self.crop_info)


if __name__ == "__main__":
    unittest.main()
