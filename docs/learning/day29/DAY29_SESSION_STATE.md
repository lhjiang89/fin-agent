# Day 29：会话状态设计与 SQLite 持久化

## 目标

为多轮 Agent 建立明确、可跨 CLI 进程读取的线程状态。本日只负责定义、保存和读取状态；尚未让模型从历史状态补全追问，该行为留给 Day 30。

## 状态模型

主键是 `(user_id, thread_id)`，因此同一个 thread ID 在不同用户下对应不同记录。

| 字段 | 含义 | 例子 |
|---|---|---|
| `user_id` | 状态所属用户 | `local` |
| `thread_id` | 对话线程 ID | `tencent-research-01` |
| `symbol` | 最近一次问题明确提到的标的 | `HK.00700` |
| `cutoff` | 最近一次运行的可见数据截止日 | `2026-11-19` |
| `latest_evidence_ids` | 最近一次工具结果中的证据标识 | 公告 `chunk_id` 或公告 `source_id` |
| `last_question` | 最近一次原始问题，供后续追问解析使用 | `查询腾讯 2026 年中期 MAU` |
| `updated_at` | 状态最后更新时间，UTC ISO 8601 | `...+00:00` |

数据保存在 `.state/fin_agent.sqlite3`。SQLite 表以 `(user_id, thread_id)` 为复合主键，并将证据 ID 编码为 JSON。每次成功完成 Agent 运行后，CLI 会更新该线程记录。

## 运行方式

继续使用同一个用户和线程 ID 发起问题；SQLite 文件在进程退出后仍保留：

```sh
python -m scripts.run_agent \
  --user-id local \
  --thread-id tencent-research-01 \
  --as-of 2026-11-19 \
  --question '查询腾讯 2026 年中期 MAU'
```

关闭该进程后，重新打开终端读取已保存状态，不会调用模型或 Futu：

```sh
python -m scripts.run_agent \
  --user-id local \
  --thread-id tencent-research-01 \
  --show-session
```

可用 `--state-db /path/to/session.sqlite3` 指定数据库路径。数据库默认位于 `.state/`，已加入 `.gitignore`，不会随代码提交。

## 边界与后续

- 状态按用户和线程复合键隔离；读取时必须同时提供两者。
- 本日不会把历史消息自动拼进 DeepSeek 请求，也不会把缺少标的的追问自动改写。Day 30 将实现明确值优先、缺失时按线程状态补全、状态也缺失时澄清。
- `cutoff` 是最新一次运行的截止日，不代表永久固定的用户偏好；每次新请求的 `--as-of` 仍由用户显式传入。
- 当前 CLI 用户 ID 默认是 `local`，适用于单机学习项目。服务化后必须由认证层提供可信的 user ID，不能让客户端任意冒充其他用户。
- 最新证据 ID 是可回查引用的索引，不是证据正文副本；原文仍由公告快照和工具负责。
