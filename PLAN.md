# LiveKit + MiMo API 本地音视频智能对话 Demo

## 这是什么？

一个运行在你电脑上的**网页版音视频通话应用**，接通后有一个 AI 语音助手和你对话。

你打开浏览器，允许麦克风和摄像头，就能和 AI **像打电话一样自然交流**——你说中文，AI 用中文回答你，延迟很低，体验流畅。

## 功能特性

| 功能 | 说明 |
|------|------|
| &#x1f4f9; 视频通话 | 浏览器采集摄像头画面，实时传输 |
| &#x1f3a4; 音频对话 | 浏览器采集麦克风，AI 语音回复 |
| &#x1f916; AI 语音助手 | 你说一句话，AI 理解后用语音回答 |
| &#x1f310; 纯本地运行 | 媒体服务器在本机，音视频数据不出机器 |
| &#x2699;&#xfe0f; 中文优化 | 语音识别和合成均配置中文 |

## 用到的技术是什么？

为了让浏览器和 AI 之间能互相"打电话"，需要三层配合：

### 第 1 层：实时通信（LiveKit Server）

> **通俗理解**：就像微信/钉钉的视频通话功能，负责把音视频数据在浏览器和 AI 之间传输。

LiveKit 是一个开源的 WebRTC 服务器，运行在 Docker 中。它提供：

- **信令服务**：建立通话连接（"拨号"）
- **媒体路由**：转发音视频数据（低延迟 UDP 传输）
- **房间管理**：多个参与者加入同一个"房间"

你的浏览器把麦克风音频发给 LiveKit，LiveKit 转发给 AI Agent；AI Agent 生成的语音发回 LiveKit，再传到你的浏览器播放。

### 第 2 层：AI 语音管线（Python Voice Agent）

> **通俗理解**：这是 AI 助手的"大脑"和"嘴巴"，负责听懂你说什么、思考如何回答、再把回答说出来。

按下图顺序依次处理：

```
你说一句话
    │
    ▼
┌─────────────┐
│  VAD         │  ← 检测你开始说话和停止说话的时刻
│  语音活动检测  │     (Silero VAD，本地运行)
└──────┬──────┘
       │ 语音片段
       ▼
┌─────────────┐
│  ASR         │  ← 把语音转成文字 ("你好" → "你好")
│  语音识别     │     (MiMo-V2.5-ASR)
└──────┬──────┘
       │ 文字
       ▼
┌─────────────┐
│  LLM         │  ← 理解文字，生成回复 ("你好" → "你好呀！有什么我可以帮你的？")
│  大语言模型   │     (MiMo-V2.5-Pro)
└──────┬──────┘
       │ 回复文字
       ▼
┌─────────────┐
│  TTS         │  ← 把回复文字转成语音
│  语音合成     │     (MiMo-V2.5-TTS)
└──────┬──────┘
       │ 语音
       ▼
AI 说给你听
```

### 第 3 层：用户界面（网页）

> **通俗理解**：你看到的网页界面，有视频画面和控制按钮。

纯 HTML 页面，使用 LiveKit JS SDK 连接服务器，展示视频画面，提供麦克风/摄像头开关。

---

## 为什么 AI 模型要通过 MiMo API？

MiMo API 提供了三个专为语音对话优化的模型：

| 模型 | 做什么 | 类比 |
|------|--------|------|
| `mimo-v2.5-asr` | 语音转文字 | 耳朵 |
| `mimo-v2.5-pro` | 理解+推理+生成 | 大脑 |
| `mimo-v2.5-tts` | 文字转语音 | 嘴巴 |

这三个模型性能好、延迟低，而且访问方式统一（都通过同一个 API 端点），简化了代码。

---

## 技术实现验证

全部三个模型都通过 `POST /v1/chat/completions` 端点调用，格式如下：

| 模型 | 请求格式 | 响应格式 |
|------|---------|---------|
| **LLM** `mimo-v2.5-pro` | 标准 OpenAI `{"messages": [{"role": "user", "content": "..."}]}` | `choices[0].message.content` |
| **ASR** `mimo-v2.5-asr` | `content: [{type: "input_audio", input_audio: {data: "data:audio/wav;base64,..."}}]` | `choices[0].message.content` (文字) |
| **TTS** `mimo-v2.5-tts` | `role: "assistant"`, `content: "要说的文字"` | `choices[0].message.audio.data` (base64 WAV, 24kHz) |

ASR 支持 `stream: true` (SSE 流式响应)，TTS 为非流式（返回完整音频）。

---

## 架构图

```
┌──────────────────────────────────────────────────────────────┐
│                        你的本地机器                            │
│                                                               │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │                   Docker Compose                         │ │
│  │                                                          │ │
│  │  ┌──────────┐              ┌───────────────────────┐    │ │
│  │  │  Redis   │              │   LiveKit Server       │    │ │
│  │  │  (缓存)   │◄────────────│                        │    │ │
│  │  │  :6379   │             │  :7880  HTTP / WS 信令  │    │ │
│  │  └──────────┘              │  :7881  TCP 备用        │    │ │
│  │                            │  :50000-50050 UDP 媒体   │    │ │
│  │                            └───────────┬─────────────┘    │ │
│  └────────────────────────────────────────┼──────────────────┘ │
│                                           │                    │
│  ┌────────────────────────────────────────┼──────────────────┐ │
│  │                     Python Voice Agent                     │ │
│  │                     (src/agent.py)                         │ │
│  │                                                            │ │
│  │   ┌──────────┐    ┌──────────┐    ┌──────────┐    ┌────┐ │ │
│  │   │ Silero   │───→│ MimoSTT  │───→│openai.LLM│───→│Mimo│ │ │
│  │   │ VAD      │    │ (自定义)  │    │(base_url)│    │TTS │ │ │
│  │   │ (本地)   │    │          │    │          │    │(自 │ │ │
│  │   │          │    │ mimo     │    │ mimo     │    │定  │ │ │
│  │   │          │    │ v2.5-asr │    │ v2.5-pro │    │义) │ │ │
│  │   └──────────┘    └──────────┘    └──────────┘    └────┘ │ │
│  └──────────────────────────────────────────────────────────┘ │
│                                           │                    │
│  ┌────────────────────────────────────────┼──────────────────┐ │
│  │            Token Server + 前端                             │ │
│  │            (src/token_server.py :3001)                     │ │
│  │            + web/index.html                                │ │
│  │                                                            │ │
│  │   浏览器 ──→ http://localhost:3001                         │ │
│  │   页面有视频画面 + 麦克风/摄像头开关                         │ │
│  └──────────────────────────────────────────────────────────┘ │
│                                           │                    │
└───────────────────────────────────────────┼────────────────────┘
                                            │ HTTPS
                                    ┌───────┴────────────┐
                                    │  MiMo API (公网)     │
                                    │  token-plan-cn      │
                                    │  .xiaomimimo.com/v1 │
                                    │                     │
                                    │  ASR / LLM / TTS     │
                                    └────────────────────┘
```

---

## 项目结构

```
livekit/
├── docker-compose.yml       # Docker: LiveKit Server + Redis
├── livekit.yaml             # LiveKit Server 配置 (dev mode)
├── pyproject.toml           # Python 项目配置 (uv)
├── .env                     # 密钥和配置 (不提交 Git)
├── .env.example             # 配置模板（可提交）
├── .gitignore               # Git 忽略规则
├── PLAN.md                  # 本文件
├── scripts/
│   └── verify_mimo_api.py   # API 兼容性验证脚本
├── src/
│   ├── __init__.py          # Python 包标记
│   ├── agent.py             # 🎯 Voice Agent 入口
│   ├── mimo_stt.py          # 自定义语音识别插件
│   ├── mimo_tts.py          # 自定义语音合成插件
│   └── token_server.py      # Token 生成 + HTTP 服务
└── web/
    └── index.html           # 前端通话界面
```

---

## 快速启动

### 前置条件

- Python 3.10+ 已安装
- `uv` 包管理器已安装
- 已配置 `.env` 中的 `MIMOAPIKEY`

> **注意**：LiveKit Server 和 Redis 无需 Docker！项目已提供独立二进制文件下载脚本。如果你有 Docker，也可以用 `docker compose up -d` 一键启动。

### 安装和运行

```bash
# 1. 安装 Python 依赖
uv pip install --python .venv/bin/python \
  livekit-agents livekit-plugins-openai livekit-plugins-silero \
  python-dotenv aiohttp

# 2. 下载并启动 Redis (如未安装)
curl -fsSL "https://download.redis.io/releases/redis-7.2.5.tar.gz" -o /tmp/redis.tar.gz
cd /tmp && tar xzf redis.tar.gz && cd redis-7.2.5 && make -j4
/tmp/redis-7.2.5/src/redis-server --port 6379 --daemonize yes

# 3. 下载并启动 LiveKit Server (如未安装)
curl -fsSL "https://github.com/livekit/livekit/releases/download/v1.12.0/livekit_1.12.0_linux_amd64.tar.gz" -o /tmp/livekit-server.tar.gz
tar xzf /tmp/livekit-server.tar.gz -C /tmp
/tmp/livekit-server --dev --config livekit.yaml --node-ip=127.0.0.1 &

# 4. 启动 Token Server
.venv/bin/python src/token_server.py &
# 浏览器访问 http://localhost:3001

# 5. 启动 Voice Agent
.venv/bin/python -m src.agent dev

# 6. 浏览器打开 http://localhost:3001
# 输入房间名，点击"加入"，开始和 AI 对话！
```

---

## 关键文件说明

| 文件 | 作用 |
|------|------|
| [src/agent.py](src/agent.py) | Voice Agent 主入口，组装 VAD → STT → LLM → TTS 管线 |
| [src/mimo_stt.py](src/mimo_stt.py) | 自定义 ASR 插件，将 PCM 音频转 WAV base64 发送到 MiMo API |
| [src/mimo_tts.py](src/mimo_tts.py) | 自定义 TTS 插件，从 MiMo API 获取 base64 WAV 并解码为 PCM |
| [src/token_server.py](src/token_server.py) | HTTP 服务：生成 LiveKit 连接 Token + 托管前端页面 |
| [web/index.html](web/index.html) | 纯 HTML 前端，使用 LiveKit JS SDK (CDN) |
| [docker-compose.yml](docker-compose.yml) | Docker Compose 配置 |
| [livekit.yaml](livekit.yaml) | LiveKit Server 配置文件 |
| [scripts/verify_mimo_api.py](scripts/verify_mimo_api.py) | API 兼容性验证脚本 |

---

## 配置

所有配置通过 `.env` 文件管理（参考 `.env.example`）：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `MIMOAPIKEY` | MiMo API 密钥 | (必填) |
| `MIMO_BASE_URL` | MiMo API 地址 | `https://token-plan-cn.xiaomimimo.com/v1` |
| `LIVEKIT_URL` | LiveKit Server 地址 | `ws://localhost:7880` |
| `LIVEKIT_API_KEY` | LiveKit API Key | `devkey` |
| `LIVEKIT_API_SECRET` | LiveKit API Secret | (dev mode 自动) |
| `TOKEN_SERVER_PORT` | Token 服务端口 | `3001` |
