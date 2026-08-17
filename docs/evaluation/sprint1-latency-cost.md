# Sprint 1 延迟与成本记录

> 记录时间：2026-08-16。配置：D9.5 候选裁剪后（`rerank_candidate_limit=16`、`max_length=512`、`RETRIEVAL_CONFIG_VERSION=v3`），CPU 推理，DeepSeek `deepseek-chat`。

## 1. 延迟基准（当前配置，实测 3 次）

| 阶段 | 耗时 | 说明 |
| --- | --- | --- |
| retrieval | 0.2–0.8s | 关键词 + 向量并行；热缓存 ~0.2s |
| fusion | <0.01s | RRF 融合与去重 |
| rerank | **~22s** | 16 候选交叉编码器精排（CPU），**主导项** |
| generation | ~3.2s | DeepSeek 流式生成（max_output_tokens=1024） |
| **total** | **~26s** | 端到端单轮问答 |

### 延迟演进（本阶段优化轨迹）

| 里程碑 | rerank 耗时 | 措施 |
| --- | --- | --- |
| 冒烟基线（D8 前） | ~47s | 全量 33 候选 + 默认 max_length 8192 |
| D8 | ~32s | max_length 512 截断 |
| D9.5 | **~22s** | 候选裁剪 33→16 |

> 结论：rerank 仍是唯一延迟瓶颈（占 ~85%）。CPU 上 `bge-reranker-v2-m3` 单 pair ~1.4s，进一步提速需 GPU / ONNX / int8 量化（部署层）。

## 2. 成本估算（DeepSeek）

系统当前**不记录实际 token usage**（`llm.py` 未提取流式响应的 usage 字段），以下为估算：

| 项 | 估算 token | 依据 |
| --- | --- | --- |
| 输入（prompt + context + query） | ~2,500 | system prompt ~400 + context（2 evidence chunk ~2,000）+ query |
| 输出（answer） | ~800 | 实测答案 500–800 中文字 |

单价（deepseek-chat，**以官方当前定价为准**）：输入 ¥2/百万 token、输出 ¥8/百万 token。

单次问答成本估算：

```
输入 2,500 × ¥2/1M  = ¥0.005
输出   800 × ¥8/1M  = ¥0.0064
─────────────────────────────
合计 ≈ ¥0.011（约 1.1 分钱/次）
```

> 精度说明：token 用量为估算（未记录真实 usage）；若需精确成本核算，需在 `llm.py` 补 `usage` 提取并写入 `rag_runs`（建议后续 A 窗口实现）。

## 3. 结论

- 单轮问答延迟 ~26s，主导瓶颈为 CPU rerank（22s）。
- 单次 LLM 成本 ~1 分钱，经济可行。
- 两项改进方向（均超当前窗口范围）：
  1. rerank 提速：GPU 推理或 ONNX/int8 量化（预期 22s → 2–5s）
  2. 精确成本：补 token usage 统计（`llm.py` + `rag_runs` 字段）
