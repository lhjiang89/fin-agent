# Day 26：RRF 融合与 Cross-Encoder 重排

## 实现

- `fin_agent/hybrid_retrieval.py`：通用 RRF 融合和 cross-encoder 重排。
- `scripts/run_day26_hybrid.py`：读取 Day24/Day25 固定结果，将两边 top-5 的并集做 RRF，再对候选逐个重排。
- `evals/runs/day26_hybrid_rerank.json`：逐题保留并集候选的 `pre_rerank_rank`、`rrf_score`、`rerank_score`、`post_rerank_rank` 和引用页。

RRF 使用排名而不直接混加关键词分数与向量余弦分数：

```text
RRF(d) = Σ 1 / (k + rank_i(d))
```

本次 `k=60`，每路先取 top-5，再合并去重。RRF 的候选范围最多 10 块。第二阶段使用本地 INT8 的多语言 BGE-Reranker-v2-M3 cross-encoder；cross-encoder 同时读取问题和块文本，输出相关性分数，再按分数重排。该模型是 FastEmbed 0.7.4 未内置的模型，因此通过其 `add_custom_model` 接口注册 ONNX 量化权重。FastEmbed 的 cross-encoder 接口及 BGE reranker 的多语言用途见[官方实现说明](https://github.com/qdrant/fastembed#rerankers)和[模型卡](https://huggingface.co/BAAI/bge-reranker-v2-m3)。量化 ONNX 权重约 571 MB，模型文件见[此处](https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/blob/main/onnx/model_int8.onnx)。

cross-encoder 分数是模型原始分数，不是概率；只用于同一道题候选之间排序，不应跨模型或跨问题直接比较。RRF 排名和分数仍保留，因此可以观察重排前后的变化。

## 手算校验

D22-Q2 的 `tencent_hk00700_2025_annual_results:p003:c001` 在关键词表和向量表都排第 2：

```text
RRF = 1 / (60 + 2) + 1 / (60 + 2)
    = 2 / 62
    = 0.0322580645
```

CLI 启动时会用同一算式校验函数计算值；结果写在 JSON 的 `hand_calculation_check` 中。

## 同题结果

| 题目 | 标注证据在 RRF 融合后的名次 | Cross-encoder 重排后 | 观察 |
|---|---:|---:|---|
| D22-Q1 | 未进入候选并集 | 未进入候选并集 | 两个初始检索器都没召回 p2。重排无法找回不存在于候选中的证据。 |
| D22-Q2 | p3 第 2 | p3 第 1 | 正确证据越过了两个列表分别偏好的重复股息段落。 |
| D22-Q3 | 未进入候选并集 | 未进入候选并集 | 2026 中期英文 p2 未在关键词或向量 top-5 中，最终仍不能答对报告期。 |
| D22-Q4 | 2026 p3 第 3；另有 p3 第 5 | 2026 p3 第 2；另有 p3 第 5 | 目标块前移一位，但 top-1 仍是 2025 MAU；排序改善没有解决期间判断。 |
| D22-Q5 | 标注页 p13 第 2 | p13 第 1 | 融合补回关键词 top-1 的财务表证据；重排后该精确证据居首。 |

“标注证据名次”按 Day22 标注的公告和证据页计算，因此仍是代理指标。例如落在其他页面但有相关数值的块不会自动计为命中。更多块级分数和前后名次见运行 JSON。

## 本日结论与面试要点

Q2 和 Q5 展示了重排怎样从互补候选里把直接证据推到前面；Q1 和 Q3 展示了重排的硬边界：它只能调整召回阶段给出的并集，无法挽回两路都漏掉的证据。在线系统通常要先保证召回，再融合排名和重排；top-k、RRF 的 `k`、cross-encoder 候选数应通过真实评测集共同调优，并观察 Recall@k、引用支持率和延迟。

下次可对照的面试问题：为什么不直接把 BM25 分数和 cosine 分数加起来？RRF 的 `k` 控制什么？Bi-encoder 与 Cross-Encoder 的计算差异是什么？为什么 reranker 不能修复召回阶段漏掉的文档？

## 运行

```sh
.venv/bin/python -m scripts.run_day26_hybrid
```

首次运行会下载约 571 MB 的 reranker 权重；之后 FastEmbed 会复用本机模型缓存。
