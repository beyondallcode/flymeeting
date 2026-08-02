# 网络行为审计

Flymeeting 的语音识别使用本地模型文件。选定的模型安装完成后，**默认 Qwen3-ASR 推理路径不需要任何网络服务**。本文档中的防火墙措施是为有更高隐私要求的用户提供的可选纵深防御。

本审计覆盖 `requirements.txt` 锁定的直接依赖版本，以及本仓库源码中可定位的联网调用点。审计区分「推理」与「安装」：命令行模型下载与部分引擎在缓存缺失时的回退逻辑是有意保留联网能力的。

与前作 Flyping 的差异（勿照抄前作条目）：本仓**没有** VAD 上屏关口独立下载模块（无 `vad_gate.py`）；FunASR 运行时通过 `get_model_cache_path` **只读本地缓存**，缺失时抛错并提示用户先跑 CLI，**不会在推理路径自动 `snapshot_download`**。

## 范围与方法

审计基于仓库源码静态检索（`urllib` / `urlopen` / `snapshot_download` / `download_model` / `https://` / `local_files_only` 等），并对照 `requirements.txt` 中的：`funasr_onnx==0.4.2`、`modelscope==1.30.0`、`faster-whisper==1.2.1`、`onnxruntime==1.24.4`、`gguf==0.19.0`。

未打开任何热词词典、替换词典或用户录音。

可复现的静态步骤：

1. 用 `install.bat` 将 `requirements.txt` 安装到项目 `.venv`（或 `.venv\Scripts\python.exe -m pip install -r requirements.txt`）。
2. 在仓库内搜索：`rg -n "urlopen|snapshot_download|download_model|local_files_only|https://" app main.py`。
3. 对照下文表格中的文件与行号（行号随代码变更可能漂移，升级后请重扫）。

## 权重文件盘点与反序列化风险

| 模型或组件 | Flymeeting 使用的权重文件 | 格式与可执行反序列化风险评估 |
| --- | --- | --- |
| FunASR Paraformer 标准版 | `model_quant.onnx`（或 `model.onnx`） | ONNX protobuf 计算图，不是 Python pickle。 |
| FunASR 热词版 Paraformer | 上表文件加 `model_eb_quant.onnx`（或 `model_eb.onnx`） | ONNX protobuf。 |
| FunASR 标点模型 | `model_quant.onnx`（或 `model.onnx`） | ONNX protobuf。 |
| FunASR FSMN VAD（可选，环境变量开启时） | `model_quant.onnx`（或 `model.onnx`） | ONNX protobuf；本仓 CLI 下载器默认不装 VAD，仅当配置启用且本地已有缓存时加载。 |
| Qwen3-ASR 1.7B Q5_K | `qwen3_asr_encoder_frontend.onnx`、`qwen3_asr_encoder_backend.onnx`、`qwen3_asr_llm.gguf` | 两个 ONNX 图 + GGUF；下载 ZIP 做大小与 SHA-256 校验，解压成员白名单。 |
| Belle faster-whisper large-v3 中文标点 | `model.bin` 及分词器等 | CTranslate2 二进制，不是 PyTorch pickle。 |

当前清单未选用 `.pt` / `.pth` / `.ckpt` / `.safetensors` 等 pickle 权重。`app/qwen_asr/bin/` 下的 DLL / `llama-quantize.exe` 是可执行运行库，不是权重文件。

## 联网调用点与控制方法

| 组件 | 具备联网能力的位置（本仓库） | 何时会被触达 | 禁用或遏制方法 |
| --- | --- | --- | --- |
| 安装 Python 依赖 | 用户执行 `install.bat`（或 `.venv\Scripts\python.exe -m pip install -r requirements.txt`）（不在应用源码内） | 首次安装或升级依赖时。 | 离线 wheel / 内网镜像；装完再启用防火墙。 |
| Qwen CLI 下载 | `app/model_manager.py`：`QWEN_MODEL_URL`（约 33–36 行，默认 `https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip`）；`QWEN_MODEL_SIZE = 1_951_570_656`（37 行）；`QWEN_MODEL_SHA256`（38 行）；`urllib.request.urlopen`（244–245 行）；安装入口 `download_qwen` / `download`（345–453 行） | 仅当用户运行 `.venv\Scripts\python.exe -m app.download_models qwen`（或等价调用 `download("qwen")`）且本地尚无完整三文件。 | 先完成下载再封锁出站；封锁期间不要执行下载命令。可用环境变量 `FLYMEETING_QWEN_MODEL_URL` 覆盖 URL（仍应自行保证哈希一致）。 |
| FunASR CLI 下载 | `app/model_manager.py`：`_download_funasr`（310–322 行）调用 `modelscope.hub.snapshot_download.snapshot_download`；revision 来自 `app/funasr_config.py` 的 `MODEL_REVISION`（默认 `v2.0.5`） | 仅当用户运行 `.venv\Scripts\python.exe -m app.download_models funasr_standard` 或 `funasr_contextual` 且缓存未就绪。会额外下载标点模型。 | 同上；装完后推理路径不自动补下。 |
| Whisper CLI 下载 | `app/model_manager.py`：`_download_whisper`（325–342 行）调用 `faster_whisper.utils.download_model` | 仅当用户运行 `.venv\Scripts\python.exe -m app.download_models whisper` 且目标目录无可用模型。 | 同上。 |
| FunASR 推理缓存解析 | `app/download_models.py`：`get_model_cache_path`（45–56 行）只检查本地 `~\.cache\modelscope\...`；缺失则 `FileNotFoundError`，**不**调用 `snapshot_download`。调用方：`app/funasr_server.py` 约 126、201、249 行。 | 引擎为 FunASR 且启动加载时。本地齐全则纯离线。 | 先用 CLI 装好；不要依赖运行时自动下载。 |
| Whisper 引擎初始化 | `app/whisper_server.py`：`initialize`（约 137–157 行）对 `WhisperModel(..., local_files_only=...)` 先 `True` 后 `False`；`False` 时允许 Hugging Face 补全约 3GB | 仅当 `asr.engine` 为 `whisper` 且本地模型不完整时。 | 先用 CLI 装好 Whisper；装完后出站封锁可硬拦回退下载。更严可设 `HF_HUB_OFFLINE=1`。 |
| 依赖库能力（间接） | `modelscope`、`huggingface_hub`、`faster-whisper` 等包内部含 HTTP 客户端 | 仅当上层调用下载 API 或 Whisper 允许在线加载时。 | 推理前装齐模型；可选 `HF_HUB_OFFLINE=1`、`HF_HUB_DISABLE_TELEMETRY=1`。 |
| Qwen 推理 | `app/qwen_asr/encoder.py`：本地路径 `InferenceSession`（约 158–159 行）；`app/qwen_asr/llama.py`：本地 GGUF `llama_model_load_from_file`（约 466–468 行） | 模型文件已在磁盘时，源码路径上**未发现** HTTP 下载或远程模型 ID。 | 使用本地路径；进程级保证仍靠防火墙。 |
| 可选 MP3 导出 | `main.py` 通过本机 `ffmpeg` 子进程转码（用户点击导出时） | 与 ASR 推理无关；ffmpeg 本身一般不联网。 | 不需要为推理封锁 ffmpeg；若对子进程也敏感可单独评估。 |

以上报告的是「能力」，不是「每个具备联网能力的函数每次都会运行」。推理不联网的结论依赖于：**已用 CLI 装好所选模型**，且未在 Whisper 缓存残缺时触发在线回退。

## 固定 Qwen 包指纹（本仓锁定）

| 项 | 值 |
| --- | --- |
| URL（默认可被 `FLYMEETING_QWEN_MODEL_URL` 覆盖） | `https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip` |
| 大小（字节） | `1951570656` |
| SHA-256 | `f40040fe62a5ef0c09f8699fdbcb30f18bb8ae2bcd515ed4954e1f62b8b0e88f` |
| 落点 | `%PUBLIC%\FlyModels\qwen3-asr-1.7b\`（通常即 `C:\Users\Public\FlyModels\qwen3-asr-1.7b\`）；旧名 `Qwen3-ASR\` 在一个兼容周期内只读互认 |

源码：`app/model_manager.py` 中 `QWEN_MODEL_*` 与 `_download_file` / `download_qwen`。

## 可选的 Windows 防火墙封锁

Flymeeting **使用项目内 `.venv`**（由 `install.bat` 创建）。启动脚本调用 `.venv\Scripts\python.exe` / `pythonw.exe`（见 `start_meeting.bat`、`start_meeting_hidden.vbs`）。在 Windows 上，这些 venv 入口是 **venvlauncher 存根**，运行时会**派生基础解释器作为子进程**——真正执行代码并打开网络连接的是基础 `python.exe` / `pythonw.exe`。因此出站防火墙规则**必须**指向**基础 Python 安装**下的 `python.exe` 与 `pythonw.exe`（用 `sys.base_prefix` 定位），**不要**指向 `.venv\Scripts\` 下的存根。

副作用：按基础解释器路径匹配的规则，也会影响**同一基础 Python 安装下的所有其他程序**，而不仅是 Flymeeting。

### 找到基础 Python 安装

```powershell
.\.venv\Scripts\python.exe -c "import sys; print(sys.base_prefix)"
```

（若 `.venv` 尚未就绪，可用 `py -3.12 -c "import sys; print(sys.base_prefix)"`，结果与创建该 venv 时使用的基础安装相同。）

应封锁该目录中的 `python.exe` 与 `pythonw.exe`。隐藏启动使用无窗口解释器，故 **`pythonw.exe` 不可省略**。

### 用 `wf.msc` 建立两条出站规则

1. 先完成依赖安装与所选模型的 CLI 下载。
2. 运行上面的命令，记下基础安装目录。
3. Win+R → `wf.msc` → **出站规则** → **新建规则...** → **程序**。
4. 选择 `<基础 Python 目录>\python.exe` → **阻止连接** → 应用到所需配置文件 → 命名完成。
5. 对 `pythonw.exe` 重复一遍。

需要管理员权限。

### 验证规则

```powershell
.\.venv\Scripts\python.exe -c "import urllib.request; urllib.request.urlopen('https://example.com', timeout=10)"
```

预期失败（常见为 WinError 10013）。成功则规则未生效，请复查路径与启用状态。

然后启动 Flymeeting，确认已安装的模型仍能完成非敏感测试转写。

## 使用节奏：先安装，后上锁

不要在 `install.bat` / `pip install` 或 `.venv\Scripts\python.exe -m app.download_models ...` 期间启用封锁。先装好并成功跑通所选引擎，再启用规则。更新依赖或模型时临时禁用规则，完成后再启用。

封锁基础 `python.exe` / `pythonw.exe` 会影响**该 Python 安装下所有程序**的出站联网，而不仅是 Flymeeting。

## 封锁的边界

- 规则作用于以基础 `python.exe` / `pythonw.exe` 启动的进程；进程内加载的原生 DLL（如 Qwen 运行库）的套接字归属该进程，一并覆盖。
- 独立非 Python 可执行文件（例如用户自行安装的 `ffmpeg.exe`）不在上述规则内。
- 更换 Python 安装路径后必须重跑 `sys.base_prefix` 并更新规则。
- 规则拦住数据传输，不拦 DNS：系统 DNS Client 仍可能查询目标域名。若也要杜绝解析痕迹，可在 `hosts` 中映射相关下载域或在解析层封锁。

## 与日志隐私

应用日志（默认 `%LOCALAPPDATA%\Flymeeting\logs\flyping_meeting.log`；若配置了 `data_root` 则为 `{data_root}\logs\`）记录字数、路径、设备名、规则名等元数据，**不记录转写正文或词库词条**（见主程序与 `app/text_rules.py` 的日志约定）。网络审计与日志审计是正交的：出站封锁不替代日志习惯。
