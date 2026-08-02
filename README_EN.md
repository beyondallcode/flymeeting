# Flymeeting

[中文](README.md)

> Current release: Windows developer preview **v0.2.0 series** — get the newest build from [Releases](https://github.com/beyondallcode/flymeeting/releases/latest). Success means a stranger can install from scratch, download a model, and finish one real transcription session. Data locations and optionality: see **Data and security** below. macOS is out of scope for this release.

Flymeeting is a Windows meeting transcription tool: capture system loopback or a microphone, run local ASR, type the result at the current caret, and control the session from a non-activating floating bar.

The default engine is Qwen3-ASR. The main window **Recognition model** dropdown switches FunASR (standard / contextual), Whisper, and Qwen; **Model manager…** supports on-demand download, progress, and delete. The main window also has **Dictionary** and **Hotkeys** panels. CLI download and `--status` remain available.

## Features

- Local ASR after models are ready—no meeting audio upload for recognition
- Text injection at the caret; the floating bar does not steal focus on click
- WASAPI loopback and microphone, switchable mid-session
- WAV recording and Markdown transcripts are off by default; opt in before start
- Private hotwords, per-engine replacements, optional phoneme correction
- On-demand download for four models via UI or CLI; once installed, shared machine-wide (see below)

## Model selection

| Model | Author notes (field use) | Approx. download | Best for | Download command | Install location |
| --- | --- | ---: | --- | --- | --- |
| FunASR fast/small | Smallest footprint, smooth on CPU; weaker hotword/replacement correction than contextual | ~230MB | Low-end PCs, everyday Chinese | `.venv\Scripts\python.exe -m app.download_models funasr_standard` | ModelScope user cache (`~\.cache\modelscope\...`); download once, machine-wide |
| FunASR contextual | Stronger hotword/replacement correction; overall accuracy a bit above Whisper | ~900MB | Names and jargon with a custom dictionary | `.venv\Scripts\python.exe -m app.download_models funasr_contextual` | Same ModelScope user cache; download once, machine-wide |
| Whisper multilingual | Broadest language coverage; pure Chinese accuracy below the others | ~3GB | Foreign / mixed-language content | `.venv\Scripts\python.exe -m app.download_models whisper` | Default project `models\whisper\` (or `asr.whisper.model_dir` / public dir); framework cache layout; download once, machine-wide |
| Qwen3-ASR accuracy-first | Best Chinese and CN/EN mix accuracy when resources allow (author’s daily primary) | ~2GB | Highest Chinese accuracy; discrete GPU preferred | `.venv\Scripts\python.exe -m app.download_models qwen` | Machine-wide `C:\Users\Public\FlyModels\qwen3-asr-1.7b\`; download once, machine-wide |

Notes above come from months of author daily use; microphones and accents differ. Meeting capture and dictation share the same engines, so the ranking still applies.

Status only (no download):

```powershell
.\.venv\Scripts\python.exe -m app.download_models --status
```

**Preferred: switch in the main window.** Choosing a recognition model stops the current engine, loads the new one, and writes `config.json` (stop transcription first if a session is active). The dictionary panel follows to that engine’s tables; the phoneme table is engine-independent. You can still hand-edit `config.json` (copied from `config.example.json`):

| Choice | `asr.engine` | Other |
| --- | --- | --- |
| Qwen3-ASR | `"qwen"` | Default; optional `asr.qwen.model_dir` |
| Whisper | `"whisper"` | Optional `asr.whisper.model_dir` |
| FunASR standard | `"funasr"` | `"model_variant": "standard"` |
| FunASR contextual | `"funasr"` | `"model_variant": "contextual"` |

Selecting an uninstalled model is blocked and opens **Model manager…** — **no silent background downloads**. External model directories are detached only, never deleted by the app.

Released models use **pinned** versions—no silent chase of upstream “latest”. The Qwen downloader locks the CapsWriter-Offline **Q5_K** zip: **fixed URL, fixed size (1 951 570 656 bytes), and fixed SHA-256** (`QWEN_MODEL_URL` / `QWEN_MODEL_SIZE` / `QWEN_MODEL_SHA256` in `app/model_manager.py`). Failed checks delete corrupt temps and error out. FunASR uses the revision declared in `funasr_config`; Whisper uses the Hugging Face model id and revision locked in code.

## Relationship to Flyping

1. **Standalone**: Flymeeting does not require Flyping to be installed.
2. **Shared Qwen weights when both are installed (~2GB saved)**: the canonical shared folder is `C:\Users\Public\FlyModels\qwen3-asr-1.7b\`. For one compatibility cycle Flymeeting also recognizes the legacy `Qwen3-ASR\` folder read-only. Existing legacy weights stay in place: no copy, move, re-download, or automatic deletion. Use `asr.qwen.model_dir` when Flyping stores the same three files elsewhere.
3. **Shared dictionary**: both products use the same JSON field layout (`hotwords`, `hotwords_whisper`, `hotwords_phoneme`, `replacements` / `replacements_whisper` / `replacements_qwen`, …). Point Flymeeting `dictionary.path` at the same file as Flyping to maintain one lexicon for both.

## Environment and hardware

- Windows 10/11 64-bit
- Python 3.12 64-bit ([python.org](https://www.python.org/downloads/); tick **Install launcher for all users** during setup, and do not use the Microsoft Store build)
- Git (optional — you can install without it; see the ZIP option in step 1)

Dependencies and runtime both use a **project-local** `.venv` created by `install.bat`. Packages are **not** installed into system Python, so the pinned `numpy==1.26.4` will not downgrade other apps on your machine. Confirm you have **64-bit Python 3.12** and the Windows launcher `py`:

```powershell
py -0
py -3.12 --version
```

`py -0` lists what the Windows Python Launcher can see. `install.bat` uses `py -3.12` **only to create** `.venv`; afterward `pip`, model downloads, and launchers always use `.venv\Scripts\python.exe` and **never** fall back to system `python` or the Microsoft Store alias.

Qwen3-ASR defaults to Vulkan GPU acceleration; first load and warm-up take time. On CPU-only machines set `asr.qwen.llm_use_gpu` to `false` after creating `config.json` (much slower).

## Install

### 1. Get the source (either way)

**Option A: download a ZIP (no Git needed)**

On the GitHub page click **Code → Download ZIP** and extract it anywhere. **Note:** enter the folder that directly contains `install.bat` — the archive may nest one extra folder of the same name.

**Option B: clone with Git**

On the GitHub page click **Code**, copy the HTTPS URL, then:

```powershell
git clone <HTTPS URL from the Code button on this page> Flymeeting
cd Flymeeting
```

Both give the same layout. Run later commands from this project root (where `README.md`, `requirements.txt`, and `start_meeting.bat` live).

### 2. Dependencies

Double-click `install.bat` in the project root, or in PowerShell:

```powershell
.\install.bat
```

It checks for 64-bit Python 3.12, creates `.venv` in the project, installs `requirements.txt` into that environment, and runs a smoke check. Output is written to `install.log` in the same folder, overwritten on each run.

> **Review `install.log` before sharing it.** It contains your project path, your Python installation path (which usually includes your Windows username), and the pip index and proxy in use. Strip anything you do not want public before pasting it into an issue or handing it to someone for troubleshooting. The file is in `.gitignore` and is never committed.

First install may take a while. On failure, read the full console output and `install.log`—not only the last line. Do **not** install `torch`; it conflicts with the bundled Qwen llama.cpp OpenMP runtime. Do **not** run system `python -m pip install -r requirements.txt`, which can pollute global NumPy.

Environment problems the script can detect but **cannot fix for you** (self-help / IT):

- Corporate HTTPS proxy / MITM certificates causing `pip` SSL failures
- A custom pip index that lacks the required package versions or wheels
- Antivirus blocking `.venv` creation or writes—add an exclusion for the project folder, delete `.venv`, and rerun `install.bat`

### 3. Download Qwen3-ASR (default engine)

From the project root, **after step 2** (the downloader needs packages inside `.venv`):

```powershell
.\.venv\Scripts\python.exe -m app.download_models qwen
```

About 1.9 GB from the [CapsWriter-Offline Models release](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models). The downloader verifies size and SHA-256, then **flattens** the three files into:

```text
C:\Users\Public\FlyModels\qwen3-asr-1.7b\
├── qwen3_asr_encoder_frontend.onnx
├── qwen3_asr_encoder_backend.onnx
└── qwen3_asr_llm.gguf
```

Interrupted downloads resume on the same command; failed verification removes corrupt temps.

Manual install is possible from the release (asset names often include `q5_k`). Only these three filenames are accepted, **flat** under `qwen3-asr-1.7b\` (no nested `Qwen3-ASR-1.7B\` folder). Project path `models\qwen3-asr-1.7b\` also works; legacy `Qwen3-ASR\` is read-only compatibility.

Lookup order:

1. `config.json` `asr.qwen.model_dir` (skip if empty)
2. `C:\Users\Public\FlyModels\qwen3-asr-1.7b\`
3. Project `models\qwen3-asr-1.7b\`
4. Legacy `Qwen3-ASR\` compatibility (reuse only; never moved or deleted)

Upstream Qwen raw weights are not a drop-in for these ONNX + GGUF files.

Other engines: see **Model selection**; once downloaded, just pick it in the main window's **Recognition model** dropdown — no config edit, no restart.

### 4. Local config (`install.bat` already created it — usually nothing to do)

`install.bat` in step 2 creates `config.json` from `config.example.json` when it is missing, and prints the path on completion. **If you saw that line, this step is already done — skip to step 5.**

Only create it by hand if you skipped `install.bat` and set the environment up yourself:

```powershell
Copy-Item .\config.example.json .\config.json
```

If `config.json` is missing, startup reports it and tells you how to fix it. If step 3 installed into the public directory, you usually need no path edits.

`config.json` is private and gitignored—do not commit it.

### 5. Private dictionary (optional)

You can skip this at install time. After launch, the main-window **词库 / Dictionary** control creates `%USERPROFILE%\FlyVocab\dictionary_local.json` from the public template if needed; edits apply on the **next** session start.

Or create manually:

```powershell
New-Item -ItemType Directory -Force "$HOME\FlyVocab"
Copy-Item .\dictionary_local.example.json "$HOME\FlyVocab\dictionary_local.json"
```

Follow the `_说明` / notes field inside the file. Default Qwen mainly uses `hotwords` and `replacements_qwen`. Override location with `dictionary.path`. Never commit a private dictionary.

### 6. Launch

**Source / development tree** (after `install.bat`, with `.venv` present), from the project root:

```powershell
.\start_meeting.bat
```

| Entry | Role |
| --- | --- |
| `start_meeting_hidden.vbs` | **Daily default (no console)**: failures show a dialog and append `%LOCALAPPDATA%\Flymeeting-launcher.log` |
| `start_meeting_diagnostic.bat` / `start_meeting.bat` | **Diagnostic entry**: black console with full errors; preferred for development and troubleshooting |

Launchers use only `.venv\Scripts\python.exe` (hidden launch uses `pythonw.exe`) and **never** fall back to system Python. If they report a missing virtual environment, run `install.bat` first.

- Console launch failed: read the full black window.
- Hidden launch “double-click does nothing”: open `%LOCALAPPDATA%\Flymeeting\logs\flyping_meeting.log` (a development tree may use `%LOCALAPPDATA%\Flymeeting-dev\` — see **Data and security**). Paste the path into File Explorer.
- Status bar “model init failed”: revisit step 3.

> **Release packages** (slot installs without `install.bat`) use a versioned runtime (`RUNTIME_ID.txt` + `..\runtimes\...`), not the project `.venv`. Stable default data root is `%LOCALAPPDATA%\Flymeeting\`.

## Usage

1. Wait until the status bar shows: `就绪。选择设备后点“开始转写”。` A floating bar appears when the model is ready.
2. If device lists are empty, click refresh and check Windows mic/recording permissions.
3. Pick loopback and/or mic. Optional saves (both off by default):
   - `开始时录音 (WAV)`: record WAV from session start
   - `保存转写文稿 (MD)`: save a Markdown transcript for the session
4. **Place the caret in the target input** (document or chat) before starting. Text is typed at the caret.
5. Click start; the main window minimizes; use the floating bar for the session.

Floating bar:

- Directory: open this session’s or default save folder under the data root (see **Data and security** below)
- Microphone: sole source toggle; green highlight means mic is active (otherwise loopback)
- Pause / resume transcription (recording continues if on)
- Start / stop WAV only
- Stop all: end the session

WAV/MD checkboxes are read once at start. Saved files go under `{data_root}\records\YYYY-MM-DD\`, named by start time.

## Hotkeys

Edit `hotkeys` in `config.json`:

```json
{
  "hotkeys": {
    "switch_source": "ctrl+alt+m",
    "discord_sync": "ctrl+shift+m",
    "toggle_pause": "ctrl+shift+p",
    "stop_all": ""
  }
}
```

- `switch_source`: toggle loopback ↔ microphone
- `discord_sync`: same toggle only when Discord is the foreground process
- `toggle_pause`: pause/resume transcription
- `stop_all`: end session; empty string = do not register

**Preferred: the main window's Hotkeys button.** Fill in the fields and click **Apply now** — no restart. Duplicates among the four are rejected, and a failed registration (usually another app owns the combo) is reported on the spot. Hand-editing `config.json` still works but needs a restart.

Syntax follows the `keyboard` package (e.g. `ctrl+alt+k`, `ctrl+shift+f10`). If hotkeys never fire, try running elevated or pick an unused combo.

## Syncing with voice apps

You can share one mute/unmute combo with Discord, Teams, Feishu, Zoom, etc.: set that app’s toggle-mute shortcut to the same string as Flymeeting `switch_source`.

Example with `ctrl+alt+m`:

1. In the voice app, set toggle mute/talk to `ctrl+alt+m`.
2. In Flymeeting, click **Hotkeys**, set **Switch source** to `ctrl+alt+m`, and click **Apply now**.
3. Start on system loopback.
4. Press once: app unmutes and Flymeeting switches to mic.
5. Press again: app mutes and Flymeeting returns to loopback.

Use **toggle** shortcuts, not push-to-talk. Avoid combos already claimed by other software.

## Export MP3

Requires WAV for this session under `{data_root}\records\YYYY-MM-DD\`. After stop, **导出MP3** becomes available.

Download [gyan.dev FFmpeg Windows essentials](https://www.gyan.dev/ffmpeg/builds/) (`ffmpeg-release-essentials.zip`), copy `bin\ffmpeg.exe` to:

```text
<project>\tools\ffmpeg.exe
```

Or put `ffmpeg.exe` on `PATH`. FFmpeg is not shipped; missing ffmpeg fails export with a clear path hint. Transcription and WAV still work without it.

## Data and security

> Where data lives, what you can change, whether anything goes online, and whether logs store meeting text. Full network call sites: [`security/NETWORK_AUDIT.md`](security/NETWORK_AUDIT.md).

### Local-first

- Capture, inference, text rules, and caret injection stay **on-device**. Meeting audio and recognized text are not sent to a cloud ASR service.
- WAV recording and Markdown transcripts are **off by default**; they are written only if you opt in before start.
- Private dictionaries, config, and logs are not uploaded automatically. Redact `install.log` or diagnostic logs before sharing them.

### Locations and optionality

Defaults below are for a **stable** everyday install. Source development trees and **candidate** builds use separate data roots so work never touches daily data (see **Runtime profiles**).

| Data | Default location | Optional? | Notes |
| --- | --- | --- | --- |
| **ASR models** | `C:\Users\Public\FlyModels\` (shared with Flyping; download once) | **Yes**: `asr.qwen.model_dir` / `asr.whisper.model_dir` in `config.json` | **Lookup order**: ① config path → ② shared `FlyModels\<name>` → ③ app `models\<name>` (candidate skips ③). FunASR lands in the ModelScope user cache `~\.cache\modelscope\...`, not under `FlyModels` |
| **Private dictionary** | `%USERPROFILE%\FlyVocab\dictionary_local.json` | **Yes**: `dictionary.path` or `FLYMEETING_DICTIONARY_PATH` | Same field layout as Flyping—can point both products at one file. Candidate / development profiles **force** `{data_root}\dictionary_local.json` (fail-closed; no shared vocab path) |
| **Recordings (WAV)** | `{data_root}\records\YYYY-MM-DD\` | **Opt-in**: off by default; check “record on start” | Independent of the transcript switch |
| **Transcripts (MD)** | Session files with WAV under `records\YYYY-MM-DD\`; fallback `{data_root}\transcripts\` | **Opt-in**: off by default | Independent of recording |
| **Logs** | `{data_root}\logs\` (e.g. `flyping_meeting.log`) | Moves with `data_root`; fixed child name | Metadata only (see below) |
| **Config `config.json`** | Stable: `%LOCALAPPDATA%\Flymeeting\config.json` | Bound to the profile data root; **never commit** | Source `install.bat` may also drop a template under the project root; **runtime uses the profile-bound data root** |
| **Data root** | `%LOCALAPPDATA%\Flymeeting\` | **Yes**: `data_root` in config (`%VAR%` and `~` allowed) | Fixed children `logs` / `records` / `transcripts` (plus state/temp, …)—**not split across drives**; changing `data_root` moves the whole tree |

```text
%LOCALAPPDATA%\Flymeeting\          ← default data_root (stable)
  config.json
  logs\
  records\YYYY-MM-DD\               ← opt-in WAV / session MD
  transcripts\                      ← MD fallback when no session path
```

Paste `%LOCALAPPDATA%\Flymeeting` into File Explorer. Main-window “open save folder” / floating-bar directory control open `records` (or the session day folder).

Custom root example:

```json
{
  "data_root": "D:\\FlymeetingData"
}
```

### Shared models with Flyping

The three Qwen3-ASR files match Flyping and default to:

```text
C:\Users\Public\FlyModels\qwen3-asr-1.7b\
  qwen3_asr_encoder_frontend.onnx
  qwen3_asr_encoder_backend.onnx
  qwen3_asr_llm.gguf
```

Download once, reuse from either product (~2GB saved). Or set `asr.qwen.model_dir` to an existing folder. **Note:** current Flyping may not yet auto-read the public `FlyModels` tree (see Flyping docs); the reliable direction is “Flymeeting reuses Flyping’s files”.

### Model download sources (user-initiated only)

| Engine | Source | Pinning |
| --- | --- | --- |
| **Qwen3-ASR** | GitHub [CapsWriter-Offline Models](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models) Q5_K zip | Fixed URL, size (1 951 570 656 bytes), SHA-256; failed checks delete temps |
| **FunASR** (standard / contextual) | ModelScope (`funasr_config` revision, default `v2.0.5`) | CLI / model manager only; inference path does **not** auto `snapshot_download` |
| **Whisper** | Hugging Face `XA9/Belle-faster-whisper-large-v3-zh-punct` (revision pinned in code) | Incomplete local files may allow online fill-in; fully cached runs offline |

Selecting an uninstalled model is blocked and opens **Model manager…** — **no silent background downloads**.

### Log redaction (since v0.1.3)

Logs record lengths, rule names, device names, timings, path shapes—**not** transcript body or dictionary entries. Audio paths and some exception text are redacted; llama.cpp INFO/DEBUG is off by default. Redact before sharing; **do not** paste logs into public issues. `install.log` contains local paths and often your Windows username.

### Cloud sync / OneDrive

- **Do not** set `data_root` to OneDrive, iCloud, or other cloud-synced folders—recordings and transcripts would upload, and sync conflicts can corrupt files.
- If creating data directories fails, the error message asks you to check write access and warns against cloud-synced roots.
- `install.bat` warns if the project path appears under OneDrive (sync can break installs).

### Runtime profiles

| Profile | How entered | Default data root | Default dictionary |
| --- | --- | --- | --- |
| **stable** | Release tree without `.git` / dev markers | `%LOCALAPPDATA%\Flymeeting` | `~\FlyVocab\dictionary_local.json` |
| **development** | `.git`, `.flymeeting-development`, or (launcher) `install.bat` | `%LOCALAPPDATA%\Flymeeting-dev` | `{data_root}\dictionary_local.json` (not shared vocab) |
| **candidate** | `.flymeeting-candidate` present | `%LOCALAPPDATA%\Flymeeting-candidate` | Forced under candidate data root |

Development and candidate **refuse** paths outside their bound roots (fail-closed).

### Manual migration from older builds

If you ran v0.1.0 with data under the project tree (`logs\`, `records\`, `transcripts\`), this release **does not auto-migrate**. Move keepers into the matching subfolders under the new root, then delete the in-repo folders. `.gitignore` still lists those three paths as a safety net.

### Network behavior (summary)

The app reaches the network only for dependency install (`pip`), deliberate model download (sources above), or Whisper with incomplete local files. With models ready, **default Qwen3-ASR inference stays offline**. Day-to-day meetings do not upload audio or recognized text. Full call-site list, weight formats, optional firewall: [`security/NETWORK_AUDIT.md`](security/NETWORK_AUDIT.md) / [`security/NETWORK_AUDIT_CN.md`](security/NETWORK_AUDIT_CN.md).

## Acknowledgements

Thanks to [233stone](https://github.com/233stone) for [vocotype-cli](https://github.com/233stone/vocotype-cli), the foundation of Flyping and of Flymeeting after the split.

Thanks to [HaujetZhao](https://github.com/HaujetZhao) for [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline); Qwen3-ASR integration and phoneme correction draw on that work.

## License

Flymeeting source is released under [GNU General Public License v3.0](LICENSE).

This repository retains [vocotype-cli](https://github.com/233stone/vocotype-cli) lineage brought via Flyping (Apache License 2.0); see [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt).

`app/qwen_asr/` and parts of `app/phoneme_fix/` are ported from CapsWriter-Offline (MIT, Haujet Zhao); see [`app/qwen_asr/LICENSE-CapsWriter-Offline.txt`](app/qwen_asr/LICENSE-CapsWriter-Offline.txt).

Full third-party notices: [`NOTICE`](NOTICE). Third-party files remain under their licenses; remaining Flymeeting code is GPLv3.
