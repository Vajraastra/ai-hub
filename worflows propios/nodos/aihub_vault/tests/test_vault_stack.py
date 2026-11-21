"""CPU-only contract/security checks; no ComfyUI, torch, network or GPU imports."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

_SOURCE = Path(__file__).resolve().parents[1] / "vault_stack.py"
_SPEC = importlib.util.spec_from_file_location("vault_stack_under_test", _SOURCE)
vault = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vault)
HASH_A = hashlib.sha256(b"aaaa").hexdigest()
HASH_B = hashlib.sha256(b"bbbb").hexdigest()


def serialized(rows):
    return json.dumps({"version": 1, "loras": rows})


class FakeFolders:
    def __init__(self, root, files):
        self.root = str(root)
        self.files = files

    def get_folder_paths(self, category):
        assert category == "loras"
        return [self.root]

    def get_filename_list(self, category):
        assert category == "loras"
        return list(self.files)

    def get_full_path_or_raise(self, category, name):
        return self.files[name]


class Model:
    def __init__(self, patches=None):
        self.patches = patches or {}


class FakeTensor:
    def __init__(self, size):
        self.size = size

    def numel(self):
        return self.size

    def element_size(self):
        return 1


class ValidationTests(unittest.TestCase):
    def test_zero_false_and_order_are_preserved(self):
        result = vault.parse_stack(serialized([
            {"backend_file": "Anima/style/a.safetensors", "enabled": False, "strength_model": 0, "strength_clip": 0},
            {"hash": HASH_A, "backend_file": "Anima/b.safetensors", "strength_model": -0.5,
             "thumbnail_url": "/preview", "base_model": "Anima", "triggers": "tag"},
        ]))
        self.assertFalse(result[0]["enabled"])
        self.assertEqual(result[0]["strength_model"], 0)
        self.assertEqual(result[0]["strength_clip"], 0)
        self.assertEqual(result[1]["strength_model"], -0.5)
        self.assertEqual(result[1]["strength_clip"], -0.5)

    def test_invalid_types_weights_and_schema_fail(self):
        bad_rows = [
            {"backend_file": "a", "enabled": 1},
            {"backend_file": "a", "strength_model": True},
            {"backend_file": "a", "strength_model": "0.5"},
            {"backend_file": "a", "strength_model": float("nan")},
            {"backend_file": "a", "strength_clip": float("inf")},
            {"backend_file": "a", "strength_model": 20.1},
            {"backend_file": "a", "hash": "https://example.com/weights"},
            {"backend_file": None},
        ]
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(vault.VaultError):
                vault.parse_stack(serialized([row]))
        for text in ('{"version":true,"loras":[]}', '{"version":2,"loras":[]}',
                     '{"version":1,"loras":{},"loras":[]}', 'null', '[1]'):
            with self.subTest(text=text), self.assertRaises(vault.VaultError):
                vault.parse_stack(text)

    def test_absolute_traversal_and_ads_paths_fail(self):
        for path in ("../a.safetensors", "C:/models/a.safetensors", "//server/share/a", "/tmp/a",
                     "folder/../a", "folder/./a", "a.safetensors:payload", "folder//a", "a\x00.pt"):
            with self.subTest(path=path), self.assertRaises(vault.VaultError):
                vault.parse_stack(serialized([{"backend_file": path}]))

    def test_empty_and_legacy_list_work_but_limits_fail(self):
        self.assertEqual(vault.parse_stack("[]"), [])
        self.assertEqual(vault.parse_stack(serialized([])), [])
        with self.assertRaises(vault.VaultError):
            vault.parse_stack(serialized([{"backend_file": "a"}] * 33))
        with self.assertRaises(vault.VaultError):
            vault.parse_stack(" " * (vault.MAX_JSON_BYTES + 1))

    def test_bridge_url_cannot_redirect_to_another_host(self):
        self.assertEqual(vault._hub_url("/models/" + HASH_A), vault.HUB_API + "/models/" + HASH_A)
        for path in ("https://example.com", "//example.com", "/models/../../secret", "/models/" + HASH_A + "?url=x"):
            with self.subTest(path=path), self.assertRaises(vault.VaultError):
                vault._hub_url(path)
        self.assertIsNone(vault._NoRedirect().redirect_request(None, None, 302, "", {}, "http://example.com"))


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="vault-test-")
        self.root = Path(self.temporary.name) / "loras"
        self.root.mkdir()
        self.a = self.root / "first" / "same.safetensors"
        self.b = self.root / "second" / "same.safetensors"
        self.a.parent.mkdir()
        self.b.parent.mkdir()
        self.a.write_bytes(b"aaaa")
        self.b.write_bytes(b"bbbb")
        self.folders = FakeFolders(self.root, {"first\\same.safetensors": str(self.a), "second\\same.safetensors": str(self.b)})
        self.index = vault.LoraIndex(self.folders)

    def tearDown(self):
        self.temporary.cleanup()

    def test_full_physical_path_selects_duplicate_basename_correctly(self):
        record = {"hash": HASH_A, "model_type": "LoRA", "file_path": str(self.b)}
        exact, physical = self.index.from_metadata(record)
        self.assertEqual(exact, "second\\same.safetensors")
        self.assertEqual(physical, vault._normal_path(self.b))
        with self.assertRaises(vault.MissingLoraError):
            self.index.resolve("same.safetensors")

    def test_no_hub_lookup_for_valid_saved_path(self):
        row = vault.parse_stack(serialized([{"hash": HASH_A, "backend_file": "first/same.safetensors"}]))[0]
        lookup = Mock(side_effect=AssertionError("Hub must not be queried"))
        self.assertEqual(vault.resolve_row(row, self.index, lookup)[0], "first\\same.safetensors")
        lookup.assert_not_called()

    def test_missing_saved_path_can_follow_hash_to_moved_file(self):
        lookup = Mock(return_value={"hash": HASH_B, "model_type": "lora", "file_path": str(self.b)})
        for saved_file in ("old/path.safetensors", ""):
            with self.subTest(saved_file=saved_file):
                row = vault.parse_stack(serialized([{"hash": HASH_B, "backend_file": saved_file}]))[0]
                self.assertEqual(vault.resolve_row(row, self.index, lookup)[0], "second\\same.safetensors")
                lookup.assert_called_once_with(HASH_B)
                lookup.reset_mock()

    def test_replacement_at_saved_path_is_rejected_even_after_initial_verification(self):
        data = serialized([{"hash": HASH_A, "backend_file": "first/same.safetensors"}])
        with patch.object(vault, "_folders", return_value=self.folders), \
                patch.object(vault, "_load_native") as loader, \
                patch.object(vault, "_sync_metadata", side_effect=AssertionError("no network")):
            vault.AIHubVaultLoraStack.IS_CHANGED(data)
            original = self.a.stat()
            replacement = self.a.with_suffix(".new")
            replacement.write_bytes(b"bbbb")
            os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
            replacement.replace(self.a)
            with self.assertRaisesRegex(vault.VaultError, "SHA-256 guardado"):
                vault.AIHubVaultLoraStack().apply_stack(Model(), data)
            loader.assert_not_called()

    def test_wrong_bytes_at_moved_path_are_rejected(self):
        row = vault.parse_stack(serialized([{"hash": HASH_A}]))[0]
        lookup = Mock(return_value={"hash": HASH_A, "model_type": "lora", "file_path": str(self.b)})
        with self.assertRaisesRegex(vault.VaultError, "SHA-256 guardado"):
            vault.resolve_row(row, self.index, lookup)

    def test_loader_rejects_race_after_resolving_verified_file(self):
        verified = vault.file_fingerprint(self.a)
        self.a.write_bytes(b"concurrent copy still in progress")
        loader = Mock()
        with self.assertRaisesRegex(vault.VaultError, "cambio|cambi. antes"):
            vault.LoraCache().get(self.a, loader, verified_fingerprint=verified)
        loader.assert_not_called()

    def test_escaping_configured_roots_and_non_lora_fail(self):
        outside = Path(self.temporary.name) / "outside.safetensors"
        outside.write_bytes(b"secret")
        index = vault.LoraIndex(FakeFolders(self.root, {"escaped.safetensors": str(outside)}))
        with self.assertRaises(vault.VaultError):
            index.resolve("escaped.safetensors")
        with self.assertRaises(vault.VaultError):
            self.index.from_metadata({"model_type": "checkpoint", "file_path": str(self.a)})
        with self.assertRaises(vault.MissingLoraError):
            self.index.from_metadata({"model_type": "lora", "file_path": str(outside)})

    def test_cache_is_bounded_and_invalidates_replaced_file(self):
        loader = Mock(side_effect=lambda path: ({"tensor": FakeTensor(6)}, None))
        cache = vault.LoraCache(max_entries=2, max_bytes=10)
        first = cache.get(self.a, loader)
        self.assertIs(cache.get(self.a, loader), first)
        self.assertEqual(loader.call_count, 1)
        cache.get(self.b, loader)
        self.assertEqual(len(cache.entries), 1)
        self.assertLessEqual(cache.bytes, 10)
        self.a.write_bytes(b"new longer contents")
        cache.get(self.a, loader)
        self.assertEqual(loader.call_count, 3)
        self.assertEqual(len(cache.entries), 1)

    def test_disabled_and_zero_rows_do_not_resolve_or_load(self):
        data = serialized([
            {"backend_file": "not-here.safetensors", "enabled": False},
            {"backend_file": "also-missing.safetensors", "strength_model": 0, "strength_clip": 0},
        ])
        model = Model()
        with patch.object(vault, "LoraIndex", side_effect=AssertionError("must skip")):
            self.assertEqual(vault.AIHubVaultLoraStack().apply_stack(model, data), (model, None))

    def test_loader_keeps_order_and_offline_execution(self):
        data = serialized([
            {"hash": HASH_B, "backend_file": "second/same.safetensors", "strength_model": 0.2, "strength_clip": 0},
            {"backend_file": "first/same.safetensors", "strength_model": -0.4, "strength_clip": 0},
        ])
        calls = []
        def apply(model, clip, weights, model_weight, clip_weight, metadata):
            calls.append((weights, model_weight, clip_weight))
            return Model({"weight": [*model.patches.get("weight", []), (weights, model_weight)]}), clip
        with patch.object(vault, "_folders", return_value=self.folders), \
                patch.object(vault, "_sync_metadata", side_effect=AssertionError("no network")), \
                patch.object(vault, "_CACHE", vault.LoraCache()), \
                patch.object(vault, "_load_native", side_effect=lambda path: (Path(path).read_bytes(), {"source": path})), \
                patch.object(vault, "_apply_native", side_effect=apply):
            original = Model()
            result, clip = vault.AIHubVaultLoraStack().apply_stack(original, data)
        self.assertEqual(calls, [(b"bbbb", 0.2, 0), (b"aaaa", -0.4, 0)])
        self.assertEqual(original.patches, {})
        self.assertEqual(len(result.patches["weight"]), 2)
        self.assertIsNone(clip)

    def test_incompatible_lora_and_disconnected_clip_are_explicit_errors(self):
        data = serialized([{"backend_file": "first/same.safetensors", "strength_clip": 0}])
        with patch.object(vault, "_folders", return_value=self.folders), \
                patch.object(vault, "_CACHE", vault.LoraCache()), \
                patch.object(vault, "_load_native", return_value=({}, None)), \
                patch.object(vault, "_apply_native", side_effect=lambda model, clip, *args: (Model(), clip)):
            with self.assertRaisesRegex(vault.VaultError, "ningún tensor"):
                vault.AIHubVaultLoraStack().apply_stack(Model(), data)
        data = serialized([{"backend_file": "first/same.safetensors", "strength_model": 0, "strength_clip": 1}])
        with self.assertRaisesRegex(vault.VaultError, "conecta el encoder"):
            vault.AIHubVaultLoraStack().apply_stack(Model(), data)

    def test_workflow_cache_key_changes_with_file_stat_and_weights(self):
        data = serialized([{"backend_file": "first/same.safetensors", "strength_clip": 0}])
        with patch.object(vault, "_folders", return_value=self.folders):
            before = vault.AIHubVaultLoraStack.IS_CHANGED(data)
            self.a.write_bytes(b"replacement weights")
            after = vault.AIHubVaultLoraStack.IS_CHANGED(data)
        self.assertNotEqual(before, after)


    def test_clip_only_file_mutation_invalidates_cache_with_unresolved_links(self):
        data = serialized([{"backend_file": "first/same.safetensors", "strength_model": 0, "strength_clip": 0.7}])
        with patch.object(vault, "_folders", return_value=self.folders):
            before = vault.AIHubVaultLoraStack.IS_CHANGED(data, model=None, clip=None)
            self.a.write_bytes(b"replacement clip-only weights")
            after = vault.AIHubVaultLoraStack.IS_CHANGED(data, model=None, clip=None)
        self.assertNotEqual(before, after)

if __name__ == "__main__":
    unittest.main()
