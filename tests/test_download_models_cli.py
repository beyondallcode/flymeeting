from __future__ import annotations

import io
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

    def test_no_delete_api_is_exposed(self) -> None:
        self.assertFalse(hasattr(model_manager, "remove"))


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
