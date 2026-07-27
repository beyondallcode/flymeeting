# Flymeeting

[English](README_EN.md)

> 当前版本：Windows 开发者预览版 v0.1 系列（最新发布版见 [Releases](https://github.com/beyondallcode/flymeeting/releases/latest)，请从那里获取）。完成标准是陌生用户能够从零安装、下载模型并跑通一场转写；免配置安装版将随后提供。macOS 不在本次发布范围内。

Flymeeting 是一款面向 Windows 会议场景的本地语音转写工具：同时支持系统内录与麦克风，把识别结果直接输入当前光标所在窗口，并以不抢焦点的悬浮条控制整场会议。

默认引擎为 Qwen3-ASR。另有 FunASR（小巧 / 热词增强）与 Whisper 可通过命令行下载，并在 `config.json` 的 `asr.engine`（及 FunASR 的 `model_variant`）中切换。v0.1 无图形化模型管理面板；四模型下载与状态查询统一使用命令行。

## 主要特性

- 本地 ASR 转写，模型就绪后无需把会议音频上传到云端
- 识别文字直接上屏，悬浮条点击时不抢走当前窗口焦点
- 支持 WASAPI 系统内录和麦克风，会议中可随时切换音源
- 录音默认不开启，开始前可勾选；转写文稿（MD）同为可选开启
- 支持私人热词、分引擎替换规则和可选音素纠错
- 四模型可按需命令行下载；下载一次后全机共用（见下节）

## 模型选择

| 模型 | 特点（作者实测） | 预计下载 | 适合场景 | 下载命令 | 安装落点 |
| --- | --- | ---: | --- | --- | --- |
| FunASR 小巧快速 | 体积最小、CPU 流畅；热词和替换词的矫正能力弱于热词增强版 | 约 230MB | 低配电脑、日常中文输入 | `.venv\Scripts\python.exe -m app.download_models funasr_standard` | ModelScope 用户级缓存（`~\.cache\modelscope\...`）；下一次、全机共用 |
| FunASR 热词增强 | 热词、替换词矫正比小巧版强；整体准确率也比 Whisper 高一些 | 约 900MB | 人名、专业术语多，依赖自定义词库 | `.venv\Scripts\python.exe -m app.download_models funasr_contextual` | 同上，ModelScope 用户级缓存；下一次、全机共用 |
| Whisper 多语言 | 多语言覆盖最广；纯中文准确率不及其他几个 | 约 3GB | 外语和多语言内容 | `.venv\Scripts\python.exe -m app.download_models whisper` | 默认项目 `models\whisper\`（或配置的 `asr.whisper.model_dir` / 公共目录）；框架缓存形态，下一次、全机共用 |
| Qwen3-ASR 准确率优先 | 中文和中英混说准确率最高，不考虑资源占用时的最优选（作者日常主力） | 约 2GB | 追求中文转写最高准确率，有独显更佳 | `.venv\Scripts\python.exe -m app.download_models qwen` | 机器级共享目录 `C:\Users\Public\FlyModels\Qwen3-ASR\`；下一次、全机共用 |

以上“特点”来自作者数月日常使用的实际体验，不同麦克风和口音下可能有差异，供选择参考。会议转写与键盘听写共用同一套引擎，实测结论同样适用。

查询安装状态（不下载）：

```powershell
.\.venv\Scripts\python.exe -m app.download_models --status
```

切换引擎时编辑 `config.json`（由 `config.example.json` 复制）：

| 选用模型 | `asr.engine` | 其他 |
| --- | --- | --- |
| Qwen3-ASR | `"qwen"` | 默认；可选 `asr.qwen.model_dir` |
| Whisper | `"whisper"` | 可选 `asr.whisper.model_dir` |
| FunASR 小巧 | `"funasr"` | `"model_variant": "standard"` |
| FunASR 热词增强 | `"funasr"` | `"model_variant": "contextual"` |

修改引擎后需重启 Flymeeting。v0.1 不提供主窗口图形化模型面板；图形化选型与进度条计划在后续版本提供。

发布模型采用固定版本策略，不会静默追随上游最新包。Qwen 下载器锁定 CapsWriter-Offline 的 **Q5_K** 压缩包：**固定 URL、固定大小（1 951 570 656 字节）与固定 SHA-256**（`app/model_manager.py` 中的 `QWEN_MODEL_URL` / `QWEN_MODEL_SIZE` / `QWEN_MODEL_SHA256`）。校验失败会删除损坏临时文件并报错。FunASR 通过 ModelScope 拉取 `funasr_config` 中声明的 revision；Whisper 使用代码内锁定的 Hugging Face 模型 id 与 revision。

## 与 Flyping 的关系

1. **独立可用**：Flymeeting 是独立软件，不需要安装 Flyping。
2. **同装时共享 Qwen 模型（约省 2GB）**：两产品使用同一套 Qwen3-ASR 三文件（`qwen3_asr_encoder_frontend.onnx`、`qwen3_asr_encoder_backend.onnx`、`qwen3_asr_llm.gguf`）。若已安装 Flyping 并下载过 Qwen，可在 Flymeeting 的 `config.json` 中把 `asr.qwen.model_dir` 指向 Flyping 的模型目录，无需重复下载；也可把三文件放到 `C:\Users\Public\FlyModels\Qwen3-ASR\` 供 Flymeeting 自动查找。**请如实注意**：当前版本的 Flyping **尚未**读取 `FlyModels` 公共目录，共享方向是「Flymeeting 借用 Flyping 已有模型」（用 `model_dir` 指路），反向（Flyping 自动读公共目录）需等 Flyping 后续版本。
3. **同装时共享词库**：两产品词库 JSON 字段结构相同（`hotwords`、`hotwords_whisper`、`hotwords_phoneme`、`replacements` / `replacements_whisper` / `replacements_qwen` 等）。把 Flymeeting `config.json` 的 `dictionary.path` 指向与 Flyping 同一份词库文件，即可一处维护、两边生效。

## 环境与硬件要求

- Windows 10/11 64 位
- Python 3.12 64 位（[python.org 下载](https://www.python.org/downloads/)，安装时勾选 **Install launcher for all users**；请勿使用微软商店版）
- Git（可选。不装 Git 也能用，见下方第 1 步的 ZIP 方式）

依赖安装与运行都使用**项目内** `.venv`（由 `install.bat` 创建），不会把包装进系统 Python，避免钉死 `numpy==1.26.4` 时降级你本机其它软件。请先确认本机有 **64 位 Python 3.12** 与 Windows 启动器 `py`：

```powershell
py -0
py -3.12 --version
```

`py -0` 会列出 Windows Python Launcher 能找到的所有 Python。`install.bat` 仅用 `py -3.12` **创建** `.venv`；之后 `pip`、模型下载与启动脚本一律使用 `.venv\Scripts\python.exe`，**禁止**回落系统 `python` / 微软商店别名。

Qwen3-ASR 默认使用 Vulkan GPU 加速，首次加载和首次预热需要等待一段时间。如果机器只能使用 CPU，请在创建 `config.json` 后把 `asr.qwen.llm_use_gpu` 改为 `false`；CPU 推理会明显更慢。

## 安装

### 1. 取得源码（两种方式任选）

**方式 A：下载 ZIP（不需要 Git）**

在本 GitHub 页面点击 **Code → Download ZIP**，解压到任意位置。**注意**：解压后请进入含有 `install.bat` 的那一层目录，压缩包可能多套了一层同名文件夹。

**方式 B：用 Git 克隆**

在本 GitHub 页面点击 **Code**，复制 HTTPS 地址，然后在 PowerShell 中运行：

```powershell
git clone <从本页 Code 按钮复制的 HTTPS 地址> Flymeeting
cd Flymeeting
```

两种方式得到的目录结构相同。后续命令都应在这个项目根目录执行，也就是能直接看到 `README.md`、`requirements.txt` 和 `start_meeting.bat` 的目录。

### 2. 安装依赖

在资源管理器中双击项目根目录的 `install.bat`，或在 PowerShell 中：

```powershell
.\install.bat
```

它会：检查 64 位 Python 3.12 → 在项目下创建 `.venv` → 把 `requirements.txt` 装进该虚拟环境（并做冒烟校验）。日志写入同目录 `install.log`，每次运行覆盖重写。

> **把 `install.log` 发给别人之前先看一眼**：它包含你的项目路径、Python 安装路径（通常含 Windows 用户名），以及 pip 使用的镜像源与代理地址。贴到公开 issue 或交给他人排错前，请自行检查并去掉不想公开的信息。该文件已在 `.gitignore` 中，不会被提交。

首次安装依赖可能较久。失败时请阅读黑色窗口全文与 `install.log`，不要只看最后一行。不要额外安装 `torch`；它会和项目内附带的 Qwen llama.cpp OpenMP 运行库冲突。**不要**用系统 `python -m pip install -r requirements.txt`，以免污染全局 NumPy。

脚本能识别但通常**无法替你修好**的环境问题（需自助或找 IT）：

- 公司 HTTPS 代理 / MITM 证书导致 `pip` SSL 校验失败
- 自定义 pip 镜像源缺少所需版本或架构的包
- 杀毒软件拦截 `.venv` 创建或写入——将项目目录加入排除项后删除 `.venv` 再跑 `install.bat`

### 3. 下载 Qwen3-ASR 模型（默认引擎）

在项目根目录、**完成第 2 步之后**运行（模型下载依赖已装在 `.venv` 内的包）：

```powershell
.\.venv\Scripts\python.exe -m app.download_models qwen
```

下载量约 1.9 GB，来源是 [CapsWriter-Offline 的 Models 发布页](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)。下载器会校验固定大小与 SHA-256，将三文件**拍平**安装到机器共享目录：

```text
C:\Users\Public\FlyModels\Qwen3-ASR\
├── qwen3_asr_encoder_frontend.onnx
├── qwen3_asr_encoder_backend.onnx
└── qwen3_asr_llm.gguf
```

下载中断后重新执行同一命令即可续传；校验失败时会删除损坏的临时文件并给出明确错误。

如果自动下载不可用，也可从发布页手工下载 Qwen3-ASR-1.7B（资产名通常带 `q5_k`）。Flymeeting 只识别下面三个固定文件名，且必须**直接平铺**在 `Qwen3-ASR` 目录下（不要多嵌套一层 `Qwen3-ASR-1.7B\`）。也可放到项目内 `models\Qwen3-ASR\`。

程序查找顺序：

1. `config.json` 的 `asr.qwen.model_dir`（留空则跳过）
2. `C:\Users\Public\FlyModels\Qwen3-ASR\`
3. 项目内 `models\Qwen3-ASR\`

Qwen 官方仓库的原始权重不能直接替代上述 ONNX + GGUF 三文件。

其他引擎见上文「模型选择」；下载完成后修改 `asr.engine` 并重启。

### 4. 本机配置（`install.bat` 已自动创建，通常无需操作）

第 2 步的 `install.bat` 在 `config.json` 不存在时会自动从 `config.example.json` 创建一份，并在结尾告知路径。**看到那句提示就说明本步已完成，可直接跳到第 5 步。**

只有在你没有使用 `install.bat`（例如自行手工配置环境）时，才需要手动创建：

```powershell
Copy-Item .\config.example.json .\config.json
```

若 `config.json` 缺失，启动时会提示“配置文件不存在”并给出上述修复方式。如果模型已经按第 3 步装到公共目录，配置创建后无需再修改模型路径。

`config.json` 是本机私有配置，已被 `.gitignore` 排除，请勿提交。

### 5. 私人词库（可跳过）

无需在安装时手工创建词库。启动后点击主窗口的 `词库` 按钮，Flymeeting 会自动把公开模板创建到 `%USERPROFILE%\FlyVocab\dictionary_local.json` 并打开；编辑保存后，下一场转写开始时生效。

也可以手工创建：

```powershell
New-Item -ItemType Directory -Force "$HOME\FlyVocab"
Copy-Item .\dictionary_local.example.json "$HOME\FlyVocab\dictionary_local.json"
```

请按词库文件内的 `_说明` 字段填写。默认 Qwen 引擎主要使用 `hotwords` 和 `replacements_qwen`。也可以在 `config.json` 的 `dictionary.path` 指定其他位置；私人词库不要提交到 Git。

### 6. 启动

确保 PowerShell 当前位于项目根目录，然后运行：

```powershell
.\start_meeting.bat
```

启动脚本只使用 `.venv\Scripts\python.exe`（隐藏启动用 `pythonw.exe`）。若提示找不到虚拟环境，请先运行 `install.bat`。启动失败时查看黑色终端窗口中的完整报错和 `%LOCALAPPDATA%\Flymeeting\logs\flyping_meeting.log`（可用资源管理器地址栏粘贴该路径）。如果状态栏提示“模型初始化失败”，回到第 3 步检查模型是否已就绪。

## 使用

1. 启动后等待状态栏出现：`就绪。选择设备后点“开始转写”。` 模型就绪后，右下角会出现常驻悬浮条。
2. 如果内录或麦克风下拉框为空，先点击 `刷新`，再检查 Windows 的麦克风/录音权限和设备状态。
3. 选择要使用的内录设备或麦克风，并设置两个互不影响的可选保存项。录音默认不开启，开始前可勾选；转写文稿（MD）同样按需开启：
   - `开始时录音 (WAV)`：勾选后从开场起保存 WAV；不勾选仍会正常转写。
   - `保存转写文稿 (MD)`：勾选后保存本场 Markdown 文稿；不勾选仍会正常上屏。
4. **开始前先把光标放进目标输入窗口**，例如文档编辑区或聊天输入框。识别文字会打到当前光标处；光标不在目标窗口，文字就会进入错误位置。
5. 点击 `开始转写`，主窗口会收起，之后使用悬浮条控制本场会议。

主窗口的 `词库` 按钮会打开当前生效的私人词库；若尚未创建，会先生成用户级模板。`打开保存目录` 用于查看本场或默认的录音目录（在数据根目录下，见下文「运行数据目录」）。

悬浮条操作：

- `目录`：打开本场或默认保存目录
- `麦克风`：这是唯一的音源切换按钮；点击时在内录和麦克风之间切换，按钮绿色高亮表示当前使用麦克风
- `停转写` / `续转写`：暂停或恢复识别；暂停转写不会自动停止录音
- `停录音` / `开录音`：只控制 WAV 录音
- `全停`：结束整场

WAV 和 Markdown 开关都在点击“开始转写”时读取一次。勾选保存的文件位于数据根目录下的 `records\YYYY-MM-DD\`，每场按开始时间命名。

## 自定义热键

编辑由 `config.example.json` 复制得到的 `config.json`，修改 `hotkeys` 段：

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

- `switch_source`：在系统内录与麦克风之间切换
- `discord_sync`：仅当 Discord 位于前台时执行联动切换
- `toggle_pause`：暂停或继续转写
- `stop_all`：结束整场；空字符串表示不注册此热键

组合键采用 `keyboard` Python 包支持的写法，例如 `ctrl+alt+k`、`ctrl+shift+f10`。修改后重启 Flymeeting 生效。热键无响应时，可尝试以管理员身份运行 Flymeeting，或换成没有被其他软件占用的组合键。

## 与语音软件联动

Flymeeting 可以和 Discord、Teams、飞书、Zoom 等支持全局快捷键的语音软件共用一个“开麦/闭麦”组合键。核心做法是把语音软件的“切换静音”或“切换发言”快捷键，与 Flymeeting 的 `switch_source` 设为同一组合键。

以 `ctrl+alt+m` 为例：

1. 在语音软件的键位设置中，把“切换静音/发言”设置为 `ctrl+alt+m`。
2. 在 Flymeeting 的 `config.json` 中，把 `hotkeys.switch_source` 设置为 `"ctrl+alt+m"`。
3. 重启 Flymeeting，开会时先让 Flymeeting 使用系统内录。
4. 按一下组合键：语音软件开麦，同时 Flymeeting 切到麦克风转写自己的发言。
5. 再按一下：语音软件闭麦，同时 Flymeeting 切回内录继续转写会议声音。

语音软件侧必须使用“切换（toggle）”式按键，不能使用“按住说话”。同时确认组合键没有被其他软件占用。

## 导出 MP3

导出 MP3 的前提是本场勾选或开启过 `开始时录音 (WAV)`，并且数据目录 `records\YYYY-MM-DD\` 中已经生成 WAV。结束整场后，主窗口的 `导出MP3` 按钮会变为可用。

从 [gyan.dev 的 Windows FFmpeg Builds](https://www.gyan.dev/ffmpeg/builds/)下载 `ffmpeg-release-essentials.zip`，解压后找到 `bin\ffmpeg.exe`，复制到：

```text
<项目目录>\tools\ffmpeg.exe
```

也可以把 `ffmpeg.exe` 所在目录加入 Windows `PATH`。ffmpeg 不随本仓库分发；未安装时点击导出会失败，并明确提示应放置的 `tools\ffmpeg.exe` 路径。缺少 ffmpeg 不影响转写或 WAV 录音。

## 运行数据目录

日志、录音（WAV）和转写稿（MD）**不再写入代码仓库目录**，而写在用户数据目录下：

```text
%LOCALAPPDATA%\Flymeeting\
  logs\           # 应用日志（flyping_meeting.log 等）
  records\        # 勾选「开始时录音」后的 WAV，按日期分子目录
  transcripts\    # 无场次路径时的转写稿兜底目录（正常场次 MD 与录音同场存在 records\日期\）
```

在资源管理器地址栏粘贴 `%LOCALAPPDATA%\Flymeeting` 即可打开。主窗口「打开保存目录」/ 悬浮条「目录」打开的是其中的 `records`（有本场会话时打开当日子目录）。

### 自定义 `data_root`

在 `config.json` 中设置单个可选字段（支持 `%VAR%` 与 `~` 展开，与 `dictionary.path` 相同）：

```json
{
  "data_root": "D:\\FlymeetingData"
}
```

留空或不写则使用默认 `%LOCALAPPDATA%\Flymeeting`。其下固定三个子目录 `logs` / `records` / `transcripts`，**不要**把 `data_root` 指到 OneDrive、iCloud 或其他云同步文件夹——录音和转写稿会被同步上云。

### 从旧版本手动迁移

若你曾在项目目录下使用过 v0.1.0，仓库里可能仍有旧的 `logs\`、`records\`、`transcripts\`。本版本**不提供自动迁移**。请自行把需要保留的文件剪切到新位置对应子目录，确认无误后再删除仓库内旧文件夹。`.gitignore` 仍忽略这三条路径，作为兜底防护。

## 隐私与本地数据

- 会议采集、模型推理、文字处理和上屏均在本机完成
- 录音和文稿仅在勾选相应开关后写入数据目录的 `records\YYYY-MM-DD\`
- 日志写入 `%LOCALAPPDATA%\Flymeeting\logs\flyping_meeting.log`（或 `{data_root}\logs\`）：只记录字数、规则名、路径、设备名与耗时等元数据，**不记录转写正文或词库词条**；可贴到 Issues 时仍请自行复查
- `config.json` 仍在项目目录内（已被 Git 排除）；词库默认可在用户级路径
- 私人词库不会上传；日志只记录词库路径和条目数量，不记录词条内容
- **网络行为（摘要）**：本软件主动联网的时机只有安装依赖（`pip`）、用户按需用 CLI 下载所选模型（Qwen 从 GitHub 拉取固定大小/SHA 的压缩包，FunASR 走 ModelScope，Whisper 走 Hugging Face），以及在选用 Whisper 且本地模型文件不全时可能联网补下。默认 Qwen3-ASR 等引擎在模型已就绪后，**转写推理全程离线**。日常开会转写不向外部上传音频与识别文字。更细的调用点清单、权重格式说明与可选防火墙封锁方案见 [`security/NETWORK_AUDIT_CN.md`](security/NETWORK_AUDIT_CN.md)（英文版 [`security/NETWORK_AUDIT.md`](security/NETWORK_AUDIT.md)）

## 致谢

感谢 [233stone](https://github.com/233stone) 开源 [vocotype-cli](https://github.com/233stone/vocotype-cli)，为 Flyping 及由其拆分而来的 Flymeeting 提供了最初的项目基础。

感谢 [HaujetZhao](https://github.com/HaujetZhao) 开源 [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，Flymeeting 的 Qwen3-ASR 接入和音素模糊纠错受益于其工作。

## License

Flymeeting 项目源码以 [GNU General Public License v3.0](LICENSE) 发布。

本仓保留了从 Flyping 带入的 [vocotype-cli](https://github.com/233stone/vocotype-cli) 血缘，相关上游代码采用 Apache License 2.0，许可证副本见 [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt)。

`app/qwen_asr/` 的 Qwen 推理代码以及 `app/phoneme_fix/` 的部分代码移植自 [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，由 Haujet Zhao 以 MIT License 发布；其原始许可声明保留在 [`app/qwen_asr/LICENSE-CapsWriter-Offline.txt`](app/qwen_asr/LICENSE-CapsWriter-Offline.txt)。

完整的第三方归属与覆盖范围见 [`NOTICE`](NOTICE)。上述第三方文件继续受各自许可证约束，本仓库其余 Flymeeting 代码受 GPLv3 约束。
