# LiveKit + MiMo API — 本地音视频智能对话 Demo

在浏览器中和 AI 语音助手**像打电话一样自然交流**——你说中文，AI 用中文回答你，延迟低，体验流畅。全部运行在本地机器上。

![MiMo Voice AI 界面截图](MiMo_Voice_AI.png)

## 功能特性

| 功能 | 说明 |
|------|------|
| 🎤 语音对话 | 浏览器采集麦克风，VAD 自动检测说话/停止，AI 语音回复 |
| 📹 视频通话 | 浏览器采集摄像头画面，实时 WebRTC 传输 |
| 🧠 AI 语音助手 | 你说一句话 → STT 识别 → LLM 理解 → TTS 合成语音回答 |
| 🎨 清爽界面 | 暖色调暗黑主题，毛玻璃卡片，流畅动画 |
| 💬 聊天记录 | 按用户+房间隔离，同一用户重进房间可恢复历史，不同用户互不可见 |
| 🎙️ 音色切换 | 8 种中文/英文音色可选，网页上点击即切换 |
| ⚙️ 实时调参 | VAD 灵敏度、思维链模式可在网页上调整，无需手动重启 |
| 🔄 Agent 自动重启 | 切换用户/音色/参数时自动重启 Agent，进程级隔离 |
| 🏠 纯本地运行 | LiveKit Server + Redis 在本地，音视频数据不出机器 |

## 架构概览

```
┌──────────────────────────────────────────────────────────┐
│                      你的本地机器                          │
│                                                           │
│  宿主机直接运行                                            │
│  ┌──────────┐        ┌─────────────────────┐             │
│  │  Redis   │◄──────│   LiveKit Server     │             │
│  │  :6379   │       │   :7880 (WS 信令)     │             │
│  └──────────┘       │   :7881 (TCP)        │             │
│                     │   :50000-50050 (UDP) │             │
│                     └──────────┬──────────┘             │
│                                │                          │
│  ┌─────────────────────────────┴──────────────────────┐  │
│  │              Python Voice Agent (src/agent.py)      │  │
│  │                                                     │  │
│  │  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌────┐  │  │
│  │  │ Silero  │─→│ MimoSTT  │─→│openai.LLM│─→│Mimo│  │  │
│  │  │ VAD     │  │ (自定义)  │  │(base_url)│  │TTS │  │  │
│  │  │ (本地)  │  │          │  │          │  │(自 │  │  │
│  │  └─────────┘  │ mimo     │  │ mimo     │  │定义│  │  │
│  │               │v2.5-asr  │  │v2.5-pro  │  │    │  │  │
│  │               └──────────┘  └──────────┘  └────┘  │  │
│  └────────────────────────────────────────────────────┘  │
│                                │                          │
│  ┌─────────────────────────────┴──────────────────────┐  │
│  │          Token Server (src/token_server.py :3001)   │  │
│  │          + web/index.html                           │  │
│  │                                                     │  │
│  │   浏览器 ──→ http://localhost:3001                   │  │
│  │   视频画面 + 音色选择 + VAD/思维链配置                │  │
│  └─────────────────────────────────────────────────────┘  │
│                                │                          │
└────────────────────────────────┼──────────────────────────┘
                                 │ HTTPS
                         ┌───────┴──────────────────┐
                         │  MiMo API (公网)           │
                         │  token-plan-cn            │
                         │  .xiaomimimo.com/v1       │
                         │                           │
                         │  ASR / LLM / TTS           │
                         └──────────────────────────┘
```

### AI 语音管线

```
你说一句话
    │
    ▼
┌──────────────┐
│  VAD         │  检测开始/停止说话 (Silero VAD, 本地)
│  语音活动检测  │
└──────┬───────┘
       │ 语音片段 (PCM 16kHz)
       ▼
┌──────────────┐
│  ASR         │  语音 → 文字 (MiMo-V2.5-ASR)
│  语音识别     │  POST /v1/chat/completions
└──────┬───────┘  input_audio content type
       │ 文字
       ▼
┌──────────────┐
│  LLM         │  理解+生成回复 (MiMo-V2.5-Pro)
│  大语言模型   │  POST /v1/chat/completions
└──────┬───────┘  标准 OpenAI messages 格式
       │ 回复文字
       ▼
┌──────────────┐
│  TTS         │  文字 → 语音 (MiMo-V2.5-TTS)
│  语音合成     │  POST /v1/chat/completions
└──────┬───────┘  assistant role + audio config
       │ 语音 (PCM 24kHz)
       ▼
AI 说给你听
```

## 项目结构

```
livekit/
├── start                       # 🚀 一键启动所有服务
├── stop                        # 🛑 一键停止所有服务
├── docker-compose.yml          # Docker: LiveKit Server + Redis (可选)
├── livekit.yaml                # LiveKit Server 配置 (dev mode)
├── pyproject.toml              # Python 项目配置 (uv 包管理)
├── .env                        # 密钥和配置 (不提交 Git)
├── .env.example                # 配置模板
├── .gitignore
├── README.md                   # 本文件
├── PLAN.md                     # 初始技术验证文档
├── scripts/
│   ├── run_agent.sh            # Agent 启动包装脚本（自动重启循环）
│   ├── setup-docker.sh         # Docker Rootless 安装脚本
│   └── verify_mimo_api.py      # MiMo API 兼容性验证脚本
├── src/
│   ├── __init__.py             # Python 包标记
│   ├── agent.py                # 🎯 Voice Agent 主入口
│   ├── mimo_stt.py             # 自定义 ASR 插件 (语音识别)
│   ├── mimo_tts.py             # 自定义 TTS 插件 (语音合成)
│   └── token_server.py         # HTTP 服务: Token 生成 + 前端托管 + Agent 管理
└── web/
    └── index.html              # 前端通话界面 (纯 HTML, 暖色暗黑主题)
```

## 核心文件说明

| 文件 | 职责 | 关键细节 |
|------|------|----------|
| [src/agent.py](src/agent.py) | Voice Agent 主入口，组装 VAD → STT → LLM → TTS 管线，连接 LiveKit 房间 | 包含用户切换检测、数据发布队列、stale agent 清理 |
| [src/mimo_stt.py](src/mimo_stt.py) | 自定义 ASR 插件，PCM → WAV base64 → MiMo API | 通过 `input_audio` content type 调用 chat/completions |
| [src/mimo_tts.py](src/mimo_tts.py) | 自定义 TTS 插件，text → MiMo API → base64 WAV → PCM | 通过 `assistant` role + `audio` config 调用 chat/completions |
| [src/token_server.py](src/token_server.py) | HTTP 服务（端口 3001）：LiveKit Token 生成、前端托管、音色/VAD/LLM 配置、Agent 进程管理 | 四层 Agent 清理防御、PID 管理 |
| [web/index.html](web/index.html) | 纯 HTML 前端，LiveKit JS SDK (CDN)，暖色暗黑主题 + 毛玻璃效果 | localStorage 聊天持久化、音色筛选、VAD/LLM 实时配置 |
| [scripts/run_agent.sh](scripts/run_agent.sh) | Agent 启动包装脚本 | 自动重启循环：exit code 42 → 重启，其他退出码 → 停止 |

## MiMo API 集成方式

**关键差异**：MiMo API 的全部三个模型（ASR/LLM/TTS）都通过 `POST /v1/chat/completions` 端点调用，**不是**标准的 OpenAI `/audio/transcriptions` 和 `/audio/speech` 端点。

| 模型 | 请求格式 | 响应格式 | 插件类型 |
|------|---------|---------|----------|
| **LLM** `mimo-v2.5-pro` | 标准 OpenAI `{"messages": [{"role": "user", "content": "..."}]}` | `choices[0].message.content` | `livekit-plugins-openai` 直接可用 |
| **ASR** `mimo-v2.5-asr` | `content: [{type: "input_audio", input_audio: {data: "data:audio/wav;base64,..."}}]` | `choices[0].message.content` (文字) | 自定义插件 `mimo_stt.py` |
| **TTS** `mimo-v2.5-tts` | `role: "assistant"`, `audio: {voice: "冰糖"}`, `content: "要说的文字"` | `choices[0].message.audio.data` (base64 WAV, 24kHz) | 自定义插件 `mimo_tts.py` |

### STT 插件实现 (`src/mimo_stt.py`)

```
PCM 16kHz mono (LiveKit 音频帧)
    → 合并多帧 → 添加 WAV header → base64 编码
    → data:audio/wav;base64,<b64>
    → POST /v1/chat/completions
       { "model": "mimo-v2.5-asr",
         "messages": [{"role": "user", "content": [
           {"type": "input_audio", "input_audio": {"data": "...", "format": "wav"}}
         ]}] }
    → choices[0].message.content → 返回文字
```

继承 `stt.STT`，覆写 `_recognize_impl()`。`RecognizeStream` 在收到 `_FlushSentinel` 时发送缓冲的音频帧。非流式：`capabilities=STTCapabilities(streaming=False, interim_results=False)`。

### TTS 插件实现 (`src/mimo_tts.py`)

```
文字
    → POST /v1/chat/completions
       { "model": "mimo-v2.5-tts",
         "messages": [{"role": "assistant", "content": "要说的文字"}],
         "audio": {"voice": "冰糖"} }
    → choices[0].message.audio.data → base64 解码
    → WAV → 提取 PCM → 转为 mono 16-bit 24kHz
    → AudioEmitter.push(pcm)
```

继承 `tts.TTS`，覆写 `synthesize()` 返回 `ChunkedStream`。`SynthesizeStream` 在收到 `_FlushSentinel` 时合成完整句子。非流式：`capabilities=TTSCapabilities(streaming=False)`。

## 关键问题与解决方案

以下是开发过程中遇到的重大问题和根因分析，供后续维护和集成参考。

### 问题 1：Agent 对更换用户"失聪"

**现象**：User-01 离开房间，User-02 进入同一房间后，Agent 无法听到 User-02 的语音。

**根因**：LiveKit Agents SDK 内部的 `_ParticipantAudioInputStream` 在 `_on_track_available()` 中按 `_participant_identity` 过滤音频轨道。`_participant_identity` 在 `_init_task()` 首次运行时设置，且 `_init_task()` **只运行一次，永不再执行**。当第一个用户离开、第二个用户进入时，`_participant_identity` 仍为 "User-01"，User-02 的轨道被 SDK 静默拒绝。

相关 SDK 源码逻辑（`livekit-agents`）：
```python
# _ParticipantAudioInputStream._on_track_available()
if track.identity != self._participant_identity:
    return  # ← 不同用户的音频被拒绝

# AgentSession._init_task() 只运行一次
async def _init_task(self):
    ...  # _participant_identity 在此设置
    # 此方法不会重启，即使后续有新参与者连接
```

**解决方案**：**进程级重启**——检测到用户身份变更时，Agent 进程退出（exit code 42），由 shell 包装脚本自动重新启动。

1. `agent.py` 注册 `participant_connected` 事件处理函数，追踪当前用户身份
2. 检测到不同用户连接时，设置 `_restart_needed` 标志
3. 主循环检测到标志后，调用 `sys.exit(42)`
4. `scripts/run_agent.sh` 包装脚本捕获 exit code 42，自动重启 Agent

**为什么不在进程内重启 AgentSession？**
尝试过进程内重启（关闭旧 session、创建新 session），但仍失败。原因是 SDK 的 Room 对象在进程内仍然复用同一个连接上下文，`_init_task()` 的状态无法真正重置。进程级重启是最可靠的方案。

### 问题 2：已存在的参与者未被检测

**现象**：当 Agent 重启后连接房间时，如果用户已经在房间里（在 Agent 断开期间进入），Agent 不会检测到该用户。

**根因**：`room.on("participant_connected")` 事件只在**新**参与者连接时触发。对于已在房间内的参与者，事件处理函数不会收到通知，导致 `_current_user_identity` 保持为 `None`。

**解决方案**：注册事件处理函数后，手动遍历 `room.remote_participants` 检查已有的非 Agent 参与者：
```python
for p in room.remote_participants.values():
    if not _is_agent(p.identity):
        if _current_user_identity[0] is None:
            _current_user_identity[0] = p.identity
```

### 问题 3：Agent 进程被杀后房间残留

**现象**：手动重启 Agent（切换音色/参数）后，新 Agent 可能异常，无法正确处理音频轨道。

**根因**：进程被 SIGKILL 后，LiveKit Server 仍保留该 participant 的会话 15-30 秒（等待超时）。新 Agent 在此期间以新 identity 连接时，房间内存在旧的 `mimo-agent-*` participant。这个残留 participant 导致 AgentSession 的 track 管理混乱——SDK 可能取消订阅新 Agent 的音频轨道。

**解决方案**：**四层清理防线**（`token_server.py` 的 `_kill_existing_agent()`）：

| 层 | 方法 | 说明 |
|----|------|------|
| 1 | `Popen.kill()` | 通过存储的进程句柄直接终止 |
| 2 | PID 文件 | 读取 `/tmp/mimo_agent.pid`，kill 进程 + 子进程树 (`pgrep -P`) |
| 3 | 进程扫描 | `pgrep -f "python.*src\\.agent"` 兜底清理任何残留 |
| 4 | LiveKit Room API | 通过 Server API 的 `RemoveParticipant` 强制移除旧的 `mimo-agent-*` participant |

**第 4 层是最关键的**——前三层只能杀进程，不能从 LiveKit 房间移除 participant。实现使用 LiveKit Server API：
```
POST /twirp/livekit.RoomService/ListParticipants  → 列出所有 participant
POST /twirp/livekit.RoomService/RemoveParticipant → 移除 stale mimo-agent-*
```

> `agent.py` 中也有独立的 `_cleanup_stale_agents()` 函数，在 Agent 启动时主动清理房间内的旧 Agent participant。两层清理互为补充：token_server 在重启前清理，agent 在启动时再次检查清理。

### 问题 4：聊天记录跨用户可见

**现象**：User-01 在浏览器中的聊天记录，在页面不刷新的情况下切换 User-02 后仍然可见。

**根因**：聊天消息最初仅存储在 DOM 中，`addChatMessage()` 只操作 DOM 节点。离开房间时调用 `$('chat-messages').innerHTML = ''` 清空。但如果页面不刷新且多次加入/离开，DOM 状态不可靠。

**解决方案**：使用 `localStorage` 持久化聊天记录，key 格式为 `mimo_chat_{room}_{user}`，实现按用户+房间隔离：

| 场景 | 行为 |
|------|------|
| 同一用户重进同一房间 | `loadChatMessages()` 从 localStorage 恢复历史记录 |
| 不同用户进入同一房间 | key 不同，看不到其他人的聊天 |
| 同一用户进入不同房间 | key 不同，看不到其他房间的聊天 |

- `saveChatMessages()` 在每次 `addChatMessage()` 后调用，序列化 DOM 中的消息为 JSON 写入 localStorage
- `loadChatMessages()` 在 `RoomEvent.ConnectionStateChanged` 为 `'connected'` 时调用（此时 `currentRoom` 和 `currentUser` 已设置）
- `leaveRoom()` 清空 DOM 中的 `chat-messages` 和 `currentRoom`/`currentUser`

### 问题 5：视频面板在纯音频场景下错误显示

**现象**：Agent 连接后（纯音频，无视频轨道），`remote-video-wrapper` 面板仍然可见，显示空白视频区域。

**根因**：`RoomEvent.ParticipantConnected` 事件处理函数中无条件调用了 `$('remote-video-wrapper').classList.remove('hidden')`。所有参与者（包括纯音频的 Agent）连接时都会触发此事件，导致视频面板在不需要时被显示。

**解决方案**：
- 从 `ParticipantConnected` 处理函数中移除无条件的 `classList.remove('hidden')`
- 仅在 `TrackSubscribed` 事件中收到 `kind === 'video'` 轨道时才显示视频面板
- 在 `ParticipantDisconnected` 事件中添加 `classList.add('hidden')` 隐藏视频面板

### 问题 6：聊天消息实时推送

**现象**：前端需要实时显示用户说的话和 AI 的回答，不能等到页面刷新。

**解决方案**：通过 LiveKit Data Channel（`room.local_participant.publish_data()`）发送 JSON 消息：
- `agent.py` 创建 `asyncio.Queue` + 后台 `_data_publisher` 协程，确保实时送达
- `on_user_transcribed` → 发布 `{"type": "user_speech", "text": "..."}` 
- `on_conversation_item_added` → 发布 `{"type": "agent_speech", "text": "..."}`
- 前端 `RoomEvent.DataReceived` 接收 → 调用 `addChatMessage()` 渲染 + 持久化

使用队列模式而非直接 `publish_data()` 是为了避免协程阻塞和消息顺序问题。

## API 端点

Token Server (`localhost:3001`) 提供以下 API：

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/token?room=X&user=Y` | 生成 LiveKit 连接 Token（含当前音色/VAD/LLM 配置） |
| `GET` | `/api/voices` | 获取音色列表 + 当前音色 + 筛选选项 |
| `GET` | `/api/voice` | 获取当前音色 |
| `POST` | `/api/voice` | 切换音色 `{"voice": "茉莉"}` → 自动重启 Agent |
| `GET` | `/api/vad` | 获取 VAD 配置 |
| `POST` | `/api/vad` | 更新 VAD 配置 → 自动重启 Agent |
| `GET` | `/api/llm` | 获取 LLM 配置（思维链开关） |
| `POST` | `/api/llm` | 更新 LLM 配置 → 自动重启 Agent |
| `GET` | `/` | 前端页面 (web/index.html) |

### Agent 重启流程

切换音色、VAD 参数、LLM 配置时会触发 Agent 重启：

```
POST /api/voice (或其他配置端点)
  → _kill_existing_agent()
    → Layer 1: Popen.kill()
    → Layer 2: PID 文件 + 进程树清理
    → Layer 3: pgrep 兜底扫描
    → sleep(1)
    → Layer 4: LiveKit Room API 移除 stale participant
  → subprocess.Popen(["bash", "scripts/run_agent.sh"])
  → sleep(5) 等待 Agent 初始化
  → 返回响应（含 agent_restarted: true）
```

Agent 由包装脚本 `run_agent.sh` 启动，脚本会：
1. 将自身 PID 写入 `/tmp/run_agent_wrapper.pid`
2. 循环启动 `python -m src.agent`
3. 如果 Agent 退出码为 42 → sleep 1s → 重新启动（用户切换场景）
4. 如果 Agent 退出码为其他值 → 停止循环（正常关闭或错误）

## 快速启动

### 前置条件

- Python 3.10+ 和 `uv` 包管理器
- Redis 和 LiveKit Server 二进制文件（放置于 `../AICC BYOA/tools/` 或修改 `start` 脚本中的 `TOOLS_DIR`）
- `.env` 中配置 `MIMOAPIKEY`（参考 `.env.example`）

### 安装依赖

```bash
uv sync
```

### 一键启动

```bash
./start
```

启动脚本会依次检查并启动以下服务：

| 服务 | 端口 | 说明 |
|------|------|------|
| Redis | 6379 | 消息队列，LiveKit Server 依赖 |
| LiveKit Server | 7880/7881 | WebRTC 信令服务器 |
| Token Server | 3001 | HTTP API + 前端页面 |
| Voice Agent | — | AI 语音助手，连接 LiveKit 房间 |

如果服务已在运行，脚本会自动跳过，不会重复启动。

启动成功后访问 **http://localhost:3001**，允许麦克风和摄像头权限，开始和 AI 对话。

### 一键停止

```bash
./stop
```

按依赖逆序停止所有服务：Voice Agent → Token Server → LiveKit Server → Redis。

### 日志查看

```bash
tail -f /tmp/agent.log              # Agent 日志
tail -f /tmp/mimo_livekit.log       # LiveKit Server 日志
tail -f /tmp/mimo_token_server.log  # Token Server 日志
tail -f /tmp/mimo_redis.log         # Redis 日志
```

## 配置

所有配置通过 `.env` 文件管理：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `MIMOAPIKEY` | MiMo API 密钥 | (必填) |
| `MIMO_BASE_URL` | MiMo API 地址 | `https://token-plan-cn.xiaomimimo.com/v1` |
| `LIVEKIT_URL` | LiveKit Server 地址 | `ws://localhost:7880` |
| `LIVEKIT_API_KEY` | LiveKit API Key | `devkey` |
| `LIVEKIT_API_SECRET` | LiveKit API Secret | `secretsecretsecretsecret1234` |
| `ROOM_NAME` | 房间名 | `demo-room` |
| `TOKEN_SERVER_PORT` | Token 服务端口 | `3001` |

### 运行时配置文件

Agent 运行时配置通过文件传递（由 Token Server 的 API 写入）：

| 文件 | 内容 | 示例 |
|------|------|------|
| `/tmp/mimo_voice.txt` | 当前音色名 | `冰糖` |
| `/tmp/mimo_vad.json` | VAD 参数 | `{"min_silence_duration": 0.25, "min_speech_duration": 0.3}` |
| `/tmp/mimo_llm.json` | LLM 配置 | `{"thinking_enabled": false}` |
| `/tmp/mimo_agent.pid` | Agent 进程 PID | `12345` |
| `/tmp/run_agent_wrapper.pid` | 包装脚本 PID | `12344` |
| `/tmp/agent.log` | Agent 日志 | (追加写入) |

## 音色列表

| 音色 | 语言 | 性别 |
|------|------|------|
| 冰糖 | 中文 | 女性（默认） |
| 茉莉 | 中文 | 女性 |
| 苏打 | 中文 | 男性 |
| 白桦 | 中文 | 男性 |
| Mia | 英文 | 女性 |
| Chloe | 英文 | 女性 |
| Milo | 英文 | 男性 |
| Dean | 英文 | 男性 |

## 技术栈

| 层 | 技术 |
|----|------|
| 实时通信 | LiveKit Server (WebRTC) + LiveKit JS SDK (CDN, v2.19.1) |
| AI Agent 框架 | LiveKit Agents SDK (Python) |
| VAD | Silero VAD (本地运行，`livekit-plugins-silero`) |
| ASR | MiMo-V2.5-ASR (自定义插件 `mimo_stt.py`) |
| LLM | MiMo-V2.5-Pro (通过 `livekit-plugins-openai` 的 `openai.LLM`) |
| TTS | MiMo-V2.5-TTS (自定义插件 `mimo_tts.py`) |
| 前端 | 纯 HTML5 + CSS3 + JavaScript（无框架，CDN 加载 SDK） |
| 包管理 | uv |
| 进程管理 | shell 包装脚本 + PID 文件 + exit code 语义 |

## 集成到其他系统

### 作为子模块/组件集成

如果要将此项目集成到更大的系统中，关键文件是：

1. **`src/agent.py`** — 核心 Agent 逻辑。可作为独立模块导入：
   ```python
   from src.agent import create_session, _cleanup_stale_agents
   session = create_session()  # 返回配置好的 AgentSession
   ```

2. **`src/token_server.py`** — Token 生成 + Agent 管理。可作为 Flask/FastAPI 路由嵌入：
   ```python
   from src.token_server import _restart_agent, _kill_existing_agent
   ```

3. **`src/mimo_stt.py` / `src/mimo_tts.py`** — 自定义插件。可注册为 LiveKit Agents 的 STT/TTS provider。

### 关键集成注意事项

- **MiMo API 的 chat/completions 端点**不是标准 OpenAI 格式，LLM 可用 `openai.LLM(base_url=...)` ，但 STT/TTS 必须用自定义插件
- **`auto_subscribe=1`** 必须在 LiveKit 连接 URL 中包含（SDK 默认已设置），否则 Agent 无法收到用户音频
- **Agent 不支持多用户同时对话**（SDK 限制），当前通过进程重启切换用户
- **LiveKit Server API** 需要 `room_admin` 权限的 token 才能调用 `ListParticipants` / `RemoveParticipant`

## License

MIT
