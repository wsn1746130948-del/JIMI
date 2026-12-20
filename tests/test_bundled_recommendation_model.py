"""Exercise the real mobile recommendation assets before installation and after a hot update."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import jimi_personalization_model as model
import jimi_update_boot


class BundledModelTests(unittest.TestCase):
    def test_real_portrait_changes_with_usage_weights_for_the_same_installed_interests(self):
        subjects = ("古典音乐和钢琴演奏", "沙盒游戏和开放世界建造")
        anchors = {"music": "交响曲、钢琴奏鸣曲和室内乐演出",
                   "games": "沙盒生存游戏中的建造、探索和冒险", "food": "在家做饭和烹饪食谱"}
        with tempfile.TemporaryDirectory() as temporary, patch("socket.create_connection",
                side_effect=AssertionError("portrait attempted network access")):
            root = Path(temporary)
            music = model.portrait_affinities(root, tuple(zip(subjects, (7, 1))), anchors)
            games = model.portrait_affinities(root, tuple(zip(subjects, (1, 7))), anchors)
            self.assertEqual(set(music), set(anchors))
            self.assertEqual(set(games), set(anchors))
            self.assertGreater(music["music"], music["games"] + .1)
            self.assertGreater(games["games"], games["music"] + .1)
            self.assertGreater(min(music["music"], games["games"]), max(music["food"], games["food"]))
            self.assertEqual(list(root.iterdir()), [])

    def test_invalid_or_unavailable_portrait_evidence_never_yields_an_affinity(self):
        anchors = {"food": "菜谱"}
        invalid = [("摇滚乐", float("nan")), ("足球", float("inf")), ("摇滚乐", 10**512),
                   ("篮球", -1), ("篮球", True), ("", 1), ("\U0010ffff", 1), (), None, (None, 2)]
        self.assertEqual(model.portrait_affinities(None, invalid, anchors), {})
        self.assertEqual(model.portrait_affinities(None, [("家常菜", 2)], {}), {})
        with patch.object(model, "_model_directory", return_value=None):
            self.assertEqual(model.portrait_affinities(None, [("家常菜", 2)], anchors), {})

    def test_fresh_install_ranks_chinese_offline_without_writing_private_storage(self):
        with tempfile.TemporaryDirectory() as temporary, patch("socket.create_connection",
                side_effect=AssertionError("model attempted network access")):
            private = Path(temporary)
            self.assertTrue(model.model_ready(private))
            scores = model.score_texts(private, "钢琴音乐和钢琴演奏", ["练习钢琴", "种植土豆"])
            self.assertGreater(scores["练习钢琴"], scores["种植土豆"])
            candidates = [f"钢琴曲目 {i}" for i in range(24)] + ["番剧配乐", "游戏攻略"]
            scores = model.score_texts(private, "番剧的音乐", candidates)
            self.assertEqual(set(scores), set(candidates))
            self.assertGreater(scores["番剧配乐"], scores["游戏攻略"])
            self.assertEqual(list(private.iterdir()), [])

    def test_partial_or_damaged_hot_overlay_uses_one_intact_bundled_model(self):
        bundled = Path(jimi_update_boot.__file__).resolve().parent / "assets" / model.MODEL_ASSET_DIR
        with tempfile.TemporaryDirectory() as temporary:
            private = Path(temporary) / "private"
            assets = Path(temporary) / "hot" / "assets"
            override = assets / model.MODEL_ASSET_DIR
            override.mkdir(parents=True)
            shutil.copyfile(bundled / "tokenizer.json", override / "tokenizer.json")
            with patch.object(jimi_update_boot, "_ACTIVE_ASSETS", assets):
                self.assertEqual(model._model_directory(private, verify=True), bundled)
                shutil.copyfile(bundled / "model.safetensors", override / "model.safetensors")
                self.assertEqual(model._model_directory(private, verify=True), override)
                with (override / "model.safetensors").open("r+b") as file:
                    file.seek(-16, 2)
                    byte = file.read(1)
                    file.seek(-1, 1)
                    file.write(bytes([byte[0] ^ 0xff]))
                self.assertEqual(model._model_directory(private, verify=True), bundled)
                scores = model.score_texts(private, "新番动漫推荐", ["最近有哪些好看的动漫", "附近餐厅"])
                self.assertGreater(scores["最近有哪些好看的动漫"], scores["附近餐厅"])


if __name__ == "__main__":
    unittest.main()
