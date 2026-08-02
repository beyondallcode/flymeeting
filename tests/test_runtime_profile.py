from __future__ import annotations

import json
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import resource_paths
from app.config import load_config
from app.runtime_profile import (
    CANDIDATE,
    DEVELOPMENT,
    DATA_ROOT_ENV,
    DICTIONARY_PATH_ENV,
    PROFILE_ENV,
    assert_profile_path,
    bind_runtime_profile,
    ensure_profile_bootstrap,
    validate_profile_schema,
    validate_release_runtime,
)


PROFILE_ENV_KEYS = (PROFILE_ENV, DATA_ROOT_ENV, DICTIONARY_PATH_ENV, "LOCALAPPDATA")


class RuntimeProfileTests(unittest.TestCase):
    def _clean_environment(self):
        return patch.dict(os.environ, {key: "" for key in PROFILE_ENV_KEYS}, clear=False)

    def test_candidate_marker_binds_only_candidate_data_and_dictionary(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")

            layout = bind_runtime_profile(app)

            self.assertEqual(layout.profile, CANDIDATE)
            self.assertEqual(layout.data_root, (base / "local" / "Flymeeting-candidate").resolve())
            self.assertEqual(layout.config, layout.data_root / "config.json")
            self.assertEqual(layout.dictionary, layout.data_root / "dictionary_local.json")
            self.assertNotIn("Flymeeting\\config.json", str(layout.config))

    def test_source_distribution_with_installer_is_development(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "source-tree"
            app.mkdir()
            (app / "install.bat").write_text("@echo off\n", encoding="utf-8")
            os.environ["LOCALAPPDATA"] = str(base / "local")

            layout = bind_runtime_profile(app)

            self.assertEqual(layout.profile, DEVELOPMENT)
            self.assertEqual(layout.data_root, (base / "local" / "Flymeeting-dev").resolve())

    def test_candidate_rejects_stable_environment_before_private_io(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")
            os.environ[DATA_ROOT_ENV] = str(base / "local" / "Flymeeting")

            with self.assertRaisesRegex(RuntimeError, "数据根必须"):
                bind_runtime_profile(app)

    def test_candidate_rejects_config_outside_its_bound_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")
            layout = bind_runtime_profile(app)

            with self.assertRaisesRegex(RuntimeError, "拒绝读取"):
                assert_profile_path(base / "local" / "Flymeeting" / "config.json", layout, "config")

    def test_bootstrap_creates_only_candidate_metadata_and_empty_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            example = app / "config.example.json"
            example.write_text('{"data_root":"","dictionary":{"path":""}}\n', encoding="utf-8")
            os.environ["LOCALAPPDATA"] = str(base / "local")
            layout = bind_runtime_profile(app)

            ensure_profile_bootstrap(layout, example)
            validate_profile_schema(layout, require_present=True)

            self.assertEqual(layout.config.read_bytes(), example.read_bytes())
            schema = json.loads((layout.data_root / "SCHEMA.json").read_text(encoding="utf-8"))
            self.assertEqual(schema["profile"], "candidate")
            self.assertFalse((app / "config.json").exists())
            self.assertFalse(layout.dictionary.exists())

    def test_candidate_dictionary_never_falls_back_to_home_or_program_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")
            layout = bind_runtime_profile(app)
            with patch.object(resource_paths, "PROJECT_ROOT", app):
                self.assertEqual(resource_paths.dictionary_path_candidates(None), [layout.dictionary])
                self.assertIsNone(resource_paths.resolve_dictionary_path(None))

    def test_load_config_rejects_cross_profile_path_before_open(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")
            stable = base / "local" / "Flymeeting" / "config.json"
            with patch("app.config.PROJECT_ROOT", app), patch(
                "builtins.open", side_effect=AssertionError("must reject before open")
            ) as mocked_open:
                with self.assertRaisesRegex(RuntimeError, "拒绝读取"):
                    load_config(str(stable))
                mocked_open.assert_not_called()

    def test_candidate_config_hardlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, self._clean_environment():
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            os.environ["LOCALAPPDATA"] = str(base / "local")
            layout = bind_runtime_profile(app)
            layout.config.parent.mkdir(parents=True)
            source = base / "outside-config.json"
            source.write_text("{}", encoding="utf-8")
            try:
                os.link(source, layout.config)
            except OSError as exc:
                self.skipTest(f"hardlinks unavailable: {exc}")

            with self.assertRaisesRegex(RuntimeError, "硬链接"):
                assert_profile_path(layout.config, layout, "config")


class CandidateModelSafetyTests(unittest.TestCase):
    def test_candidate_blocks_download_and_delete_before_model_io(self) -> None:
        from app import model_manager

        with patch.dict(os.environ, {PROFILE_ENV: CANDIDATE}, clear=False):
            with self.assertRaisesRegex(RuntimeError, "不允许下载"):
                model_manager.download("qwen")
            with self.assertRaisesRegex(RuntimeError, "不允许删除"):
                model_manager.remove("qwen")

    def test_tree_candidate_blocks_direct_qwen_download_without_profile_env(self) -> None:
        from app import model_manager

        with tempfile.TemporaryDirectory() as temp_name, patch.dict(
            os.environ, {key: "" for key in PROFILE_ENV_KEYS}, clear=False
        ):
            app = Path(temp_name) / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            with patch.object(model_manager, "PROJECT_DIR", app), patch.object(
                model_manager, "installed_qwen_path"
            ) as installed:
                with self.assertRaisesRegex(RuntimeError, "不允许下载"):
                    model_manager.download_qwen()
                installed.assert_not_called()


class ReleaseRuntimeIdentityTests(unittest.TestCase):
    def test_candidate_runtime_marker_binds_id_and_lock_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name, patch.dict(
            os.environ, {key: "" for key in PROFILE_ENV_KEYS}, clear=False
        ):
            base = Path(temp_name)
            app = base / "candidate"
            app.mkdir()
            (app / ".flymeeting-candidate").touch()
            (app / "RUNTIME_ID.txt").write_bytes(b"py312-flymeeting-test\n")
            lock = b"example==1\n"
            (app / "requirements-lock.txt").write_bytes(lock)
            runtime = base / "runtime"
            runtime.mkdir()
            marker = {
                "product": "Flymeeting",
                "requirements_lock_sha256": hashlib.sha256(lock).hexdigest(),
                "runtime_id": "py312-flymeeting-test",
                "schema": 1,
            }
            (runtime / "FLYMEETING_RUNTIME.json").write_text(
                json.dumps(marker), encoding="utf-8"
            )
            os.environ["LOCALAPPDATA"] = str(base / "local")
            layout = bind_runtime_profile(app)
            with patch("app.runtime_profile.sys.prefix", str(runtime)):
                validate_release_runtime(layout)

            marker["runtime_id"] = "wrong"
            (runtime / "FLYMEETING_RUNTIME.json").write_text(
                json.dumps(marker), encoding="utf-8"
            )
            with patch("app.runtime_profile.sys.prefix", str(runtime)):
                with self.assertRaisesRegex(RuntimeError, "身份与应用包不匹配"):
                    validate_release_runtime(layout)


class CandidateLauncherTests(unittest.TestCase):
    def test_candidate_launcher_requires_marker(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "start_candidate_gui.bat").read_text(
            encoding="utf-8"
        )
        self.assertIn('if not exist ".flymeeting-candidate"', text.casefold())
        self.assertIn("start_meeting_hidden.vbs", text)

    def test_hidden_launcher_binds_candidate_before_starting_python(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "start_meeting_hidden.vbs").read_text(
            encoding="utf-16"
        )
        self.assertIn(".flymeeting-candidate", text)
        self.assertIn('("FLYMEETING_RUNTIME_PROFILE") = "candidate"', text)
        self.assertIn("Flymeeting-candidate", text)
        self.assertIn("RUNTIME_ID.txt", text)
        self.assertIn('"\\runtimes\\" & runtimeId', text)
        self.assertIn("VBScript.RegExp", text)
        self.assertIn("CANDIDATE_MARKER_MISSING", text)
        self.assertIn("Flymeeting-launcher.log", text)
        self.assertIn("shell.Run(cmd, 0, True)", text)
        self.assertIn("PYTHONDONTWRITEBYTECODE", text)
        self.assertNotIn("FLYMEETING_PYTHON_ROOT", text)

    def test_generic_launcher_never_falls_back_from_candidate_to_dev_python(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "start_meeting.bat").read_text(
            encoding="utf-8"
        ).casefold()
        self.assertLess(text.index('if exist ".flymeeting-candidate"'), text.index(".venv\\scripts"))
        label = "\n:candidate_runtime\n"
        candidate = text[text.index(label) :]
        self.assertIn("flymeeting_runtime_profile=candidate", candidate)
        self.assertIn("runtime_id.txt", candidate)
        self.assertIn("%flymeeting_runtime_id%", candidate)
        self.assertIn("findstr.exe /r /x", candidate)
        self.assertIn("%flymeeting_runtime_id:~64,1%", candidate)
        self.assertIn("pythondontwritebytecode", text)
        self.assertNotIn('set "vpy=%~dp0.venv', candidate)
        self.assertIn("will not fall back", candidate)

    def test_installed_stable_launchers_use_versioned_runtime(self) -> None:
        root = Path(__file__).resolve().parents[1]
        batch = (root / "start_meeting.bat").read_text(encoding="utf-8").casefold()
        self.assertIn('if exist ".git" goto :development_runtime', batch)
        self.assertIn('if exist ".flymeeting-development" goto :development_runtime', batch)
        self.assertIn('if exist "install.bat" goto :development_runtime', batch)
        self.assertIn("goto :versioned_runtime", batch)
        self.assertIn("%flymeeting_runtime_id%", batch)
        self.assertIn('if not exist "%~dp0version.json" goto :missing_version_json', batch)
        self.assertIn('/r /c:"\\"version_channel\\"[ ]*:[ ]*\\"candidate\\""', batch)

        hidden = (root / "start_meeting_hidden.vbs").read_text(encoding="utf-16").casefold()
        self.assertIn("iscandidate or not isdevelopment", hidden)
        self.assertIn("runtime_id.txt", hidden)
        self.assertIn('"\\runtimes\\" & runtimeid', hidden)
        self.assertIn("install-runtime.ps1", hidden)
        self.assertIn("version_json_missing", hidden)
        self.assertIn("channelpattern.pattern", hidden)


if __name__ == "__main__":
    unittest.main()
