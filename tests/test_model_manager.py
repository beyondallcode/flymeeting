from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import model_manager


class FunASRModelManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.cache_patch = patch.object(
            model_manager,
            "FUNASR_CACHE_ROOT",
            self.root / "modelscope" / "iic",
        )
        self.cache_patch.start()

    def tearDown(self) -> None:
        self.cache_patch.stop()
        self.temp_dir.cleanup()

    def _write_model(self, model_name: str) -> None:
        target = model_manager.funasr_model_path(model_name)
        target.mkdir(parents=True, exist_ok=True)
        (target / "model.onnx").write_bytes(b"fake-onnx")
        if model_name == model_manager.ASR_MODEL_CONTEXTUAL:
            (target / "model_eb.onnx").write_bytes(b"fake-hotword-onnx")

    def test_contextual_download_selects_model_and_shared_punctuation(self) -> None:
        calls: list[tuple[str, str | None]] = []

        def fake_snapshot_download(model_name: str, revision=None):
            calls.append((model_name, revision))
            self._write_model(model_name)
            return str(model_manager.funasr_model_path(model_name))

        with patch(
            "modelscope.hub.snapshot_download.snapshot_download",
            side_effect=fake_snapshot_download,
        ):
            result = model_manager.download("funasr_contextual")

        self.assertEqual(
            calls,
            [
                (model_manager.ASR_MODEL_CONTEXTUAL, model_manager.MODEL_REVISION),
                (model_manager.MODELS["punc"]["name"], model_manager.MODEL_REVISION),
            ],
        )
        self.assertEqual(
            result,
            model_manager.funasr_model_path(model_manager.ASR_MODEL_CONTEXTUAL),
        )
        self.assertTrue(model_manager.is_installed("funasr_contextual"))
        self.assertGreater(model_manager.installed_size("funasr_contextual"), 0)

    def test_standard_cached_model_and_punctuation_skip_network(self) -> None:
        self._write_model(model_manager.ASR_MODEL_STANDARD)
        self._write_model(model_manager.MODELS["punc"]["name"])

        with patch(
            "modelscope.hub.snapshot_download.snapshot_download"
        ) as snapshot_download:
            result = model_manager.download("funasr_standard")

        snapshot_download.assert_not_called()
        self.assertEqual(
            result,
            model_manager.funasr_model_path(model_manager.ASR_MODEL_STANDARD),
        )
        self.assertTrue(model_manager.is_installed("funasr_standard"))

    def test_funasr_requires_shared_punctuation_for_installed_status(self) -> None:
        self._write_model(model_manager.ASR_MODEL_STANDARD)
        self.assertFalse(model_manager.is_installed("funasr_standard"))


if __name__ == "__main__":
    unittest.main()
