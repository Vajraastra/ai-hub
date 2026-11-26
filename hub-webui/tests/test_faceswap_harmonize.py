"""Armonización de color de Face Swap: sin GPU, imágenes sintéticas."""
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps"))
from faceswap.core import harmonize as h  # noqa: E402


def _case():
    s = 256
    yy, xx = np.mgrid[:s, :s]
    face = ((xx - 128) / 50) ** 2 + ((yy - 128) / 65) ** 2 < 1
    scene = np.full((s, s, 3), (90, 70, 60), np.uint8)
    scene[face] = (224, 172, 140)
    swapped = scene.copy()
    swapped[face] = (175, 150, 150)
    mask = np.asarray(Image.fromarray(face.astype(np.uint8) * 255)
                      .filter(ImageFilter.GaussianBlur(5)), np.float32) / 255
    return scene, swapped, mask, face


class HarmonizeTest(unittest.TestCase):
    def test_strength_zero_is_identity(self):
        scene, swapped, mask, _ = _case()
        self.assertTrue(np.array_equal(h.harmonize(scene, swapped, mask, 0), swapped))

    def test_face_moves_toward_scene_and_outside_untouched(self):
        scene, swapped, mask, face = _case()
        out = h.harmonize(scene, swapped, mask, 0.8)
        before = np.abs(swapped[face].mean(0) - scene[face].mean(0)).sum()
        after = np.abs(out[face].mean(0) - scene[face].mean(0)).sum()
        self.assertLess(after, before * 0.4)
        self.assertTrue(np.array_equal(out[mask == 0], swapped[mask == 0]))

    def test_luma_mode_keeps_chroma_closer_to_swap(self):
        scene, swapped, mask, face = _case()
        luma = h.harmonize(scene, swapped, mask, 1, "luma")
        full = h.harmonize(scene, swapped, mask, 1, "color")
        self.assertGreater(np.abs(luma[face].mean(0) - scene[face].mean(0)).sum(),
                           np.abs(full[face].mean(0) - scene[face].mean(0)).sum())

    def test_mask_derived_when_missing(self):
        scene, swapped, _, face = _case()
        out = h.harmonize(scene, swapped, None, 0.8)
        self.assertLess(np.abs(out[face].mean(0) - scene[face].mean(0)).sum(),
                        np.abs(swapped[face].mean(0) - scene[face].mean(0)).sum())


if __name__ == "__main__":
    unittest.main()
