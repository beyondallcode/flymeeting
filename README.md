# Flymeeting

Windows 本地会议转写工具：采集系统内录或麦克风，将语音交给本地 ASR 模型，并把结果直接输入当前光标所在窗口。代码、转写封装、文字规则、输出模块和 llama.cpp 运行库均在本仓库内，不依赖 Flyping 或其他源码仓库。

## 功能

- WASAPI 系统内录与麦克风采集，可在会议中切换音源
- Qwen3-ASR、Whisper、FunASR 三种可配置后端
- 私人热词、分引擎替换规则和可选音素纠错
- 不抢焦点的悬浮控制条
- 按场次保存转写和可选 WAV 录音
- 检测本机 ffmpeg 后导出 MP3（ffmpeg 不随仓库分发）

## GitHub 用户安装

1. 安装 64 位 Python 3.12 和 Git，然后克隆仓库：

   ```powershell
   git clone <仓库地址> Flymeeting
   cd Flymeeting
   ```

2. 安装依赖：

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. 复制公开配置模板：

   ```powershell
   Copy-Item .\config.example.json .\config.json
   ```

   `config.json` 属于本机私有配置，已被 `.gitignore` 排除，不应提交。

4. 下载 Qwen3-ASR 模型，并把以下三个文件放到机器共享目录：

   ```text
   C:\Users\Public\FlyModels\Qwen3-ASR\
       qwen3_asr_encoder_frontend.onnx
       qwen3_asr_encoder_backend.onnx
       qwen3_asr_llm.gguf
   ```

   也可以放到仓库内的 `models\Qwen3-ASR\`，或在 `config.json` 的 `asr.qwen.model_dir` 写绝对路径。`models\` 内容默认不会提交到 Git。

5. 如需私人词库，复制示例并编辑副本：

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\FlyVocab"
   Copy-Item .\dictionary_local.example.json "$HOME\FlyVocab\dictionary_local.json"
   ```

   也可在 `config.json` 的 `dictionary.path` 指定其他位置。私人 `dictionary_local.json` 已被 `.gitignore` 排除。

6. 如需导出 MP3，请自行安装 ffmpeg。访问 [FFmpeg 官方下载页](https://ffmpeg.org/download.html)，从页面的 Windows EXE Files 入口选择 Windows 预编译版本。解压后任选一种方式配置：

   - 把 `ffmpeg.exe` 复制到项目的 `tools\ffmpeg.exe`；或
   - 把包含 `ffmpeg.exe` 的目录加入 Windows `PATH`。

   ffmpeg 二进制不随本仓库分发。未安装时会议转写和 WAV 录音仍可使用，点击“导出 MP3”会显示明确的缺失提示。

7. 启动：

   ```powershell
   .\start_meeting.bat
   ```

   启动脚本继续使用系统 Python 3.12，不创建或依赖虚拟环境。

## 模型与词库查找顺序

Qwen 和 Whisper 共用三级模型查找规则：

1. `config.json` 明确配置的路径
2. `C:\Users\Public\FlyModels\<模型名>\`
3. 项目内 `models\<模型名>\`

Qwen 的模型名为 `Qwen3-ASR`，Whisper 的模型名为 `whisper`。FunASR 继续使用 ModelScope 的用户级全局缓存。

私人词库按以下顺序查找：

1. `config.json` 的 `dictionary.path`
2. `%USERPROFILE%\FlyVocab\dictionary_local.json`
3. 项目根目录的 `dictionary_local.json`

程序日志只记录词库路径以及合并字段数、条目数，不记录词库内容。

## 使用

1. 启动后等待状态显示“就绪”。
2. 选择系统内录或麦克风，决定是否录制 WAV。
3. 将光标放到目标窗口，点击“开始转写”。
4. 使用悬浮条切换音源、暂停转写、开关录音或结束整场。

默认热键可在 `config.json` 修改：

- `Ctrl+Alt+M`：切换音源
- `Ctrl+Shift+M`：仅 Discord 位于前台时联动切换
- `Ctrl+Shift+P`：暂停/继续转写

## 本地数据

- 场次文件：`records\日期\`
- 日志：`logs\flyping_meeting.log`
- 旧版备份目录：`transcripts\`

上述目录均已从 Git 排除。默认只进行本地处理；Whisper 或 FunASR 本地模型不完整时，其后端可能按实现尝试联网下载模型。

## 配置提示

仓库只提交公开安全的 `config.example.json`；每位用户复制得到的 `config.json` 不进入 Git。路径留空时，三级查找规则会选择默认目录。配置文件中不应直接保存私人热词或替换词；这些内容应放在 `dictionary_local.json`。
