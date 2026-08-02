from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class ReleaseAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(__file__).resolve().parents[1]
        cls.script = cls.root / "release" / "audit-architecture.ps1"
        cls.powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )

    def _policy(self, base: Path) -> Path:
        policy = base / "policy.json"
        policy.write_text(
            json.dumps(
                {
                    "product": "Flymeeting",
                    "denied_paths": [".git", "*/.git"],
                    "text_extensions": [".md", ".txt", ""],
                }
            ),
            encoding="utf-8",
        )
        return policy

    def _run(self, target: Path, policy: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                str(self.powershell),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.script),
                "-TargetRoot",
                str(target),
                "-Role",
                "staging",
                "-PolicyPath",
                str(policy),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_public_shared_model_path_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            target = base / "stage"
            target.mkdir()
            (target / "README.md").write_text(
                r"Shared models: C:\Users\Public\FlyModels\qwen3-asr-1.7b",
                encoding="utf-8",
            )
            result = self._run(target, self._policy(base))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_private_windows_user_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            target = base / "stage"
            target.mkdir()
            private_path = "C:" + "\\Users\\" + "PrivatePerson\\secret.txt"
            (target / "README.md").write_text(
                "Do not publish " + private_path,
                encoding="utf-8",
            )
            result = self._run(target, self._policy(base))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Sensitive text pattern", result.stderr)


if __name__ == "__main__":
    unittest.main()
