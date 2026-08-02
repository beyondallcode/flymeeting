from __future__ import annotations

import hashlib
import shutil
import tempfile
import types
import unittest
import sys
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from app import model_manager
from app import resource_paths
from app.whisper_server import WhisperServer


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


class WhisperModelManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.public_root = self.root / "public" / "FlyModels"
        self.project_root = self.root / "project"
        self.public_dir = self.public_root / "whisper"
        self.project_dir = self.project_root / "models" / "whisper"
        self.patches = [
            patch.object(model_manager, "WHISPER_PUBLIC_DIR", self.public_dir),
            patch.object(model_manager, "WHISPER_PROJECT_DIR", self.project_dir),
            patch.object(resource_paths, "PUBLIC_MODEL_ROOT", self.public_root),
            patch.object(resource_paths, "PROJECT_ROOT", self.project_root),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def _write_cached_model(target: Path) -> None:
        snapshot = (
            target
            / model_manager.WHISPER_REPO_CACHE_NAME
            / "snapshots"
            / model_manager.DEFAULT_WHISPER_REVISION
        )
        snapshot.mkdir(parents=True, exist_ok=True)
        (snapshot / "model.bin").write_bytes(b"fake-whisper")

    def _fake_faster_whisper_modules(self, download_mock: Mock):
        package = types.ModuleType("faster_whisper")
        package.__path__ = []
        utils = types.ModuleType("faster_whisper.utils")
        utils.download_model = download_mock
        return patch.dict(
            sys.modules,
            {
                "faster_whisper": package,
                "faster_whisper.utils": utils,
            },
        )

    def test_download_uses_same_project_fallback_as_whisper_server(self) -> None:
        def fake_download(model_id, *, cache_dir, revision):
            self.assertEqual(model_id, model_manager.DEFAULT_WHISPER_MODEL)
            self.assertEqual(cache_dir, str(self.project_dir))
            self.assertEqual(revision, model_manager.DEFAULT_WHISPER_REVISION)
            self._write_cached_model(Path(cache_dir))

        download_mock = Mock(side_effect=fake_download)
        with self._fake_faster_whisper_modules(download_mock):
            result = model_manager.download("whisper")

        server = WhisperServer(whisper_config={"model_dir": ""})
        self.assertEqual(result, self.project_dir)
        self.assertEqual(server.models_dir, self.project_dir)
        self.assertTrue(model_manager.is_installed("whisper"))
        download_mock.assert_called_once()

    def test_existing_public_cache_is_selected_and_skips_download(self) -> None:
        self._write_cached_model(self.public_dir)
        download_mock = Mock()

        with self._fake_faster_whisper_modules(download_mock):
            result = model_manager.download("whisper")

        server = WhisperServer(whisper_config={"model_dir": ""})
        self.assertEqual(result, self.public_dir)
        self.assertEqual(server.models_dir, self.public_dir)
        download_mock.assert_not_called()

    def test_existing_explicit_directory_has_highest_priority(self) -> None:
        explicit = self.root / "configured-whisper"
        explicit.mkdir()
        (explicit / "model.bin").write_bytes(b"fake-direct-model")

        self.assertTrue(
            model_manager.is_installed(
                "whisper",
                whisper_explicit_path=explicit,
            )
        )
        self.assertEqual(
            model_manager.installed_path(
                "whisper",
                whisper_explicit_path=explicit,
            ),
            explicit,
        )
        self.assertEqual(
            WhisperServer(whisper_config={"model_dir": str(explicit)}).models_dir,
            explicit,
        )


class QwenModelManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.public_dir = self.root / "public" / "FlyModels" / "qwen3-asr-1.7b"
        self.project_dir = self.root / "project" / "models" / "qwen3-asr-1.7b"
        self.legacy_public_dir = self.root / "public" / "FlyModels" / "Qwen3-ASR"
        self.legacy_project_dir = self.root / "project" / "models" / "Qwen3-ASR"
        self.patches = [
            patch.object(model_manager, "QWEN_DOWNLOAD_DIR", self.public_dir),
            patch.object(model_manager, "QWEN_PROJECT_DIR", self.project_dir),
            patch.object(model_manager, "QWEN_LEGACY_PUBLIC_DIR", self.legacy_public_dir),
            patch.object(model_manager, "QWEN_LEGACY_PROJECT_DIR", self.legacy_project_dir),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def _write_model(target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        for filename in model_manager.QWEN_MODEL_MEMBERS.values():
            (target / filename).write_bytes(b"fake-qwen")

    def _make_bundle(self) -> Path:
        bundle_path = self.root / "tiny-qwen.zip"
        with zipfile.ZipFile(bundle_path, "w") as bundle:
            for index, member in enumerate(model_manager.QWEN_MODEL_MEMBERS):
                bundle.writestr(member, f"fake-model-{index}".encode())
        return bundle_path

    def test_nested_bundle_is_flattened_into_public_directory(self) -> None:
        bundle = self._make_bundle()
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        with (
            patch.object(model_manager, "QWEN_MODEL_URL", bundle.as_uri()),
            patch.object(model_manager, "QWEN_MODEL_SIZE", bundle.stat().st_size),
            patch.object(model_manager, "QWEN_MODEL_SHA256", digest),
        ):
            result = model_manager.download("qwen")

        self.assertEqual(result, self.public_dir)
        self.assertEqual(
            {item.name for item in result.iterdir()},
            set(model_manager.QWEN_MODEL_MEMBERS.values()),
        )
        self.assertFalse((result / "Qwen3-ASR-1.7B").exists())
        self.assertFalse(self.project_dir.exists())
        self.assertTrue(model_manager.is_installed("qwen"))

    def test_bad_sha_is_clear_and_removes_partial_file(self) -> None:
        bundle = self._make_bundle()
        with (
            patch.object(model_manager, "QWEN_MODEL_URL", bundle.as_uri()),
            patch.object(model_manager, "QWEN_MODEL_SIZE", bundle.stat().st_size),
            patch.object(model_manager, "QWEN_MODEL_SHA256", "0" * 64),
        ):
            with self.assertRaisesRegex(RuntimeError, "SHA256"):
                model_manager.download("qwen")

        self.assertFalse(list(self.root.rglob("*.part")))
        self.assertFalse(self.public_dir.exists())
        self.assertFalse(self.project_dir.exists())

    def test_each_qwen_lookup_level_is_read_only_and_skips_download(self) -> None:
        explicit = self.root / "configured" / "Qwen3-ASR"
        cases = (
            ("explicit", explicit, explicit),
            ("public", self.public_dir, self.public_dir),
            ("project", self.project_dir, self.project_dir),
        )
        for name, ready_path, expected in cases:
            with self.subTest(name=name):
                for candidate in (explicit, self.public_dir, self.project_dir):
                    shutil.rmtree(candidate, ignore_errors=True)
                self._write_model(ready_path)
                with patch.object(model_manager, "_download_file") as download_file:
                    result = model_manager.download_qwen(
                        explicit_path=explicit if name == "explicit" else None
                    )
                self.assertEqual(result, expected)
                self.assertTrue(
                    model_manager.is_installed(
                        "qwen",
                        qwen_explicit_path=explicit if name == "explicit" else None,
                    )
                )
                download_file.assert_not_called()

    def test_canonical_name_wins_over_complete_legacy_directory(self) -> None:
        self._write_model(self.legacy_public_dir)
        self._write_model(self.public_dir)

        with patch.object(model_manager, "_download_file") as download_file:
            result = model_manager.download_qwen()

        self.assertEqual(result, self.public_dir)
        download_file.assert_not_called()

    def test_complete_legacy_directory_is_reused_without_move_or_download(self) -> None:
        self._write_model(self.legacy_public_dir)

        with patch.object(model_manager, "_download_file") as download_file:
            result = model_manager.download_qwen()

        self.assertEqual(result, self.legacy_public_dir)
        self.assertFalse(self.public_dir.exists())
        download_file.assert_not_called()

    def test_missing_both_names_reports_not_installed(self) -> None:
        self.assertIsNone(model_manager.installed_qwen_path())
        self.assertFalse(model_manager.is_installed("qwen"))

    def test_incomplete_explicit_and_project_paths_are_not_overwritten(self) -> None:
        explicit = self.root / "configured" / "Qwen3-ASR"
        explicit.mkdir(parents=True)
        self.project_dir.mkdir(parents=True)
        (explicit / "keep.txt").write_text("external", encoding="utf-8")
        (self.project_dir / "keep.txt").write_text("project", encoding="utf-8")
        bundle = self._make_bundle()
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()

        with (
            patch.object(model_manager, "QWEN_MODEL_URL", bundle.as_uri()),
            patch.object(model_manager, "QWEN_MODEL_SIZE", bundle.stat().st_size),
            patch.object(model_manager, "QWEN_MODEL_SHA256", digest),
        ):
            result = model_manager.download_qwen(explicit_path=explicit)

        self.assertEqual(result, self.public_dir)
        self.assertEqual(
            (explicit / "keep.txt").read_text(encoding="utf-8"),
            "external",
        )
        self.assertEqual(
            (self.project_dir / "keep.txt").read_text(encoding="utf-8"),
            "project",
        )


if __name__ == "__main__":
    unittest.main()
