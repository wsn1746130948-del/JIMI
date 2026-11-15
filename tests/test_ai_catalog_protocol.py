# 测试阅读说明：本文件覆盖“AI目录格式、版本与合法字段”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Multi-model publication and selection checks; synthetic credentials only."""

import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jimi_ai as ai


def profile(identifier="first", name="日常问答", **overrides):
    return {"id": identifier, "name": name, "provider": "deepseek",
            "base_url": "https://api.deepseek.com", "model": "deepseek-flash",
            "api_key": "sk-offline-catalog-fixture-" + identifier, "web_search": True,
            **overrides}


def catalog():
    return {"schema": 2, "revision": "catalog-fixture-one",
            "profiles": [profile(), profile("second", "深度思考", model="deepseek-v4-pro")],
            "default_id": "second"}


class CatalogProtocolTests(unittest.TestCase):
    def test_single_profile_release_retains_existing_shape_and_selection(self):
        original = {"schema": 1, "revision": "old-fixture", "profile": profile()}
        self.assertEqual(ai.validate_release(original), original)
        self.assertEqual(ai.release_profiles(original), [original["profile"]])
        self.assertEqual(ai.select_profile(original, "removed-id"), original["profile"])

    def test_multiple_keys_for_one_provider_keep_custom_names_and_order(self):
        document = catalog()
        normalized = ai.validate_release(document)
        self.assertEqual(normalized, document)
        self.assertEqual([item["name"] for item in ai.release_profiles(normalized)], ["日常问答", "深度思考"])
        self.assertNotEqual(normalized["profiles"][0]["api_key"], normalized["profiles"][1]["api_key"])
        self.assertEqual(ai.select_profile(normalized, "first"), normalized["profiles"][0])
        self.assertEqual(ai.select_profile(normalized), normalized["profiles"][1])

    def test_same_key_can_expose_different_named_models_with_unique_ids(self):
        document = catalog()
        document["profiles"][1]["api_key"] = document["profiles"][0]["api_key"]
        self.assertEqual(len(ai.validate_release(document)["profiles"]), 2)
        self.assertEqual(ai.select_profile(document, "second")["model"], "deepseek-v4-pro")

    def test_empty_catalog_means_no_published_service(self):
        empty = {"schema": 2, "revision": "all-disabled", "profiles": [], "default_id": ""}
        self.assertEqual(ai.validate_release(empty), empty)
        self.assertEqual(ai.release_profiles(empty), [])
        self.assertIsNone(ai.select_profile(empty, "previously-selected"))
        self.assertEqual(ai.release_profiles(None), [])
        self.assertIsNone(ai.select_profile(None))

    def test_removed_selection_falls_back_to_published_default(self):
        document = catalog()
        self.assertEqual(ai.select_profile(document, "removed-id")["id"], "second")
        document["profiles"] = [document["profiles"][0]]
        document["default_id"] = "first"
        self.assertEqual(ai.select_profile(document, "second")["id"], "first")

    def test_outputs_cannot_mutate_input_or_later_choices(self):
        document = catalog()
        original = copy.deepcopy(document)
        normalized = ai.validate_release(document)
        normalized["profiles"][0]["api_key"] = "modified-fixture"
        models = ai.release_profiles(document)
        models[1]["name"] = "修改后的名称"
        models.pop(0)
        chosen = ai.select_profile(document)
        chosen["model"] = "modified-model"
        self.assertEqual(document, original)
        self.assertEqual(ai.release_profiles(document), original["profiles"])
        self.assertEqual(ai.select_profile(document)["model"], "deepseek-v4-pro")

    def test_invalid_profile_lists_and_duplicate_ids_are_rejected(self):
        for value in (None, {}, (), "profiles", [profile(), profile()]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ai.validate_release({**catalog(), "profiles": value})
        too_many = [profile(str(index)) for index in range(33)]
        with self.assertRaises(ValueError):
            ai.validate_release({**catalog(), "profiles": too_many, "default_id": "0"})
        duplicate_after_normalization = [profile("first"), profile(" first ")]
        with self.assertRaises(ValueError):
            ai.validate_release({**catalog(), "profiles": duplicate_after_normalization, "default_id": "first"})

    def test_defaults_must_name_enabled_models_or_be_empty_for_empty_catalog(self):
        for value in (None, False, 1, [], {}, "", "missing"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ai.validate_release({**catalog(), "default_id": value})
        for value in (None, False, 0, [], {}, "first", " "):
            with self.subTest(empty_default=value), self.assertRaises(ValueError):
                ai.validate_release({"schema": 2, "revision": "empty", "profiles": [], "default_id": value})

    def test_whole_catalog_size_matches_local_sealing_limit(self):
        small = {"schema": 2, "revision": "large-fixture",
                 "profiles": [profile(str(index), api_key="x" * 16384) for index in range(7)], "default_id": "0"}
        normalized = ai.validate_release(small)
        key = b"catalog-test-encryption-key-00000"
        self.assertEqual(ai.unseal_document(ai.seal_document(normalized, key), key), normalized)
        too_large = copy.deepcopy(small)
        too_large["profiles"].append(profile("eighth", api_key="x" * 16384))
        with self.assertRaisesRegex(ValueError, "配置过大"):
            ai.validate_release(too_large)


if __name__ == "__main__":
    unittest.main()
