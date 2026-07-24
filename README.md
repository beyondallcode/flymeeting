# Flymeeting

> 当前版本：Windows 开发者预览版 v0.1。完成标准是陌生用户能够从零安装、下载模型并跑通一场转写；免配置安装版将随后提供。macOS 不在本次发布范围内。

Flymeeting 是一款面向 Windows 会议场景的本地语音转写工具：同时支持系统内录与麦克风，把识别结果直接输入当前光标所在窗口，并以不抢焦点的悬浮条控制整场会议。

本文档保证默认的 Qwen3-ASR 路径可以按步骤开箱使用。Whisper 和 FunASR 是保留的高级后端，可通过 `config.json` 的 `asr.engine` 切换，但不在本文展开。

## 主要特性

- 本地 ASR 转写，模型就绪后无需把会议音频上传到云端
- 识别文字直接上屏，悬浮条点击时不抢走当前窗口焦点
- 支持 WASAPI 系统内录和麦克风，会议中可随时切换音源
- 录音默认不开启，开始前可勾选；转写文稿（MD）同为可选开启
- 支持私人热词、分引擎替换规则和可选音素纠错

## 环境与硬件要求

- Windows 10/11 64 位
- Python 3.12 64 位
- Git

安装依赖和启动必须全程使用同一个解释器：`py -3.12`。先在 PowerShell 中确认：

```powershell
py -0
py -3.12 --version
```

`py -0` 会列出 Windows Python Launcher 能找到的所有 Python。项目直接使用系统 Python 3.12，不创建或依赖 venv。

Qwen3-ASR 默认使用 Vulkan GPU 加速，首次加载和首次预热需要等待一段时间。如果机器只能使用 CPU，请在创建 `config.json` 后把 `asr.qwen.llm_use_gpu` 改为 `false`；CPU 推理会明显更慢。

## 安装

### 1. 克隆仓库

在本 GitHub 页面点击 **Code**，复制 HTTPS 地址，然后在 PowerShell 中运行：

```powershell
git clone <从本页 Code 按钮复制的 HTTPS 地址> Flymeeting
cd Flymeeting
```

后续命令都应在这个项目根目录执行，也就是能直接看到 `README.md`、`requirements.txt` 和 `start_meeting.bat` 的目录。

### 2. 安装依赖

```powershell
py -3.12 -m pip install -r requirements.txt
```

首次安装依赖可能较久。命令失败时不要只看最后一行，请从终端中查看完整报错。不要额外安装 `torch`；它会和项目内附带的 Qwen llama.cpp OpenMP 运行库冲突。

### 3. 下载并平铺 Qwen3-ASR 模型

首选在项目根目录运行一条命令自动下载、校验 SHA256、拍平并安装固定的 Qwen3-ASR q5_k 三文件：

```powershell
py -3.12 -m app.download_models
```

下载量约 1.9 GB，来源是 [CapsWriter-Offline 的 Models 发布页](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)，安装目标是项目内 `models\Qwen3-ASR\`。下载中断后重新执行同一命令即可续传；校验失败时会删除损坏的临时文件并给出明确错误。

如果自动下载不可用，也可以从发布页手工下载 Qwen3-ASR-1.7B。资产名称通常带有 `q5_k`、`q4_k` 等量化档：

- 独立显卡优先选择 `q5_k`
- 集成显卡或显存较小时可选择 `q4_k`
- 任取一档即可，不要同时混放多档文件

解压后三个文件合计通常约 1.8–2.2 GB，量化档不同会有差异。发布页还列有百度网盘、123 网盘等镜像；这些文件由上游提供，并非本仓库托管。

Flymeeting 只识别下面三个固定文件名：

```text
qwen3_asr_encoder_frontend.onnx
qwen3_asr_encoder_backend.onnx
qwen3_asr_llm.gguf
```

三个文件必须直接平铺在 `Qwen3-ASR` 目录下。推荐的机器共享目录如下。

正确：

```text
C:\Users\Public\FlyModels\Qwen3-ASR\
├── qwen3_asr_encoder_frontend.onnx
├── qwen3_asr_encoder_backend.onnx
└── qwen3_asr_llm.gguf
```

错误——上游压缩包目录被原样嵌套了一层：

```text
C:\Users\Public\FlyModels\Qwen3-ASR\
└── Qwen3-ASR-1.7B\
    ├── qwen3_asr_encoder_frontend.onnx
    ├── qwen3_asr_encoder_backend.onnx
    └── qwen3_asr_llm.gguf
```

如果解压后出现第二种结构，请把三个文件复制到上一层 `Qwen3-ASR\`，确认最终名称与固定文件名列表完全一致。也可以使用项目内目录：

```text
<项目目录>\models\Qwen3-ASR\
├── qwen3_asr_encoder_frontend.onnx
├── qwen3_asr_encoder_backend.onnx
└── qwen3_asr_llm.gguf
```

程序按以下三级顺序查找，找到第一套完整文件即停止：

1. `config.json` 的 `asr.qwen.model_dir`（在安装第 4 步才会创建；留空即使用下面的默认目录）
2. `C:\Users\Public\FlyModels\Qwen3-ASR\`
3. 项目内 `models\Qwen3-ASR\`

Qwen 官方仓库发布的是原始模型权重；Flymeeting 当前推理链需要 CapsWriter-Offline 转换好的 ONNX + GGUF 三文件，不能直接用原始 Hugging Face 或 ModelScope 目录替代。

### 4. 创建本机配置（必做）

```powershell
Copy-Item .\config.example.json .\config.json
```

漏掉这一步，启动时会立即提示“配置文件不存在”。如果模型已经按第 3 步放到默认目录，复制完成后无需再修改模型路径。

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

启动脚本只使用 `py -3.12`。启动失败时查看黑色终端窗口中的完整报错和 `logs\flyping_meeting.log`。如果状态栏提示“模型初始化失败”，回到第 3 步检查三个模型文件是否平铺、名称是否完全一致。

## 使用

1. 启动后等待状态栏出现：`就绪。选择设备后点“开始转写”。` 模型就绪后，右下角会出现常驻悬浮条。
2. 如果内录或麦克风下拉框为空，先点击 `刷新`，再检查 Windows 的麦克风/录音权限和设备状态。
3. 选择要使用的内录设备或麦克风，并设置两个互不影响的可选保存项。录音默认不开启，开始前可勾选；转写文稿（MD）同样按需开启：
   - `开始时录音 (WAV)`：勾选后从开场起保存 WAV；不勾选仍会正常转写。
   - `保存转写文稿 (MD)`：勾选后保存本场 Markdown 文稿；不勾选仍会正常上屏。
4. **开始前先把光标放进目标输入窗口**，例如文档编辑区或聊天输入框。识别文字会打到当前光标处；光标不在目标窗口，文字就会进入错误位置。
5. 点击 `开始转写`，主窗口会收起，之后使用悬浮条控制本场会议。

主窗口的 `词库` 按钮会打开当前生效的私人词库；若尚未创建，会先生成用户级模板。`打开保存目录` 用于查看本场或默认的 `records` 目录。

悬浮条操作：

- `目录`：打开本场或默认保存目录
- `麦克风`：这是唯一的音源切换按钮；点击时在内录和麦克风之间切换，按钮绿色高亮表示当前使用麦克风
- `停转写` / `续转写`：暂停或恢复识别；暂停转写不会自动停止录音
- `停录音` / `开录音`：只控制 WAV 录音
- `全停`：结束整场

WAV 和 Markdown 开关都在点击“开始转写”时读取一次。勾选保存的文件位于 `records\YYYY-MM-DD\`，每场按开始时间命名。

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

导出 MP3 的前提是本场勾选或开启过 `开始时录音 (WAV)`，并且 `records\YYYY-MM-DD\` 中已经生成 WAV。结束整场后，主窗口的 `导出MP3` 按钮会变为可用。

从 [gyan.dev 的 Windows FFmpeg Builds](https://www.gyan.dev/ffmpeg/builds/)下载 `ffmpeg-release-essentials.zip`，解压后找到 `bin\ffmpeg.exe`，复制到：

```text
<项目目录>\tools\ffmpeg.exe
```

也可以把 `ffmpeg.exe` 所在目录加入 Windows `PATH`。ffmpeg 不随本仓库分发；未安装时点击导出会失败，并明确提示应放置的 `tools\ffmpeg.exe` 路径。缺少 ffmpeg 不影响转写或 WAV 录音。

## 隐私与本地数据

- 会议采集、Qwen3-ASR 模型推理、文字处理和上屏均在本机完成
- 录音和文稿仅在勾选相应开关后写入 `records\YYYY-MM-DD\`
- 日志写入 `logs\flyping_meeting.log`
- `config.json` 和 `dictionary_local.json` 是本地私人文件，均被 Git 排除
- 私人词库不会上传；日志只记录词库路径和条目数量，不记录词条内容
- 首次安装依赖和获取模型需要联网；本地模型准备完整后，Qwen3-ASR 转写过程无需联网

## 致谢

感谢 [233stone](https://github.com/233stone) 开源 [vocotype-cli](https://github.com/233stone/vocotype-cli)，为 Flyping 及由其拆分而来的 Flymeeting 提供了最初的项目基础。

感谢 [HaujetZhao](https://github.com/HaujetZhao) 开源 [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，Flymeeting 的 Qwen3-ASR 接入和音素模糊纠错受益于其工作。

## License

Flymeeting 项目源码以 [GNU General Public License v3.0](LICENSE) 发布。

本仓保留了从 Flyping 带入的 [vocotype-cli](https://github.com/233stone/vocotype-cli) 血缘，相关上游代码采用 Apache License 2.0，许可证副本见 [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt)。

`app/qwen_asr/` 的 Qwen 推理代码以及 `app/phoneme_fix/` 的部分代码移植自 [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，由 Haujet Zhao 以 MIT License 发布；其原始许可声明保留在 [`app/qwen_asr/LICENSE-CapsWriter-Offline.txt`](app/qwen_asr/LICENSE-CapsWriter-Offline.txt)。

完整的第三方归属与覆盖范围见 [`NOTICE`](NOTICE)。上述第三方文件继续受各自许可证约束，本仓库其余 Flymeeting 代码受 GPLv3 约束。
