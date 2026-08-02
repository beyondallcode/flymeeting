from __future__ import annotations

import io
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import main as meeting_main
from app import download_models, model_manager


class DownloadModelsCliTests(unittest.TestCase):
    def test_no_argument_lists_all_four_models_and_usage(self) -> None:
        output = io.StringIO()
        with (
            patch.object(download_models, "_configured_model_paths", return_value=(None, None)),
            patch.object(download_models, "is_installed", return_value=False),
            patch.object(
                download_models,
                "installed_path",
                return_value=Path("models") / "placeholder",
            ),
            patch.object(download_models, "installed_size", return_value=0),
            redirect_stdout(output),
        ):
            result = download_models.main([])

        text = output.getvalue()
        self.assertEqual(result, 0)
        for model_id in model_manager.MODEL_SPECS:
            self.assertIn(model_id, text)
        self.assertIn(".venv\\Scripts\\python.exe -m app.download_models <模型 id>", text)

    def test_each_model_id_uses_the_same_download_entrypoint(self) -> None:
        for model_id in model_manager.MODEL_SPECS:
            with self.subTest(model_id=model_id):
                output = io.StringIO()
                with (
                    patch.object(
                        download_models,
                        "_configured_model_paths",
                        return_value=("configured-qwen", "configured-whisper"),
                    ),
                    patch.object(
                        download_models,
                        "download",
                        return_value=Path("installed") / model_id,
                    ) as download,
                    redirect_stdout(output),
                ):
                    result = download_models.main([model_id])

                self.assertEqual(result, 0)
                download.assert_called_once()
                args, kwargs = download.call_args
                self.assertEqual(args[0], model_id)
                self.assertEqual(kwargs["qwen_explicit_path"], "configured-qwen")
                self.assertEqual(
                    kwargs["whisper_explicit_path"],
                    "configured-whisper",
                )
                self.assertIn("已就绪", output.getvalue())

    def test_status_does_not_download(self) -> None:
        with (
            patch.object(download_models, "_configured_model_paths", return_value=(None, None)),
            patch.object(download_models, "_print_models"),
            patch.object(download_models, "download") as download,
        ):
            result = download_models.main(["--status"])

        self.assertEqual(result, 0)
        download.assert_not_called()

    def test_cli_has_no_delete_flag_but_manager_supports_remove(self) -> None:
        """GUI model manager can delete managed installs; CLI stays download/status only.

        The original test asserted model_manager had no `remove` at all. The GUI model
        manager (#18) needs it, so the line moved: deletion is available to the UI —
        where it can check "is this the active model", "is a session running", and
        "is this an external directory" — but must never become a CLI flag, where a
        typo could wipe a 2GB download with no such context.
        """
        self.assertTrue(callable(getattr(model_manager, "remove", None)))
        # 匹配到 add_argument 的实参就够了，不锁引号样式——原来只查双引号，
        # 改成单引号写法就能绕过这道守卫。
        source = Path(download_models.__file__).read_text(encoding="utf-8")
        for forbidden in ("delete", "--delete", "remove", "--remove"):
            self.assertNotRegex(
                source,
                r"add_argument\(\s*['\"]" + re.escape(forbidden) + r"['\"]",
                f"CLI must not expose a {forbidden!r} argument",
            )


class EngineDisplayNameTests(unittest.TestCase):
    def test_four_cli_models_have_clear_runtime_labels(self) -> None:
        cases = (
            ({"engine": "funasr", "model_variant": "standard"}, "FunASR 小巧"),
            ({"engine": "funasr", "model_variant": "contextual"}, "FunASR 热词增强"),
            ({"engine": "whisper"}, "Whisper"),
            ({"engine": "qwen"}, "Qwen3-ASR"),
        )
        for config, expected in cases:
            with self.subTest(config=config):
                self.assertEqual(meeting_main.engine_display_name(config), expected)


if __name__ == "__main__":
    unittest.main()
