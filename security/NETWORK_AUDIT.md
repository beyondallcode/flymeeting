# Network behavior audit

Flymeeting runs speech recognition with **local model files**. After the selected model is installed, the **default Qwen3-ASR inference path does not require a network service**. The firewall steps below are optional defense in depth for users with higher privacy requirements.

This audit covers the direct dependency versions pinned in `requirements.txt` and the network call sites that can be located in this repository’s source. It distinguishes **inference** from **installation**: the CLI model downloader and some engines’ missing-cache fallbacks intentionally retain download capability.

Differences from the predecessor Flyping (do **not** copy Flyping-only items): this tree has **no** separate VAD commit-gate downloader (`vad_gate.py` is absent). FunASR runtime resolution via `get_model_cache_path` is **local-only**; if the cache is missing it raises and tells the user to run the CLI—it does **not** auto-call `snapshot_download` on the inference path.

## Scope and method

Static search of the repository (`urllib` / `urlopen` / `snapshot_download` / `download_model` / `https://` / `local_files_only`, etc.) against pinned packages in `requirements.txt`: `funasr_onnx==0.4.2`, `modelscope==1.30.0`, `faster-whisper==1.2.1`, `onnxruntime==1.24.4`, `gguf==0.19.0`.

No hotword dictionary, replacement dictionary, or user recording was opened for this audit.

Reproducible static steps:

1. Install `requirements.txt` into the project `.venv` via `install.bat` (or `.venv\Scripts\python.exe -m pip install -r requirements.txt`).
2. Search the tree: `rg -n "urlopen|snapshot_download|download_model|local_files_only|https://" app main.py`.
3. Match the file:line references below (line numbers may drift after code changes—rescan after upgrades).

## Weight-file inventory and deserialization risk

| Model or component | Weight files used by Flymeeting | Format / pickle assessment |
| --- | --- | --- |
| FunASR Paraformer standard | `model_quant.onnx` (or `model.onnx`) | ONNX protobuf graph, not a Python pickle. |
| FunASR contextual Paraformer | Above plus `model_eb_quant.onnx` (or `model_eb.onnx`) | ONNX protobuf. |
| FunASR punctuation | `model_quant.onnx` (or `model.onnx`) | ONNX protobuf. |
| FunASR FSMN VAD (optional, env-gated) | `model_quant.onnx` (or `model.onnx`) | ONNX protobuf; the CLI downloader does not install VAD by default. |
| Qwen3-ASR 1.7B Q5_K | `qwen3_asr_encoder_frontend.onnx`, `qwen3_asr_encoder_backend.onnx`, `qwen3_asr_llm.gguf` | Two ONNX graphs + GGUF; ZIP is size- and SHA-256-checked; member list is allowlisted. |
| Belle faster-whisper large-v3 Chinese punct. | `model.bin` plus tokenizer files | CTranslate2 binary, not a PyTorch pickle. |

No `.pt` / `.pth` / `.ckpt` / `.safetensors` pickle weights are selected. DLLs and `llama-quantize.exe` under `app/qwen_asr/bin/` are native runtimes, not model weights.

## Network call sites and controls

| Component | Network-capable location (this repo) | When reachable | Disable or contain |
| --- | --- | --- | --- |
| Python dependency install | User runs `install.bat` (or `.venv\Scripts\python.exe -m pip install -r requirements.txt`) (outside app code) | First install or dependency upgrades. | Offline wheels / private index; finish install before enabling a firewall block. |
| Qwen CLI download | `app/model_manager.py`: `QWEN_MODEL_URL` (~lines 33–36, default `https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip`); `QWEN_MODEL_SIZE = 1_951_570_656` (line 37); `QWEN_MODEL_SHA256` (line 38); `urllib.request.urlopen` (lines 244–245); install entrypoints `download_qwen` / `download` (lines 345–453) | Only when the user runs `.venv\Scripts\python.exe -m app.download_models qwen` (or `download("qwen")`) and the three files are not already complete. | Download first, then block outbound; do not run the downloader while blocked. `FLYMEETING_QWEN_MODEL_URL` may override the URL (you must keep the hash consistent yourself). |
| FunASR CLI download | `app/model_manager.py`: `_download_funasr` (lines 310–322) calls `modelscope.hub.snapshot_download.snapshot_download`; revision from `app/funasr_config.py` `MODEL_REVISION` (default `v2.0.5`) | Only for `funasr_standard` / `funasr_contextual` CLI downloads when cache is incomplete. Also pulls the punctuation model. | Same as above; inference does not auto-repair a missing cache. |
| Whisper CLI download | `app/model_manager.py`: `_download_whisper` (lines 325–342) calls `faster_whisper.utils.download_model` | Only for `.venv\Scripts\python.exe -m app.download_models whisper` when the target tree is incomplete. | Same as above. |
| FunASR inference cache resolve | `app/download_models.py`: `get_model_cache_path` (lines 45–56) only checks local `~\.cache\modelscope\...`; missing → `FileNotFoundError`, **no** `snapshot_download`. Callers: `app/funasr_server.py` ~lines 126, 201, 249. | When engine is FunASR at load time. Complete cache ⇒ offline. | Install via CLI first. |
| Whisper engine init | `app/whisper_server.py`: `initialize` (~lines 137–157) tries `WhisperModel(..., local_files_only=...)` with `True` then `False`; `False` may hit Hugging Face (~3GB) | Only when `asr.engine` is `whisper` and local files are incomplete. | Install Whisper via CLI first; outbound block hard-stops the online fallback. Stricter: `HF_HUB_OFFLINE=1`. |
| Indirect library capability | Internals of `modelscope`, `huggingface_hub`, `faster-whisper` | Only when upper layers invoke download APIs or Whisper allows online load. | Pre-install models; optional `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`. |
| Qwen inference | `app/qwen_asr/encoder.py`: local `InferenceSession` (~lines 158–159); `app/qwen_asr/llama.py`: local GGUF `llama_model_load_from_file` (~lines 466–468) | With files on disk, **no** HTTP downloader or remote model id on this source path. | Use local paths; process-wide guarantee still via firewall. |
| Optional MP3 export | `main.py` spawns local `ffmpeg` on user export | Unrelated to ASR inference. | No need to block ffmpeg for ASR; assess separately if required. |

This table reports **capability**, not proof that every network-capable function runs. Offline inference depends on **CLI-installed models** and on not triggering Whisper’s online fallback with a broken cache.

## Pinned Qwen package fingerprint

| Field | Value |
| --- | --- |
| URL (overridable via `FLYMEETING_QWEN_MODEL_URL`) | `https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip` |
| Size (bytes) | `1951570656` |
| SHA-256 | `f40040fe62a5ef0c09f8699fdbcb30f18bb8ae2bcd515ed4954e1f62b8b0e88f` |
| Install root | `%PUBLIC%\FlyModels\qwen3-asr-1.7b\` (typically `C:\Users\Public\FlyModels\qwen3-asr-1.7b\`); legacy `Qwen3-ASR\` is recognized read-only for one compatibility cycle |

Source: `QWEN_MODEL_*`, `_download_file`, and `download_qwen` in `app/model_manager.py`.

## Optional Windows Firewall block

Flymeeting **uses a project `.venv`** created by `install.bat`. Launchers call `.venv\Scripts\python.exe` / `pythonw.exe` (`start_meeting.bat`, `start_meeting_hidden.vbs`). On Windows those venv entry points are **venvlauncher stubs** that spawn the **base** interpreter as a child process—the process that actually runs code and opens network connections is still the base `python.exe` / `pythonw.exe`. Outbound firewall rules must therefore target `python.exe` and `pythonw.exe` under the **base Python install** (from `sys.base_prefix`), **not** the stub under `.venv\Scripts\`.

Side effect: a rule matched on the base interpreter path also affects **every other program** that uses the same base Python install, not only Flymeeting.

### Find the base Python install

```powershell
.\.venv\Scripts\python.exe -c "import sys; print(sys.base_prefix)"
```

(If `.venv` is not ready yet, `py -3.12 -c "import sys; print(sys.base_prefix)"` resolves the same base install used to create the venv.)

Block both `python.exe` and `pythonw.exe` in that directory. Hidden launch uses the windowless interpreter, so **`pythonw.exe` is required**.

### Create two outbound rules with `wf.msc`

1. Finish dependency install and CLI model downloads.
2. Run the command above and record the base directory.
3. Win+R → `wf.msc` → **Outbound Rules** → **New Rule...** → **Program**.
4. Select `<base Python directory>\python.exe` → **Block the connection** → apply to the needed profiles → name and finish.
5. Repeat for `pythonw.exe`.

Administrator rights are required.

### Verify

```powershell
.\.venv\Scripts\python.exe -c "import urllib.request; urllib.request.urlopen('https://example.com', timeout=10)"
```

Expect failure (often WinError 10013). If it succeeds, recheck paths and enabled state.

Then start Flymeeting and confirm an already-installed model can still transcribe non-sensitive test input.

## Operating sequence: install first, lock afterward

Do not enable the block during `install.bat` / `pip install` or `.venv\Scripts\python.exe -m app.download_models ...`. Install and successfully run the selected engine first, then enable the rules. Temporarily disable them when updating dependencies or models.

Blocking base `python.exe` / `pythonw.exe` affects **every program** using that Python installation, not only Flymeeting.

## Scope limits of the block

- Rules apply to processes started from base `python.exe` / `pythonw.exe`; native DLLs loaded inside that process are covered.
- Separate non-Python executables (e.g. user-supplied `ffmpeg.exe`) are outside these rules.
- After changing the Python install path, rerun `sys.base_prefix` and update both rules.
- Rules stop data transfer, not DNS: the system DNS Client may still query the target domain. Map download domains to `127.0.0.1` in `hosts` or block at the resolver if that trace must also be prevented.

## Logging privacy

Application logs (`%LOCALAPPDATA%\Flymeeting\logs\flyping_meeting.log` by default, or `{data_root}\logs\` when `data_root` is set) record lengths, paths, device names, and rule names—**not** transcript body text or dictionary entries (see logging conventions in the main program and `app/text_rules.py`). Network controls do not replace careful log review before sharing.
