from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from release.build_release import CANDIDATE_MARKER, BuildError, _normalize_blob, build_release


class ReleaseBuilderTests(unittest.TestCase):
    def _git(self, repo: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return result.stdout.strip()

    def _repo(self, base: Path) -> tuple[Path, str]:
        repo = base / "repo"
        repo.mkdir()
        self._git(repo, "init")
        self._git(repo, "config", "user.email", "tests@example.invalid")
        self._git(repo, "config", "user.name", "Flymeeting Tests")
        files = {
            "RUNTIME_ID.txt": "py312-flymeeting-test\n",
            "app/runtime_profile.py": "DATA_SCHEMA_VERSION = 1\n",
            "main.py": "print('safe fixture')\n",
            "requirements.txt": "example==1\n",
            "requirements-lock.txt": "example==1\n",
            "start_meeting.bat": (
                'set /p "FLYMEETING_RUNTIME_ID="<"RUNTIME_ID.txt"\n'
                'if not "%FLYMEETING_RUNTIME_ID:~64,1%"=="" exit /b 1\n'
                'set "VPY=..\\runtimes\\%FLYMEETING_RUNTIME_ID%\\Scripts\\python.exe"\n'
            ),
            "start_meeting_hidden.vbs": (
                'runtimeIdFile = appDir & "\\RUNTIME_ID.txt"\n'
                'runtimeId = Trim(runtimeIdHandle.ReadLine)\n'
                'runtimeRoot = parentDir & "\\runtimes\\" & runtimeId\n'
            ),
            "release/user-zip-allowlist.json": json.dumps(
                {
                    "schema": 1,
                    "product": "Flymeeting",
                    "artifact_role": "user-zip",
                    "include_patterns": [
                        "RUNTIME_ID.txt",
                        "app/runtime_profile.py",
                        "main.py",
                        "requirements.txt",
                        "requirements-lock.txt",
                        "start_meeting.bat",
                        "start_meeting_hidden.vbs",
                    ],
                    "required_files": [
                        "RUNTIME_ID.txt",
                        "app/runtime_profile.py",
                        "main.py",
                        "requirements.txt",
                        "requirements-lock.txt",
                        "start_meeting.bat",
                        "start_meeting_hidden.vbs",
                    ],
                    "normalize_crlf": [],
                }
            ),
            "release/public-source-allowlist.json": json.dumps(
                {
                    "schema": 1,
                    "product": "Flymeeting",
                    "artifact_role": "public-source",
                    "include_patterns": ["*"],
                    "required_files": ["main.py"],
                    "normalize_crlf": [],
                    "reject_unselected_tracked": True,
                }
            ),
        }
        for relative, text in files.items():
            path = repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self._git(repo, "add", ".")
        self._git(repo, "commit", "-m", "fixture")
        return repo, self._git(repo, "rev-parse", "HEAD")

    def test_candidate_zip_is_deterministic_and_manifest_binds_exact_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, commit = self._repo(base)
            first = base / "first"
            second = base / "second"
            kwargs = dict(
                repo=repo,
                commitish=commit,
                version="1.0.0-rc.1",
                channel="candidate",
                run_audit=False,
            )
            one = build_release(output_dir=first, **kwargs)
            two = build_release(output_dir=second, **kwargs)
            first_zip = Path(one["zip"])
            second_zip = Path(two["zip"])
            self.assertEqual(first_zip.read_bytes(), second_zip.read_bytes())
            with zipfile.ZipFile(first_zip) as bundle:
                self.assertEqual(bundle.read(".flymeeting-candidate"), CANDIDATE_MARKER)
                version = json.loads(bundle.read("VERSION.json"))
                manifest = json.loads(bundle.read("release-manifest.json"))
                self.assertEqual(version["git_commit"], commit)
                self.assertEqual(manifest["git_commit"], commit)
                expected = {item["path"]: item["sha256"] for item in manifest["files"]}
                for path, digest in expected.items():
                    self.assertEqual(hashlib.sha256(bundle.read(path)).hexdigest(), digest)

    def test_stable_zip_has_no_candidate_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, commit = self._repo(base)
            result = build_release(
                repo,
                commit,
                "1.0.0",
                "stable",
                base / "stable",
                run_audit=False,
            )
            with zipfile.ZipFile(result["zip"]) as bundle:
                self.assertNotIn(".flymeeting-candidate", bundle.namelist())

    def test_dirty_or_non_head_export_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, commit = self._repo(base)
            (repo / "untracked.txt").write_text("dirty", encoding="utf-8")
            with self.assertRaisesRegex(BuildError, "completely clean"):
                build_release(repo, commit, "1.0.0", "stable", base / "out", run_audit=False)

    def test_mismatched_launcher_runtime_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, _commit = self._repo(base)
            launcher = repo / "start_meeting.bat"
            launcher.write_text(
                launcher.read_text(encoding="utf-8")
                + 'set "ALT=..\\runtimes\\py312-wrong-runtime\\Scripts\\python.exe"\n',
                encoding="utf-8",
                newline="\n",
            )
            self._git(repo, "add", "start_meeting.bat")
            self._git(repo, "commit", "-m", "break launcher runtime binding")
            commit = self._git(repo, "rev-parse", "HEAD")
            with self.assertRaisesRegex(BuildError, "launcher .*runtime"):
                build_release(
                    repo,
                    commit,
                    "1.0.0",
                    "stable",
                    base / "out",
                    run_audit=False,
                )

    def test_mismatched_vbs_runtime_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, _commit = self._repo(base)
            launcher = repo / "start_meeting_hidden.vbs"
            launcher.write_text(
                launcher.read_text(encoding="utf-8")
                + 'alternate = "..\\runtimes\\py312-wrong-runtime\\Scripts\\pythonw.exe"\n',
                encoding="utf-8",
                newline="\n",
            )
            self._git(repo, "add", "start_meeting_hidden.vbs")
            self._git(repo, "commit", "-m", "break vbs runtime binding")
            commit = self._git(repo, "rev-parse", "HEAD")
            with self.assertRaisesRegex(BuildError, "does not match"):
                build_release(repo, commit, "1.0.0", "stable", base / "out", run_audit=False)

    def test_launcher_keywords_in_comments_or_alternate_variables_do_not_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            base = Path(temp_name)
            repo, _commit = self._repo(base)
            launcher = repo / "start_meeting.bat"
            launcher.write_text(
                'rem RUNTIME_ID.txt runtimes\\ %FLYMEETING_RUNTIME_ID:~64,1%\n'
                'set /p "EVIL="<"RUNTIME_ID.txt"\n'
                'set "VPY=..\\runtimes\\%EVIL%\\Scripts\\python.exe"\n',
                encoding="utf-8",
                newline="\n",
            )
            self._git(repo, "add", "start_meeting.bat")
            self._git(repo, "commit", "-m", "attempt launcher gate bypass")
            commit = self._git(repo, "rev-parse", "HEAD")
            with self.assertRaisesRegex(BuildError, "securely bind"):
                build_release(repo, commit, "1.0.0", "stable", base / "out", run_audit=False)


class RuntimeInstallerContractTests(unittest.TestCase):
    def test_installer_uses_versioned_sibling_runtime_and_flymeeting_marker(self) -> None:
        root = Path(__file__).resolve().parents[1]
        text = (root / "install-runtime.ps1").read_text(encoding="utf-8")
        self.assertIn("FLYMEETING_RUNTIME.json", text)
        self.assertIn("Split-Path -Parent $app", text)
        self.assertIn("requirements-lock.txt", text)
        self.assertIn("pyaudiowpatch", text)
        self.assertIn("GetFileNameWithoutExtension($PythonLauncher)", text)
        self.assertNotIn("FLYPING_RUNTIME.json", text)

    def test_release_vbs_is_utf16le_bom_with_crlf(self) -> None:
        payload = _normalize_blob("start.vbs", "' 中文\nWScript.Quit 0\n".encode("utf-8"), ["*.vbs"])
        self.assertTrue(payload.startswith(b"\xff\xfe"))
        self.assertEqual(payload.decode("utf-16"), "' 中文\r\nWScript.Quit 0\r\n")


if __name__ == "__main__":
    unittest.main()
