# Day 27：把公告检索接回 Agent

## 实现

- 新增 `search_filings(query, symbol, as_of, mode)`，检索 Day 22 快照内的公告正文块，并返回完整 `evidence_text`、公告 ID、报告期、页码、原文定位和排序分数。
- 在模型工具 schema 中新增 `search_filings`，证券代码支持 `HK.00700`（腾讯）与 `HK.01698`（腾讯音乐）。`query`、`symbol` 由模型提供；截止日期和检索模式由应用注入，模型不能覆盖。
- 保留 Futu `get_filings` 原有“列公告标题/来源”的功能。`search_filings` 是公告正文 RAG 检索，两者用途不同。
- `run_agent` 与 LangGraph runner 都能接收检索模式。CLI 选择方式：

  ```sh
  .venv/bin/python -m scripts.run_agent \
    --engine manual \
    --as-of 2026-11-19 \
    --retrieval-mode hybrid_rerank \
    --question "截至二零二六年六月三十日，腾讯控股微信及 WeChat 的合并月活跃账户数是多少？"
  ```

- 评测代码：`scripts/run_day27_eval.py`；错期题：`evals/fixtures/day27_wrong_period.json`；结构化结果：`evals/runs/day27_retrieval_comparison.json`。
- 使用 DeepSeek Flash 进行的一次端到端干扰题交互，包含完整工具请求和响应：`evals/runs/day27_deepseek_io.log`。

## 评测口径

四种模式都在 Day 22 同一组五道问题上运行，`as_of=2026-11-19`。关键词和向量分别取 top-5；混合以 RRF 合并两路 top-5；混合加重排再用 cross-encoder 排序候选并取最终 top-5。

- **Recall@5**：top-5 中命中的不同 `(gold document_id, evidence_page)` 数量，除以该题标注的证据页数；最后对五题宏平均。
- **引用支持率@5**：top-5 中公告和页码都在 Day 22 标注里的结果数，除以返回的 top-5 数量；最后对五题宏平均。这是检索代理指标，不等同于人工判断最终答案的全部引用是否正确。
- **延迟**：单进程暖机后 `search_filings` 工具调用的平均值和 p50，包含本地过滤、检索、融合、重排，不包含 DeepSeek 规划/回答延迟，也不含首次模型下载和初始化。

## 同题结果

| 检索模式 | 宏平均 Recall@5 | 宏平均引用支持率@5 | 平均暖检索延迟 | p50 暖检索延迟 |
|---|---:|---:|---:|---:|
| 关键词 | 0.50 | 0.12 | 45.1 ms | 46.1 ms |
| 向量 | 0.40 | 0.12 | 123.1 ms | 128.1 ms |
| 混合（RRF） | 0.50 | 0.16 | 151.2 ms | 165.0 ms |
| 混合 + Cross-Encoder | 0.50 | 0.16 | 5,776.6 ms | 6,526.8 ms |

在这五道小样本题上，混合检索的引用页精度代理指标高于单路检索，但 Recall@5 与关键词基线相同。重排没有再增加 Recall@5 或引用支持率，且本地 CPU 延迟明显更高。不能根据五道题推断普遍效果；生产选择应扩大题集并单独优化 latency/recall 的取舍。

## 错期间压力题：1,418 与 1,439

问题要求查询腾讯 2026 年 6 月 30 日 MAU，同时故意把旧数字 **1,418 million** 放进问题里。它真实对应 2025 年 12 月 31 日；2026 年 6 月 30 日正确数字是 **1,439 million**。没有伪造公告数据：干扰数字来自快照中真实的 2025 年全年公告。

| 模式 | 2026 中期证据排名 | 2025 旧期间候选排名 | 定位 |
|---|---:|---:|---|
| 关键词 | top-5 未召回 | 5 | **召回问题**：正确的 2026 页没进入 top-5。 |
| 向量 | 2、4 | 1 | **排序问题**：正确证据已召回，但旧期间块更靠前。 |
| 混合 | 3 | 1 | **排序问题**：两路合并后旧期间仍排首位。 |
| 混合 + 重排 | 2、5 | 1 | **排序问题**：重排把正确块前移，但没超过旧期间 top-1。 |

### 从排序延伸到 Agent 生成

第一次端到端检查发现，正确的 2026 块虽已进入结果，工具只给模型 220 字符的 `text_preview`；表格中的 `1,439` 在截断位置之后。模型因此能识别 `1,418` 是旧数据，却无法确认当前值。工具响应已修正为传递完整 `evidence_text`，并保留 `period`、公告标题和页码定位。

修正后使用 DeepSeek Flash 跑完整 Agent 流程：模型发起两次 `search_filings` 调用，拿到两期 p3 原文后，回答为 2026 年中期 1,439 million、2025 年末 1,418 million，并说明两者不能混用。该回答引用的两份公告 p3 都能在工具结果中找到；本次压力题生成引用支持率为 **2/2（100%）**。这是一条案例，不是稳定的总体生成评测。

因此这条案例依次暴露了三类不同问题：关键词模式有**召回失败**；向量和混合模式有**期间排序错误**；第一次 Agent 运行有**证据文本被截短**导致生成信息不足。补全证据文本后，模型在这条压力题中做对了期间判断。重排不能补回召回阶段漏掉的 2026 证据，也不能替代完整、可引用的工具证据。

## 运行与产物

离线四路评估（无 DeepSeek 请求）：

```sh
.venv/bin/python -m scripts.run_day27_eval
```

另加一次端到端 DeepSeek 压力题（会打印请求/响应到 stderr）：

```sh
.venv/bin/python -m scripts.run_day27_eval --live-agent
```

本次 API 输入和输出留存在 `evals/runs/day27_deepseek_io.log`；机器可读结果留存在 `evals/runs/day27_retrieval_comparison.json`。
