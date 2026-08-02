"""Build a deterministic Flymeeting application ZIP from one clean Git commit."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


PRODUCT = "Flymeeting"
BUILDER_VERSION = "flymeeting-release-builder/1"
DEFAULT_ALLOWLIST = "release/user-zip-allowlist.json"
DEFAULT_PUBLIC_SOURCE_ALLOWLIST = "release/public-source-allowlist.json"
CANDIDATE_MARKER = b"Flymeeting candidate application tree\n"
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")
RUNTIME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class BuildError(RuntimeError):
    pass


def _git(repo: Path, *args: str, text: bool = True) -> str | bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
        check=False,
    )
    if result.returncode != 0:
        stderr = result.stderr if text else result.stderr.decode("utf-8", "replace")
        raise BuildError(f"git {' '.join(args)} failed: {stderr.strip()}")
    return result.stdout


def _git_blob(repo: Path, commit: str, path: str) -> bytes:
    return _git(repo, "show", f"{commit}:{path}", text=False)  # type: ignore[return-value]


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_relative_path(path: str) -> None:
    pure = PurePosixPath(path)
    if (
        not path
        or "\\" in path
        or pure.is_absolute()
        or path.startswith("./")
        or any(part in ("", ".", "..") for part in pure.parts)
    ):
        raise BuildError(f"unsafe repository path: {path!r}")


def _read_tree(repo: Path, commit: str) -> dict[str, str]:
    raw = _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, text=False)
    tree: dict[str, str] = {}
    folded: set[str] = set()
    for record in raw.split(b"\0"):  # type: ignore[union-attr]
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, _object_id = metadata.decode("ascii").split(" ", 2)
        path = raw_path.decode("utf-8")
        _validate_relative_path(path)
        if kind != "blob" or mode not in ("100644", "100755"):
            raise BuildError(f"links or special Git entries are forbidden: {path} ({mode} {kind})")
        key = path.casefold()
        if key in folded:
            raise BuildError(f"case-insensitive duplicate path: {path}")
        folded.add(key)
        tree[path] = mode
    return tree


def _load_allowlist(
    repo: Path,
    commit: str,
    allowlist_path: str,
    expected_role: str,
) -> dict:
    _validate_relative_path(allowlist_path)
    try:
        policy = json.loads(_git_blob(repo, commit, allowlist_path).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BuildError(f"invalid allowlist JSON: {exc}") from exc
    if policy.get("schema") != 1 or policy.get("product") != PRODUCT:
        raise BuildError("allowlist schema or product mismatch")
    if policy.get("artifact_role") != expected_role:
        raise BuildError(
            f"allowlist artifact_role must be {expected_role!r}: {allowlist_path}"
        )
    for key in ("include_patterns", "required_files", "normalize_crlf"):
        values = policy.get(key)
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise BuildError(f"allowlist {key} must be a string array")
    return policy


def _normalize_blob(path: str, data: bytes, crlf_patterns: list[str]) -> bytes:
    if not any(fnmatch.fnmatchcase(path, pattern) for pattern in crlf_patterns):
        return data
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BuildError(f"CRLF-normalized file is not UTF-8: {path}") from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    if path.casefold().endswith(".vbs"):
        return b"\xff\xfe" + normalized.encode("utf-16le")
    return normalized.encode("utf-8")


def _literal_assignment(source: bytes, name: str, path: str) -> object:
    try:
        module = ast.parse(source.decode("utf-8"), filename=path)
    except (UnicodeDecodeError, SyntaxError) as exc:
        raise BuildError(f"cannot parse {path}: {exc}") from exc
    for node in module.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            try:
                return ast.literal_eval(node.value)
            except (ValueError, TypeError) as exc:
                raise BuildError(f"{name} in {path} must be a literal") from exc
    raise BuildError(f"missing {name} in {path}")


def _decode_launcher(path: str, data: bytes) -> str:
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BuildError(f"launcher is not valid Unicode text: {path}") from exc


def _validate_launcher_runtime_bindings(payload: dict[str, bytes], runtime_id: str) -> None:
    direct_launchers = ("start_meeting.bat", "start_meeting_hidden.vbs")
    for path in direct_launchers:
        if path not in payload:
            raise BuildError(f"runtime-bound launcher missing from release payload: {path}")
        text = _decode_launcher(path, payload[path])
        # Comments are not executable evidence.  Removing them prevents a
        # launcher from satisfying this gate by hiding keywords in prose.
        executable = "\n".join(
            line for line in text.splitlines()
            if not line.lstrip().casefold().startswith(("rem ", "::", "'"))
        )
        folded = executable.casefold()
        if "runtime_id.txt" not in folded or "runtimes\\" not in folded:
            raise BuildError(f"launcher does not bind its runtime through RUNTIME_ID.txt: {path}")
        if path.endswith(".bat"):
            reads_id = re.search(
                r'set\s+/p\s+"flymeeting_runtime_id="\s*<\s*"[^"\r\n]*runtime_id\.txt"',
                executable,
                flags=re.IGNORECASE,
            )
            consumes_id = re.search(
                r'set\s+"vpy=[^"\r\n]*\\runtimes\\%flymeeting_runtime_id%\\scripts\\python\.exe"',
                executable,
                flags=re.IGNORECASE,
            )
            enforces_length = "%flymeeting_runtime_id:~64,1%" in folded
            if not (reads_id and consumes_id and enforces_length):
                raise BuildError(f"launcher does not securely bind RUNTIME_ID.txt: {path}")
        else:
            reads_id = re.search(
                r'runtimeid\s*=\s*trim\s*\(\s*runtimeidhandle\.readline\s*\)',
                executable,
                flags=re.IGNORECASE,
            )
            consumes_id = re.search(
                r'runtimeroot\s*=.*"\\runtimes\\"\s*&\s*runtimeid',
                executable,
                flags=re.IGNORECASE,
            )
            if not (reads_id and consumes_id):
                raise BuildError(f"launcher does not securely bind RUNTIME_ID.txt: {path}")

        literal_ids = re.findall(
            r"runtimes[\\/]+([a-z0-9][a-z0-9._-]{0,63})[\\/]+scripts[\\/]+pythonw?\.exe",
            executable,
            flags=re.IGNORECASE,
        )
        mismatched = sorted({value for value in literal_ids if value != runtime_id})
        if mismatched:
            raise BuildError(
                f"launcher runtime id does not match RUNTIME_ID.txt: {path}: {mismatched}"
            )


def _safe_output_directory(repo: Path, output_dir: Path) -> Path:
    if not output_dir.is_absolute():
        raise BuildError(f"output directory must be absolute: {output_dir}")
    if output_dir.exists():
        raise BuildError(f"output directory must not already exist: {output_dir}")
    parent = output_dir.parent
    if not parent.is_dir():
        raise BuildError(f"output parent must already exist: {parent}")
    resolved_repo = repo.resolve()
    resolved_output = (parent.resolve() / output_dir.name).resolve(strict=False)
    try:
        resolved_output.relative_to(resolved_repo)
    except ValueError:
        pass
    else:
        raise BuildError("output directory must not be inside the development repository")
    attributes = getattr(parent.stat(), "st_file_attributes", 0)
    reparse_flag = getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if attributes & reparse_flag:
        raise BuildError(f"output parent must not be a reparse point: {parent}")
    return resolved_output


def _zip_datetime(commit_epoch: int) -> tuple[int, int, int, int, int, int]:
    value = datetime.fromtimestamp(commit_epoch, tz=timezone.utc)
    if value.year < 1980:
        value = datetime(1980, 1, 1, tzinfo=timezone.utc)
    return (value.year, value.month, value.day, value.hour, value.minute, value.second // 2 * 2)


def _write_deterministic_zip(
    path: Path,
    files: dict[str, bytes],
    commit_epoch: int,
) -> None:
    timestamp = _zip_datetime(commit_epoch)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for relative in sorted(files):
            info = zipfile.ZipInfo(relative, date_time=timestamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.flag_bits = 0
            bundle.writestr(info, files[relative], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build_release(
    repo: Path,
    commitish: str,
    version: str,
    channel: str,
    output_dir: Path,
    *,
    allowlist_path: str = DEFAULT_ALLOWLIST,
    public_source_allowlist_path: str = DEFAULT_PUBLIC_SOURCE_ALLOWLIST,
    run_audit: bool = True,
) -> dict[str, str]:
    repo = repo.resolve()
    if not (repo / ".git").exists():
        raise BuildError(f"not a Git checkout: {repo}")
    if not VERSION_RE.fullmatch(version):
        raise BuildError(f"invalid version: {version}")
    if channel not in ("stable", "candidate"):
        raise BuildError(f"invalid version channel: {channel}")
    status = _git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    if status:
        raise BuildError("development repository must be completely clean before export")
    commit = str(_git(repo, "rev-parse", "--verify", f"{commitish}^{{commit}}")).strip()
    head = str(_git(repo, "rev-parse", "HEAD")).strip()
    if commit != head:
        raise BuildError(f"export commit must equal current clean HEAD: {commit} != {head}")

    tree = _read_tree(repo, commit)
    policy = _load_allowlist(repo, commit, allowlist_path, "user-zip")
    public_source_policy = _load_allowlist(
        repo, commit, public_source_allowlist_path, "public-source"
    )
    patterns = policy["include_patterns"]
    selected = sorted(
        path for path in tree if any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)
    )
    missing = sorted(set(policy["required_files"]) - set(selected))
    if missing:
        raise BuildError(f"required release files missing from commit: {missing}")
    if not selected:
        raise BuildError("allowlist selected no files")

    public_source_patterns = public_source_policy["include_patterns"]
    public_source_selected = sorted(
        path
        for path in tree
        if any(fnmatch.fnmatchcase(path, pattern) for pattern in public_source_patterns)
    )
    public_source_missing = sorted(
        set(public_source_policy["required_files"]) - set(public_source_selected)
    )
    if public_source_missing:
        raise BuildError(
            f"required public source files missing from commit: {public_source_missing}"
        )
    if public_source_policy.get("reject_unselected_tracked") is True:
        unselected = sorted(set(tree) - set(public_source_selected))
        if unselected:
            raise BuildError(f"tracked files missing from public source allowlist: {unselected}")

    payload = {
        path: _normalize_blob(
            path,
            _git_blob(repo, commit, path),
            policy["normalize_crlf"],
        )
        for path in selected
    }
    public_source_payload = {
        path: _git_blob(repo, commit, path) for path in public_source_selected
    }
    if ".flymeeting-candidate" in payload:
        raise BuildError("candidate marker must be generated by the release builder")
    if channel == "candidate":
        payload[".flymeeting-candidate"] = CANDIDATE_MARKER
    runtime_bytes = payload["RUNTIME_ID.txt"]
    try:
        runtime_id = runtime_bytes[:-1].decode("ascii")
    except UnicodeDecodeError as exc:
        raise BuildError("RUNTIME_ID.txt must be ASCII") from exc
    if (
        not runtime_bytes.endswith(b"\n")
        or runtime_bytes.count(b"\n") != 1
        or runtime_bytes != runtime_id.encode("ascii") + b"\n"
        or not RUNTIME_ID_RE.fullmatch(runtime_id)
    ):
        raise BuildError("RUNTIME_ID.txt must be one ASCII line, no BOM, with one LF terminator")
    _validate_launcher_runtime_bindings(payload, runtime_id)

    schema_version = _literal_assignment(
        payload["app/runtime_profile.py"],
        "DATA_SCHEMA_VERSION",
        "app/runtime_profile.py",
    )
    if not isinstance(schema_version, int) or schema_version < 1:
        raise BuildError("invalid data schema version")
    schema_min = schema_max = schema_version

    commit_time = str(_git(repo, "show", "-s", "--format=%cI", commit)).strip()
    commit_epoch = int(str(_git(repo, "show", "-s", "--format=%ct", commit)).strip())
    version_record = {
        "data_schema_max": schema_max,
        "data_schema_min": schema_min,
        "generated_by": BUILDER_VERSION,
        "git_commit": commit,
        "git_commit_short": commit[:12],
        "git_commit_time": commit_time,
        "product": PRODUCT,
        "requirements_sha256": _sha256(payload["requirements.txt"]),
        "requirements_lock_sha256": _sha256(payload["requirements-lock.txt"]),
        "runtime_id": runtime_id,
        "version": version,
        "version_channel": channel,
    }
    payload["VERSION.json"] = _json_bytes(version_record)
    if "VERSION.json" in public_source_payload:
        raise BuildError("VERSION.json must be generated by the release builder")
    public_source_payload["VERSION.json"] = payload["VERSION.json"]

    manifest = {
        "artifact_role": "user-zip",
        "files": [
            {"path": path, "sha256": _sha256(payload[path]), "size": len(payload[path])}
            for path in sorted(payload)
        ],
        "git_commit": commit,
        "product": PRODUCT,
        "version": version,
        "version_channel": channel,
    }
    manifest_bytes = _json_bytes(manifest)
    packaged = dict(payload)
    packaged["release-manifest.json"] = manifest_bytes

    public_source_manifest = {
        "artifact_role": "public-source",
        "files": [
            {
                "path": path,
                "sha256": _sha256(public_source_payload[path]),
                "size": len(public_source_payload[path]),
            }
            for path in sorted(public_source_payload)
        ],
        "git_commit": commit,
        "product": PRODUCT,
        "version": version,
        "version_channel": channel,
    }
    public_source_manifest_bytes = _json_bytes(public_source_manifest)

    output = _safe_output_directory(repo, output_dir)
    staging = output / "staging"
    public_source_staging = output / "public-source-staging"
    artifacts = output / "artifacts"
    staging.mkdir(parents=True)
    public_source_staging.mkdir()
    artifacts.mkdir()
    for relative, data in packaged.items():
        destination = staging.joinpath(*PurePosixPath(relative).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    for relative, data in public_source_payload.items():
        destination = public_source_staging.joinpath(*PurePosixPath(relative).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)

    manifest_sidecar = artifacts / f"Flymeeting-{version}-release-manifest.json"
    version_sidecar = artifacts / f"Flymeeting-{version}-VERSION.json"
    public_source_manifest_sidecar = (
        artifacts / f"Flymeeting-{version}-public-source-manifest.json"
    )
    manifest_sidecar.write_bytes(manifest_bytes)
    version_sidecar.write_bytes(payload["VERSION.json"])
    public_source_manifest_sidecar.write_bytes(public_source_manifest_bytes)

    if run_audit:
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        audit = repo / "release" / "audit-architecture.ps1"
        audit_policy = repo / "release" / "flymeeting-architecture-policy.json"
        result = subprocess.run(
            [
                str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(audit),
                "-TargetRoot", str(staging), "-Role", "candidate" if channel == "candidate" else "staging", "-PolicyPath", str(audit_policy),
                "-DevelopmentRoot", str(repo), "-ManifestPath", str(manifest_sidecar),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            raise BuildError(f"architecture audit failed: {result.stderr.strip()}")
        source_result = subprocess.run(
            [
                str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(audit),
                "-TargetRoot", str(public_source_staging), "-Role", "public-tree", "-PolicyPath", str(audit_policy),
                "-DevelopmentRoot", str(repo), "-ManifestPath", str(public_source_manifest_sidecar),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if source_result.returncode != 0:
            raise BuildError(
                f"public source architecture audit failed: {source_result.stderr.strip()}"
            )

    zip_path = artifacts / f"Flymeeting-{version}.zip"
    _write_deterministic_zip(zip_path, packaged, commit_epoch)
    with zipfile.ZipFile(zip_path) as bundle:
        names = bundle.namelist()
        if names != sorted(packaged) or any(bundle.read(name) != packaged[name] for name in names):
            raise BuildError("ZIP verification failed")

    notes = artifacts / "RELEASE_NOTES_DRAFT.md"
    profile_notes = (
        "- Candidate marker: `.flymeeting-candidate` (manifest protected)\n"
        "- Candidate data root: `%LOCALAPPDATA%\\Flymeeting-candidate`\n"
        "- Start with: `start_candidate_gui.bat`\n"
        if channel == "candidate"
        else "- Stable data root: `%LOCALAPPDATA%\\Flymeeting`\n"
        "- Start with: `start_meeting_hidden.vbs`\n"
    )
    notes.write_text(
        f"# Flymeeting {version}\n\n"
        f"- Channel: {channel}\n"
        f"- Authoritative development commit: `{commit}`\n"
        "- The public tag will point to the separately reviewed public-source commit; "
        "VERSION.json records the development-to-public mapping.\n"
        f"- Python runtime: `{runtime_id}`\n"
        f"{profile_notes}\n"
        "Install the Release ZIP with `install-runtime.ps1`; `install.bat` is only for a source checkout.\n"
        f"Supported data schema: {schema_min}..{schema_max}. Candidate data is not migrated to stable data automatically.\n\n"
        "此版本校验文件用于发现下载损坏、缺文件或装错版本，不构成供应链签名。\n",
        encoding="utf-8",
        newline="\n",
    )
    checksummed = (
        zip_path,
        version_sidecar,
        manifest_sidecar,
        public_source_manifest_sidecar,
    )
    sums = artifacts / "SHA256SUMS.txt"
    sums.write_text(
        "".join(f"{_sha256(path.read_bytes())}  {path.name}\n" for path in checksummed),
        encoding="ascii",
        newline="\n",
    )
    return {
        "artifacts": str(artifacts),
        "commit": commit,
        "manifest": str(manifest_sidecar),
        "public_source_manifest": str(public_source_manifest_sidecar),
        "public_source_staging": str(public_source_staging),
        "staging": str(staging),
        "version": version,
        "zip": str(zip_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--channel", choices=("stable", "candidate"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--allowlist-path", default=DEFAULT_ALLOWLIST)
    parser.add_argument(
        "--public-source-allowlist-path", default=DEFAULT_PUBLIC_SOURCE_ALLOWLIST
    )
    args = parser.parse_args(argv)
    try:
        result = build_release(
            args.repo,
            args.commit,
            args.version,
            args.channel,
            args.output_dir,
            allowlist_path=args.allowlist_path,
            public_source_allowlist_path=args.public_source_allowlist_path,
        )
    except BuildError as exc:
        print(f"BUILD FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
