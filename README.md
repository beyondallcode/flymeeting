# Flymeeting

Flymeeting 是一款面向 Windows 会议场景的本地语音转写工具：同时支持系统内录与麦克风，把识别结果直接输入当前光标所在窗口，并以不抢焦点的悬浮条控制整场会议。

## 主要特性

- 本地 ASR 转写，模型就绪后无需把会议音频上传到云端
- 识别文字直接上屏，悬浮条点击时不抢走当前窗口焦点
- 支持 WASAPI 系统内录和麦克风，会议中可随时切换音源
- WAV 录音与 Markdown 转写文稿分别按场次开关，默认均不保存
- 支持 Qwen3-ASR，并保留 Whisper、FunASR 可配置后端
- 支持私人热词、分引擎替换规则和可选音素纠错

## 环境要求

- Windows 10/11 64 位
- Python 3.12 64 位
- Git

项目直接使用系统 Python 3.12，启动脚本不会创建虚拟环境，也不要求手动创建 venv。

## 安装

1. 克隆仓库并进入目录：

   ```powershell
   git clone <本仓库的 HTTPS 地址> Flymeeting
   cd Flymeeting
   ```

2. 安装依赖：

   ```powershell
   python -m pip install -r requirements.txt
   ```

   不要额外安装 `torch`；它会和项目内附带的 Qwen llama.cpp OpenMP 运行库冲突。

3. 下载 Flymeeting 使用的 Qwen3-ASR 模型文件。

   从 [CapsWriter-Offline 的 Models 发布页](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)下载 `Qwen3-ASR-1.7B` 模型压缩包。Flymeeting 需要从压缩包中取得以下三个文件，文件名必须保持一致：

   ```text
   qwen3_asr_encoder_frontend.onnx
   qwen3_asr_encoder_backend.onnx
   qwen3_asr_llm.gguf
   ```

   将三个文件放入下列任一目录：

   ```text
   C:\Users\Public\FlyModels\Qwen3-ASR\
   ```

   或：

   ```text
   <项目目录>\models\Qwen3-ASR\
   ```

   程序按以下顺序查找模型，找到第一套完整的三文件即停止：

   1. `config.json` 中 `asr.qwen.model_dir` 指定的目录
   2. `C:\Users\Public\FlyModels\Qwen3-ASR\`
   3. 项目内 `models\Qwen3-ASR\`

   Qwen 官方仓库发布的是原始模型权重；Flymeeting 当前推理链需要 CapsWriter-Offline 转换好的 ONNX + GGUF 三文件，不能直接用原始 Hugging Face/ModelScope 目录替代。

4. 从公开模板创建本机配置：

   ```powershell
   Copy-Item .\config.example.json .\config.json
   ```

   `config.json` 是本机私有文件，已被 `.gitignore` 排除，请勿提交。

5. 可选：创建私人词库副本。

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\FlyVocab"
   Copy-Item .\dictionary_local.example.json "$HOME\FlyVocab\dictionary_local.json"
   ```

   也可以在 `config.json` 的 `dictionary.path` 中指定其他位置。不要把私人词库提交到 Git。

6. 启动：

   ```powershell
   .\start_meeting.bat
   ```

## 使用

启动后先等待主窗口状态显示模型已就绪。主窗口可以选择系统内录设备和麦克风设备、刷新设备、开始转写、打开保存目录及导出 MP3。点击 `词库` 会打开当前生效的私人词库；若尚未创建，程序会从公开模板生成用户级词库。编辑保存后，下一场转写开始时生效。

开始一场会议前可设置两个互不影响的选项：

- `开始时录音 (WAV)`：勾选后从开场起保存 WAV；不勾选时仍会正常转写
- `保存转写文稿 (MD)`：勾选后把上屏文字保存为本场 Markdown 文稿；不勾选时文字仍正常上屏，但不会生成文稿

两个选项都在点击“开始转写”时读取一次。开始后，主窗口会收起，右下角显示悬浮条：

- `目录`：打开本场或默认保存目录
- `麦克风` / `内录`：切换当前音源
- `停转写` / `续转写`：暂停或恢复识别；暂停转写不会自动停止录音
- `停录音` / `开录音`：只控制 WAV 录音
- `全停`：结束整场

勾选保存的文件位于 `records\YYYY-MM-DD\`，每场按开始时间命名。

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

热键名称采用 `keyboard` Python 包支持的组合键写法。修改后重新启动 Flymeeting 生效。

## Discord 联动

联动热键适合开着 Discord 参加会议时使用。例如平时采集 Discord 的系统内录，当你切到 Discord 前台准备发言，按 `discord_sync` 热键即可自动切到麦克风；再次按下可切回系统内录。

为避免在其他软件里误切音源，这个热键只在 Discord 窗口位于前台时响应。Discord 不在前台时按键不会改变 Flymeeting 的音源。

## 导出 MP3

MP3 导出需要 `ffmpeg.exe`。访问 [FFmpeg 官方下载页](https://ffmpeg.org/download.html)，从 Windows EXE Files 入口选择 Windows 预编译版本，解压后把可执行文件放到：

```text
<项目目录>\tools\ffmpeg.exe
```

也可以把 `ffmpeg.exe` 所在目录加入 Windows `PATH`。ffmpeg 不随本仓库分发；缺少它不会影响转写或 WAV 录音，只会禁用 MP3 导出。

## 隐私与本地数据

- 会议采集、模型推理、文字处理和上屏均在本机完成
- 录音和文稿仅在勾选相应开关后写入 `records\YYYY-MM-DD\`
- 日志写入 `logs\flyping_meeting.log`
- `config.json` 和 `dictionary_local.json` 是本地私人文件，均被 Git 排除
- 私人词库不会上传；日志只记录词库路径和条目数量，不记录词条内容
- 首次安装依赖和获取模型需要联网；本地模型准备完整后，Qwen3-ASR 转写过程无需联网

## License 与致谢

Flymeeting 项目源码以 [GNU General Public License v3.0](LICENSE) 发布。

`app/qwen_asr/` 的 Qwen 推理代码以及 `app/phoneme_fix/` 的部分代码移植自 [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，由 Haujet Zhao 以 MIT License 发布；其原始许可声明保留在 [`app/qwen_asr/LICENSE-CapsWriter-Offline.txt`](app/qwen_asr/LICENSE-CapsWriter-Offline.txt)。这些上游文件继续受其 MIT 声明约束，本仓库其余 Flymeeting 代码受 GPLv3 约束。
