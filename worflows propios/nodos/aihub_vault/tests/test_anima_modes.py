"""Pure CPU checks for Anima route selection, including image-free classic mode."""
import importlib.util
import math
from pathlib import Path
import unittest

_SPEC = importlib.util.spec_from_file_location("anima_modes_under_test", Path(__file__).resolve().parents[1] / "anima_modes.py")
modes = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(modes)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.node = modes.AIHubAnimaMode()
        self.base = object()
        self.reference = object()
        self.image_latent = {"samples": object()}
        self.reference_latent = {"samples": object()}
        self.classic_latent = {"samples": object()}

    def test_classic_only_requests_its_empty_latent(self):
        self.assertEqual(self.node.check_lazy_status(self.base, "txt2img", 0.3), ["txt2img_latent"])
        self.assertEqual(self.node.check_lazy_status(self.base, "txt2img", 0.3, txt2img_latent=self.classic_latent), [])

    def test_classic_executes_without_reference_model_or_either_image_latent(self):
        result = self.node.select(self.base, "txt2img", 0.3, txt2img_latent=self.classic_latent)
        self.assertIs(result[0], self.base)
        self.assertIs(result[1], self.classic_latent)
        self.assertEqual(result[2], 1.0)

    def test_classic_never_selects_the_reference_model_even_if_it_is_supplied(self):
        result = self.node.select(self.base, "txt2img", 0.47, model_reference=self.reference,
                 latent_img2img=self.image_latent, latent_reference=self.reference_latent,
                 txt2img_latent=self.classic_latent)
        self.assertEqual(result, (self.base, self.classic_latent, 1.0))

    def test_classic_missing_latent_fails_with_its_input_name(self):
        with self.assertRaisesRegex(ValueError, "txt2img_latent"):
            self.node.select(self.base, "txt2img", 0.3)

    def test_img2img_still_only_requests_its_image_latent(self):
        self.assertEqual(self.node.check_lazy_status(self.base, "img2img", 0.3), ["latent_img2img"])
        self.assertEqual(self.node.check_lazy_status(self.base, "img2img", 0.3, latent_img2img=self.image_latent), [])

    def test_snapref_still_only_requests_reference_model_and_noise_latent(self):
        self.assertEqual(self.node.check_lazy_status(self.base, "SnapRef", 0.3), ["model_reference", "latent_reference"])
        self.assertEqual(self.node.check_lazy_status(self.base, "SnapRef", 0.3, model_reference=self.reference), ["latent_reference"])
        self.assertEqual(self.node.check_lazy_status(self.base, "SnapRef", 0.3,
                         model_reference=self.reference, latent_reference=self.reference_latent), [])

    def test_img2img_preserves_its_controlled_denoise_and_latent(self):
        for value in (0.3, 0.0, 0.47, 1.0):
            with self.subTest(value=value):
                result = self.node.select(self.base, "img2img", value,
                         model_reference=self.reference, latent_img2img=self.image_latent,
                         latent_reference=self.reference_latent, txt2img_latent=self.classic_latent)
                self.assertEqual(result, (self.base, self.image_latent, value))

    def test_snapref_preserves_reference_model_and_always_one(self):
        for value in (0.3, 0.0, 0.47, 1.0):
            with self.subTest(value=value):
                result = self.node.select(self.base, "SnapRef", value,
                         model_reference=self.reference, latent_img2img=self.image_latent,
                         latent_reference=self.reference_latent, txt2img_latent=self.classic_latent)
                self.assertEqual(result, (self.reference, self.reference_latent, 1.0))

    def test_legacy_combined_route_keeps_original_behavior(self):
        self.assertEqual(self.node.check_lazy_status(self.base, "img2img + SnapRef", 0.3), ["model_reference", "latent_img2img"])
        self.assertEqual(self.node.select(self.base, "img2img + SnapRef", 0.3,
                         model_reference=self.reference, latent_img2img=self.image_latent),
                         (self.reference, self.image_latent, 0.3))

    def test_previous_positional_call_contract_stays_compatible(self):
        self.assertEqual(self.node.select(self.base, "SnapRef", 0.3, self.reference, None, self.reference_latent),
                         (self.reference, self.reference_latent, 1.0))

    def test_missing_selected_inputs_still_fail_clearly(self):
        with self.assertRaisesRegex(ValueError, "latent"):
            self.node.select(self.base, "img2img", 0.3)
        with self.assertRaisesRegex(ValueError, "modelo"):
            self.node.select(self.base, "SnapRef", 0.3, latent_reference=self.reference_latent)

    def test_invalid_mode_and_nonfinite_denoise_still_fail(self):
        with self.assertRaisesRegex(ValueError, "Modo Anima"):
            self.node.check_lazy_status(self.base, "invalid", 0.3)
        for value in (True, "0.3", math.nan, math.inf, -0.01, 1.01):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.node.select(self.base, "img2img", value, latent_img2img=self.image_latent)

    def test_schema_adds_only_the_last_lazy_input_and_keeps_outputs(self):
        schema = self.node.INPUT_TYPES()
        self.assertEqual(list(schema["optional"]), ["model_reference", "latent_img2img", "latent_reference", "txt2img_latent"])
        self.assertEqual(schema["optional"]["txt2img_latent"], ("LATENT", {"lazy": True}))
        self.assertEqual(self.node.RETURN_TYPES, ("MODEL", "LATENT", "FLOAT"))
        self.assertEqual(schema["required"]["denoise_img2img"][1]["default"], 0.3)
        self.assertEqual(schema["required"]["mode"][1]["default"], "txt2img")
        self.assertEqual(schema["required"]["mode"][0], ["txt2img", "img2img", "SnapRef", "img2img + SnapRef"])


class OptionalModuleTests(unittest.TestCase):
    def test_default_without_pose(self):
        node = modes.AIHubAnimaOptions()
        inputs = node.INPUT_TYPES()["required"]
        self.assertEqual(inputs["pose"][1]["default"], False)
        self.assertEqual(inputs["task"][1]["default"], "generate")
        self.assertEqual(node.options(False, "generate"), (False,))

    def test_pose_switch_only_enabled_during_generation(self):
        node = modes.AIHubAnimaOptions()
        self.assertEqual(node.options(True, "generate"), (True,))
        self.assertEqual(node.options(True, "retouch"), (False,))
        self.assertEqual(node.options(False, "retouch"), (False,))


class PoseRoutingTests(unittest.TestCase):
    def setUp(self):
        self.node = modes.AIHubAnimaPose()
        self.base_model = object()
        self.pose_model = object()
        self.prefix = "propios/anima-modular/personaje"

    def test_pose_off_skips_lazy_model_and_marks_output(self):
        self.assertEqual(self.node.check_lazy_status(self.base_model, False, self.prefix), [])
        self.assertEqual(self.node.select(self.base_model, False, self.prefix, self.pose_model),
                         (self.base_model, self.prefix + "-sin-pose"))

    def test_pose_on_requests_and_selects_patched_model(self):
        self.assertEqual(self.node.check_lazy_status(self.base_model, True, self.prefix, None), ["model_with_pose"])
        self.assertEqual(self.node.check_lazy_status(self.base_model, True, self.prefix, self.pose_model), [])
        self.assertEqual(self.node.select(self.base_model, True, self.prefix, self.pose_model),
                         (self.pose_model, self.prefix + "-con-pose"))

    def test_pose_on_with_missing_model_fails_with_guidance(self):
        self.assertEqual(self.node.check_lazy_status(self.base_model, True, self.prefix), [])
        with self.assertRaisesRegex(ValueError, "Pose activa.*Carga la guía PNG"):
            self.node.select(self.base_model, True, self.prefix)

    def test_schema_keeps_the_switch_ports_and_adds_a_filename_prefix(self):
        inputs = self.node.INPUT_TYPES()
        self.assertEqual(list(inputs["required"]), ["pose", "model_base", "filename_prefix"])
        self.assertTrue(inputs["required"]["pose"][1]["forceInput"])
        self.assertEqual(inputs["required"]["filename_prefix"][1]["default"], self.prefix)
        self.assertEqual(inputs["optional"]["model_with_pose"], ("MODEL", {"lazy": True}))
        self.assertEqual(self.node.RETURN_TYPES, ("MODEL", "STRING"))


if __name__ == "__main__":
    unittest.main()
