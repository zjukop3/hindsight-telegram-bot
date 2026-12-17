# Hindsight Telegram Bot

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![Powered by Hindsight](https://img.shields.io/badge/powered%20by-hindsightai%2Fhindsight-8a2be2.svg)](https://github.com/hindsightai/hindsight)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](./CONTRIBUTING.md)

> 把 [Hindsight](https://github.com/hindsightai/hindsight) 的长期记忆能力，变成一个能在 Telegram 里随手聊天的私人助理。
>
> A Telegram front-end for [Hindsight](https://github.com/hindsightai/hindsight): a private assistant that actually remembers you across sessions.

---

## 生态说明

本项目是 **[hindsightai/hindsight](https://github.com/hindsightai/hindsight) 的社区生态补充（companion repo）**，不是官方主项目，也不替代主项目。

- 记忆引擎、检索算法、Benchmark、SDK 全部属于主项目，本项目**不重新实现任何记忆算法**。
- 本项目只做两件事：Telegram 传输层（收消息 / 回消息）和 Prompt 组装（把检索到的记忆塞进上下文）。
- 如果你关心记忆质量、性能、架构设计，请直接看主项目与它的 [文档](https://hindsight.ai/oss)。

---

## 为什么有这个项目

1. **入口太远。** Hindsight 提供的是 SDK 和 API，而大多数人真正想聊天的地方是 Telegram。
2. **胶水代码重复。** 每个想接 Hindsight 的人都得重写一遍消息路由、用户隔离、记忆注入、错误兜底。
3. **需要一个最小示范。** 这个 repo 同时是一个**可读的参考实现**：告诉你怎样把 Hindsight 塞进一个真实的对话产品，而不是一个 notebook。

一句话：让 Hindsight 从「会学习的记忆层」变成「今天就能用的私人助理」。

---

## 特性

- **跨会话记忆**：每个 Telegram 用户一个独立 namespace，重启不丢，换会话不串。
- **自动 + 手动记忆**：普通消息自动入库，也可以用 `/remember` 精确写入一条。
- **记忆注入**：每次对话前先检索相关记忆，注入 system prompt，模型无需被提醒就会遵循你的偏好。
- **零凭证可跑**：没配 Hindsight key 时自动回落到本地 JSON backend，clone 下来就能跑通全流程。
- **单一适配层**：所有上游 SDK 调用集中在 `HindsightBackend` 一个类里，SDK 变了只改一处。
- **全异步**：`python-telegram-bot` v21 + `httpx`，不阻塞事件循环。
- **协议化存储**：`MemoryBackend` 是个 Protocol，想换 Redis / Postgres / 别的向量库，实现三个方法即可。

---

## 安装

```bash
git clone https://github.com/your-org/hindsight-telegram-bot.git
cd hindsight-telegram-bot
python -m venv .venv && source .venv/bin/activate
pip install -e '.[hindsight]'
```

不需要 Hindsight SDK 的话（只用本地 JSON 记忆）直接：

```bash
pip install -e .
```

---

## 配置

复制 `.env.example` 为 `.env`，按需填写：

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | ✅ | 从 [@BotFather](https://t.me/BotFather) 拿到的 token |
| `HINDSIGHT_API_KEY` | ⭕ | 有则启用 Hindsight backend，没有则使用本地 JSON |
| `HINDSIGHT_BASE_URL` | ⭕ | 自托管 / OSS 实例地址 |
| `HINDSIGHT_BANK` | ⭕ | 记忆 bank 名，默认 `telegram` |
| `HINDSIGHT_NAMESPACE_PREFIX` | ⭕ | namespace 前缀，默认 `tg` |
| `OPENAI_API_KEY` | ⭕ | 不配则只回显检索到的记忆，不调用 LLM |
| `OPENAI_MODEL` | ⭕ | 默认 `gpt-4o-mini` |
| `OPENAI_BASE_URL` | ⭕ | 任何兼容 OpenAI 协议的端点 |
| `LOCAL_MEMORY_PATH` | ⭕ | 本地记忆文件，默认 `data/local_memory.json` |
| `LOG_LEVEL` | ⭕ | 默认 `INFO` |

---

## 快速上手

```bash
cp .env.example .env
# 填入 TELEGRAM_BOT_TOKEN，可选填入 HINDSIGHT_API_KEY / OPENAI_API_KEY
hindsight-telegram-bot
```

然后在 Telegram 里找到你的 bot，发 `/start`。

### 命令

| 命令 | 作用 |
| --- | --- |
| `/start` / `/help` | 使用说明 |
| `/remember <内容>` | 手动写入一条长期记忆 |
| `/recall <关键词>` | 查看我记住的相关内容 |
| `/forget` | 清空你这个用户在本 bot 上的全部记忆 |

### 当库用

记忆层是独立的，可以脱离 bot 复用：

```python
import asyncio

from hindsight_telegram_bot.memory import LocalJSONBackend, MemoryService

memory = MemoryService(LocalJSONBackend('data/local_memory.json'))


async def demo() -> None:
    await memory.remember(42, '用户偏好简洁的中文回答，不要客套话')
    hits = await memory.recall(42, '回答风格')
    for hit in hits:
        print(hit.score, hit.text)


asyncio.run(demo())
```

换成 Hindsight 只需要换 backend：

```python
from hindsight_telegram_bot.memory import HindsightBackend, MemoryService

memory = MemoryService(HindsightBackend(api_key='...'), 'tg')
```

---

## 目录结构

```text
hindsight-telegram-bot/
├── pyproject.toml
├── LICENSE
└── src/hindsight_telegram_bot/
    ├── __init__.py
    ├── memory.py   # 记忆层：HindsightBackend / LocalJSONBackend / MemoryService
    └── bot.py      # Telegram 入口：命令、消息路由、LLM 调用
```

---

## 与主项目的关系

| | [hindsightai/hindsight](https://github.com/hindsightai/hindsight) | 本项目 |
| --- | --- | --- |
| 定位 | Agent Memory That Learns，记忆引擎本体 | Telegram 接入层与使用示范 |
| 责任 | 记忆抽取、检索、学习、Benchmark、SDK | 消息收发、用户隔离、prompt 组装 |
| 依赖方向 | 独立 | 依赖主项目的 SDK / API |

遇到记忆召回不准、性能、算法层面的问题，请去主项目提 issue；遇到 Telegram 相关的问题（webhook、命令、部署）欢迎在本 repo 讨论。

---

## Roadmap

- [ ] 群聊支持：多用户共享/隔离两种 memory bank 策略
- [ ] 用 LLM 做记忆抽取，而不是把整条消息直接入库
- [ ] 语音消息转写后写入记忆
- [ ] `/memories` 可视化浏览与单条删除
- [ ] Dockerfile + Railway / Fly.io 一键部署
- [ ] pytest 覆盖 memory 与 handler 层，加 GitHub Actions CI
- [ ] 支持 webhook 模式（当前为 long polling）

---

## License

[MIT](./LICENSE)。本项目是基于 MIT 协议的 [hindsightai/hindsight](https://github.com/hindsightai/hindsight) 构建的独立社区项目，与 Hindsight 团队无隶属关系。

---

---

# Hindsight Telegram Bot (English)

A Telegram front-end for [Hindsight](https://github.com/hindsightai/hindsight), the agent memory system that learns.

This is a **community companion repo**, not the official project and not a replacement for it. Hindsight owns the memory engine, retrieval algorithms, benchmarks and SDKs. This repo only owns the Telegram transport layer and prompt assembly.

### Why

Hindsight gives you a memory API. Most people want a chat window. This repo is the minimal, readable glue: user isolation, memory injection, graceful fallback, no magic.

### Features

- Per-user namespaces, memory survives restarts
- Auto-ingest of messages plus explicit `/remember`
- Retrieved memories injected into the system prompt before every turn
- Runs with zero credentials (falls back to a local JSON backend)
- One adapter class (`HindsightBackend`) isolates every upstream SDK call
- Fully async: `python-telegram-bot` v21 + `httpx`

### Quick start

```bash
git clone https://github.com/your-org/hindsight-telegram-bot.git
cd hindsight-telegram-bot
python -m venv .venv && source .venv/bin/activate
pip install -e '.[hindsight]'
cp .env.example .env   # add TELEGRAM_BOT_TOKEN
hindsight-telegram-bot
```

Commands: `/start`, `/remember <text>`, `/recall <query>`, `/forget`.

### License

MIT. Independent community project, not affiliated with the Hindsight team.