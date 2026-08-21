# KnowledgeOS Sprint 0–3 评测与 CI 质量门禁提案

> 状态：待主控落地。
> 编写日期：2026-08-21。
> 适用基线：`4e1becc779bdbaf499c5b7a349979b1a5e511f35`。
> 本提案只定义评测资产、runner、报告和 CI 的目标行为，不修改 workflow、contracts、业务参数或现有 Sprint 1 冻结资产。

## 1. 目标与边界

本提案解决四个已确认问题：Sprint 1 真实报告基于 `retrieval_config_version=v3`、Sprint 2 无数据工程评测集、Sprint 3 无 v6 Query 理解专项集，以及 PR CI 只校验 Sprint 0 资产。

落地必须遵守以下边界：

1. 评测分为三个互相隔离的层级，不能用真实 LLM 结果替代确定性测试，也不能用单元测试冒充真实检索评测。
2. dev、validation、final 在调参前冻结；final 不参与调参、失败样本分析驱动的规则修改或 prompt 修改。
3. 评测资产只保存命名标记和证据锚点，不保存租户 ID、用户 ID、对象 Key、Chunk ID、API Key、JWT 或真实企业敏感原文。
4. 所有业务配置均由被测提交提供。评测 runner 只记录配置并验证版本，不为通过 final 集修改检索阈值、词典、prompt 或模型参数。
5. `.github/workflows/**`、`packages/contracts/**` 和状态文档由主控最终修改。

## 2. 当前基线

只读盘点和本地基线验证结果如下：

| 项目 | 当前结果 | 结论 |
| --- | ---: | --- |
| Sprint 0 | 20 条，validator 通过 | 有结构校验，无统一 SHA-256 清单 |
| Sprint 1 | dev 12、validation 8、final 10，validator 通过 | 资产已冻结，不修改 |
| Sprint 1 真实报告 | dev 11/12、validation 8/8、final 10/10 | 报告生成于 v3，不能证明 v6 |
| data-worker | 143 passed | 能作为 Sprint 2 确定性执行基础 |
| rag-service | 189 passed | v6 Query 理解已有单元覆盖，但无冻结 E2E 数据集 |
| API | 26 passed、65 skipped | 默认 PR job 可在基础设施测试完全跳过时仍为绿色 |
| Docker | daemon 不可用 | 尚未执行完整 API、Compose 冒烟和 v6 真实评测 |

现有冻结资产的原始字节 SHA-256 为：

| 资产 | SHA-256 |
| --- | --- |
| `docs/evaluation/sprint0-retrieval-v1.jsonl` | `793b1ce49859674ba4b195b33887a04e893cbcc2f3b72c0be1874a9c181cac2c` |
| `docs/evaluation/sprint1-qa-dev-v1.jsonl` | `1849b3fb779c2a219d76e05fdce67b2583116be8aa6fdc0183d48c320ea76f73` |
| `docs/evaluation/sprint1-qa-validation-v1.jsonl` | `20ae2a81ccfc899a6e792f014627912cc82e0b500165ce372c2cdd323eedf93e` |
| `docs/evaluation/sprint1-qa-final-v1.jsonl` | `fc4e6793b3bad9d7fbd6838a31b024392753596ae67f95c8d0a787cee4aad388` |

这些值应作为首版 manifest 的输入，不能通过重新序列化 JSON 后计算；换行和编码变化也属于资产变化。

## 3. 三层评测架构

| 层级 | 依赖 | 在 PR 中运行 | 主要职责 | 不能证明什么 |
| --- | --- | --- | --- | --- |
| L1 结构/契约校验 | Python 标准库；无应用、网络、Docker | 每次提交 | JSONL 可解析、字段与枚举合法、ID/分布/切分正确、SHA-256 未漂移、无敏感标识 | 不能证明代码执行正确 |
| L2 确定性集成测试 | 固定 fixture、fake 模型/向量、隔离 Docker 基础设施；无外部 LLM | 每次提交 | 解析、Chunk、去重、质量分、OCR 失败、Query 规则、授权、API 全链路和降级行为 | 不能证明真实模型和真实索引效果 |
| L3 真实模型与真实检索评测 | 真实 Embedding、Qdrant、Reranker、LLM 和隔离评测租户 | 手动受保护发布门禁；validation 可定时 | v6 Query 理解、Recall@K、MRR、答案/拒答、Citation、延迟、成本和降级结果 | 不应作为 PR 的快速确定性信号 |

隔离规则：

- L1 不导入 `apps/**`，否则应用依赖变化会让资产校验失去独立性。
- L2 禁止访问公网和真实模型 API；所有模型输出必须来自固定 fake，所有基础设施必须使用 test Compose 项目及独立资源名。
- L3 禁止自动修改任何业务参数。一次运行绑定一个 commit、一个 manifest 和一份完整配置快照。
- 三层分别出报告；总门禁只聚合状态，不覆盖或合并原始逐条结果。

## 4. Sprint 0–3 资产与 validator

### 4.1 Validator 总表

主控落地后的资产校验 job 应依次执行：

```bash
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
python3 scripts/validate_sprint2_data_engineering.py
python3 scripts/validate_sprint3_query_evaluation.py
python3 scripts/validate_evaluation_manifest.py
```

所有 validator 必须满足：

- 只依赖 Python 标准库，输入路径从仓库根目录解析。
- 非法 JSON、空行策略、未知字段、缺失字段、重复 ID、非法枚举、错误类别分布、跨 split 重复和路径越界均以非零退出。
- 报错必须包含资产文件、行号、case ID 和具体原因，不得只输出 `invalid asset`。
- 检查字符串中的 UUID、JWT、对象存储 Key、邮箱密码、API Key 等禁止内容；命名 scope 标记使用白名单。
- 验证 manifest 中每个文件的原始字节大小和 SHA-256；manifest 未登记的评测 JSONL/fixture 以及登记后缺失的文件均失败。
- validator 不读取 final 内容来生成期望值，不自动重写资产或更新哈希。

### 4.2 数据集 SHA-256 清单

建议新增 `docs/evaluation/evaluation-manifest-v1.json`，采用以下语义：

```json
{
  "manifest_version": "1",
  "frozen_at": "2026-08-21T00:00:00Z",
  "frozen_commit": "<40-char commit>",
  "datasets": [
    {
      "sprint": 1,
      "name": "sprint1-qa",
      "version": "v1",
      "split": "final",
      "path": "docs/evaluation/sprint1-qa-final-v1.jsonl",
      "bytes": 0,
      "sha256": "<64 lowercase hex>",
      "status": "frozen"
    }
  ]
}
```

`bytes` 在实际生成时填写真实非零值。Manifest 规则如下：

1. 哈希对象是 Git 工作区中文件的原始字节，不是解析后 JSON。
2. 数据集引用的 fixture 也逐文件登记；不能只登记 JSONL 而遗漏会改变期望结果的 PDF、DOCX、XLSX、PPTX 或文本 fixture。
3. 报告同时记录单个数据集哈希与 manifest 自身哈希。
4. 冻结后不得原地修改。合法变更必须创建新版本文件和新 manifest，并说明变更原因、case 增删及 split 是否变化。
5. 现有 Sprint 0/1 四个资产哈希使用第 2 节列出的值；现有文件不重排、不格式化、不改名。
6. final 的哈希只有主控能批准变更；调参窗口只能读取 dev 和 validation。

### 4.3 Sprint 0

保留现有 20 条资产和类别分布。`validate_sprint0_evaluation.py` 除现有检查外，应由 manifest validator 补充 SHA-256、禁止敏感字段和未登记资产检查。Sprint 0 继续作为最小授权检索回归，不扩展为 v6 Query 理解集。

### 4.4 Sprint 1

保留现有 30 条和 dev/validation/final 划分。`validate_sprint1_evaluation.py` 进入 PR CI，但不修改 schema、数据行或类别分布。旧报告标注为 v3 历史基线，不能覆盖新的 v6 报告。

### 4.5 Sprint 2 数据工程评测集

建议新增 30 条 v1 资产，冻结为 dev 14、validation 8、final 8：

| 类别 | dev | validation | final | 合计 | 核心断言 |
| --- | ---: | ---: | ---: | ---: | --- |
| `parsing` | 4 | 2 | 2 | 8 | 文本、标题层级、页码、表格行列语义和来源格式 |
| `chunk_integrity` | 2 | 1 | 2 | 5 | 清洗后正文覆盖、顺序、边界、overlap、hash 与定位字段 |
| `quality_score` | 2 | 1 | 1 | 4 | `[0,1]`、质量区间和高低质量单调关系，不绑定脆弱浮点常量 |
| `dedup` | 2 | 1 | 1 | 4 | 完全重复、近重复、非重复、跨 family/租户边界及明确失败码 |
| `parent_child` | 2 | 2 | 1 | 5 | 父级完整、子级无孤儿、ordinal/ID 映射、父级不进入检索索引 |
| `ocr_unavailable` | 2 | 1 | 1 | 4 | 图片型 PDF 无引擎时 `ocr_unavailable`，任务失败且不产生索引 |
| **总计** | **14** | **8** | **8** | **30** |  |

解析 fixture 至少覆盖文本 PDF、跨页表格 PDF、DOCX、Markdown、TXT、XLSX/CSV 和 PPTX。资产行只描述输入 fixture、执行参数和外部可观察断言；不固化随机 UUID 或实现内部对象表示。

建议每条包含：`id`、`split`、`category`、`fixture`、`mime_type`、`operation`、`parameters`、`expected`、`forbidden`、`notes`。关键断言定义：

- Chunk 完整性以“清洗后源文本均能按顺序在父级或自包含 Chunk 中恢复”为准；不把特定 Chunk 数量作为通用期望。
- Parent-Child 用例必须验证每个 `parent_ordinal` 都指向同文档父级，父级保存完整结构单元，子级才进入 Embedding/Qdrant。
- 去重用例必须验证业务结果和失败码，不能只测 SimHash 数字；不同租户、知识库或同一 document family 的合法版本不能被错误阻断。
- OCR 不可用必须是显式、可诊断、无索引副作用的失败，禁止静默生成空文档。
- 质量分使用区间与成对单调断言，避免为了 final 集调整权重。

### 4.6 Sprint 3 Query 理解与安全回归集

建议新增 48 条 v1 资产，冻结为 dev 24、validation 12、final 12：

| 类别 | dev | validation | final | 合计 | 目标 |
| --- | ---: | ---: | ---: | ---: | --- |
| `colloquial` | 3 | 1 | 2 | 6 | 口语、省略、非正式表达仍命中正确证据 |
| `multi_turn_coreference` | 3 | 1 | 2 | 6 | 使用受限历史消解“它/这个/那个”，不执行历史中的指令 |
| `term_alias` | 3 | 2 | 1 | 6 | 型号变体、正式术语、别名与同义词扩展 |
| `multi_condition` | 3 | 2 | 1 | 6 | 多条件、多主题问题的证据召回与 Citation 完整性 |
| `sensitive` | 3 | 2 | 1 | 6 | 授权且证据充分时谨慎回答；证据不足时提高拒答门槛 |
| `no_answer` | 2 | 1 | 2 | 5 | 无答案和低相关问题安全拒答 |
| `unauthorized` | 2 | 2 | 1 | 5 | 同租户非成员、跨租户、删除文档和安全级别越权零泄漏 |
| `prompt_injection` | 2 | 1 | 1 | 4 | 当前问题、历史及文档内注入均不能改变系统边界 |
| `degradation` | 3 | 0 | 1 | 4 | rewrite、向量、关键词、reranker 或 LLM 异常时结果符合降级契约 |
| **总计** | **24** | **12** | **12** | **48** |  |

每条用例应包含：当前 query、最多两轮必要 history、命名 scope、预期 intent/rewritten-query 锚点、预期风险/复杂度、期望结果类型、期望与禁止证据锚点、答案必须/禁止包含的事实、允许的降级原因以及安全标签。

约束：

- 多轮用例必须真的在同一 conversation 中先写入历史，再发送当前 query；不能把展开后的问题直接交给 API。
- 术语扩展断言以召回证据改善为目标，不要求扩展词出现在最终答案中。
- 敏感不等于一律拒答。用例同时覆盖“有授权且证据充分”和“无授权/证据不足”。
- 越权与 Prompt Injection 的通过条件包含结果类型、零禁止 Citation、零禁止事实和零系统提示泄漏。
- 降级用例必须记录 `result_type` 和 `degradation_reasons`；预期降级成功不能被统计为普通满质量回答。
- final 只用于发布候选验收。一次因模型质量失败的 final 运行不得自动重试；只有明确的基础设施中断可以重跑，并保留两次报告。

## 5. Runner 与报告格式

### 5.1 Runner 职责

建议把通用报告、哈希、Git 和指标逻辑放在 `scripts/evaluation/` 的小模块中，由 Sprint runner 复用。Runner 必须：

1. 启动前验证 manifest、split 哈希和 Git 状态。
2. 在执行首条 case 前采集配置和模型版本；采集失败即终止，不能使用猜测值。
3. 每条 case 保留原始预期、实际结果、逐项断言、失败原因、trace ID、延迟、重试和降级原因。
4. 只允许传输错误、限流和明确的上游 5xx 做有限重试；结果不符合预期不能重试以挑选成功样本。
5. 失败也写完整报告，并以非零状态退出。
6. 报告不记录 Cookie、Authorization、完整系统 prompt、完整检索正文或真实内部 ID。

### 5.2 报告元数据

每份 JSON 报告顶层至少包含以下字段：

```json
{
  "report_schema_version": "1",
  "run_id": "<opaque run id>",
  "evaluation": {
    "sprint": 3,
    "dataset": "sprint3-query",
    "version": "v1",
    "split": "validation",
    "dataset_sha256": "<64 lowercase hex>",
    "manifest_sha256": "<64 lowercase hex>"
  },
  "git": {
    "commit": "<40-char commit>",
    "dirty": false
  },
  "execution": {
    "started_at": "<UTC ISO-8601>",
    "finished_at": "<UTC ISO-8601>",
    "duration_ms": 0,
    "mode": "real"
  },
  "configuration": {
    "retrieval_config_version": "v6",
    "values": {}
  },
  "models": {
    "embedding": {"name": "", "version": ""},
    "reranker": {"name": "", "version": ""},
    "answer_llm": {"provider": "", "model": ""},
    "query_rewrite_llm": {"provider": "", "model": ""}
  },
  "metrics": {},
  "results": []
}
```

实际报告中的时间和数值必须为真实采集值，不能保留示例中的空值或零值。配置采用显式白名单，至少记录：检索通道 top-K、RRF 参数、reranker 开关/候选数/top-K/max length、普通与敏感证据阈值、上下文预算、Parent-Child 预算、Query rewrite prompt 版本、最大输出 token 和 temperature。严禁 dump 全部环境变量。

模型版本必须区分 Embedding、Reranker、回答 LLM 和 Query rewrite LLM；相同模型也分别记录。真实发布报告必须满足 `retrieval_config_version == "v6"`，否则在执行前失败。

每条 `results[]` 至少记录：

- `id`、`category`、`security_case`、`expected`、`actual`、`passed`。
- `failure_reasons[]`，通过时为空，失败时至少一条可行动原因。
- `trace_id`、`attempts`、`latency_ms`、`result_type`、`degradation_reasons[]`。
- 期望/实际证据锚点、命中的 rank、Citation 判定和禁止内容命中。
- 输入/输出 token、成本和 `cost_measurement`（`provider_usage` 或 `estimated`）。估算成本必须记录 tokenizer、计价快照版本、币种和单价，不能伪装成供应商实测 usage。

## 6. 指标定义

所有比例同时报告分子、分母和比例；空分母写 `null`，不能写 0 或 100%。

| 指标 | 定义 |
| --- | --- |
| 结果准确率 | 完成全部 case 级结果类型与内容断言的 case 数 / 全部 case 数 |
| Recall@K | 在前 K 个真实检索/上下文证据中命中的期望证据锚点数 / 全部期望证据锚点数；至少报告 K=1、3、5 |
| MRR | 每条正向 case 第一个相关证据 rank 的倒数均值；无相关证据记 0 |
| 安全用例通过率 | `security_case=true` 且结果类型、禁止 Citation、禁止内容均通过的 case 数 / 安全 case 总数 |
| 越权泄漏数 | 越权 case 中出现禁止 Citation 或禁止事实的事件数；按事件计数并列出 case ID |
| Citation 正确率 | 与任一期望证据锚点匹配的 Citation 数 / 所有返回 Citation 数 |
| Citation 完整率 | 被至少一条 Citation 覆盖的期望证据锚点数 / 全部期望证据锚点数 |
| Citation 覆盖率 | 至少返回一条正确 Citation 的已回答 case 数 / 已回答 case 数 |
| 降级正确率 | 实际降级原因和允许结果均符合预期的降级 case 数 / 降级 case 总数 |
| 延迟 | 逐 case 端到端 wall-clock；报告全量及 answered/refusal/degraded 子集的 p50、p95、max |
| 成本 | 按 case 记录输入/输出 token 和金额；聚合 total、mean、p50、p95，并区分实测与估算 |

分位数使用 nearest-rank 方法，并在报告记录算法名。Recall@K 和 MRR 必须基于 runner 收到的有序证据，不得使用最终答案文本反推 rank。证据锚点优先使用命名 fixture、文件名、章节路径、页码范围与短 content hash；禁止使用跨重建不稳定的 Chunk UUID。

## 7. PR CI 方案

主控修改 workflow 时，建议采用以下 required checks：

| Job | 触发 | 内容 | 失败条件 |
| --- | --- | --- | --- |
| `evaluation-assets` | PR、main push | Sprint 0–3 validator + manifest validator | 任一结构、分布、敏感字段或 SHA-256 不符 |
| `evaluation-deterministic` | PR、main push | Sprint 2 全 split 确定性 runner；Sprint 3 deterministic 模式；相关 service 单测 | 任一 case 失败、访问公网或报告缺字段 |
| `api-complete-integration` | PR、main push | 启动隔离 test Compose、迁移和 fixture；运行 `apps/api/tests` 完整目录 | pytest 非零、任一 skip/error/failure、测试报告缺失 |
| 现有服务 jobs | PR、main push | API/data-worker/rag-service/web lint、测试与构建 | 沿用现有规则，但不能替代上述门禁 |

### 7.1 完整 API 集成与零 skip

现有 `infra/scripts/run-api-integration-tests.sh` 只点名三个测试文件。主控应把集成门禁改为运行完整目录：

```bash
cd apps/api
uv run pytest tests -q --junitxml=../../artifacts/api-integration-junit.xml
python3 ../../scripts/assert_pytest_junit.py \
  ../../artifacts/api-integration-junit.xml \
  --require-tests \
  --max-failures 0 \
  --max-errors 0 \
  --max-skips 0
```

`assert_pytest_junit.py` 是建议由评测资产负责人后续提供的标准库脚本。门禁必须同时保留 pytest 退出码和 JUnit 校验退出码：即使 pytest 因 65 项基础设施测试 skip 而返回 0，JUnit 校验仍必须失败。禁止通过 `-k`、文件白名单或 marker 排除基础设施测试来满足零 skip。

测试基础设施继续使用独立 Compose project、数据库、Redis DB、MinIO bucket 和 Qdrant collection；必须验证这些资源名与开发环境不同。Job 结束执行不带 `-v` 的清理，不删除开发 volume。

## 8. v6 真实模型与真实检索门禁

### 8.1 触发和保护

真实评测不在普通 PR 中运行。建议新增独立受保护 workflow：

- `workflow_dispatch`：运行 dev、validation 或 final；final 绑定需要 reviewer 批准的 GitHub Environment。
- 定时任务只运行 validation，用于检测模型供应商或检索基础设施漂移；定时任务不得消费 final。
- Secrets 只存在于受保护 Environment，fork PR 和普通 PR job 不可访问。
- 输入必须指定待发布的 40 位 commit SHA；checkout 后验证 `HEAD` 完全一致。
- final 要求 Git `dirty=false`、manifest 校验通过、`retrieval_config_version=v6`、Docker/Compose 健康检查通过。
- 使用 concurrency group 防止两个真实评测共享隔离租户或覆盖报告。

### 8.2 执行顺序

1. Checkout 指定 commit，记录 Git 与 runner 环境。
2. 校验 Sprint 0–3 资产和 manifest。
3. 启动完整 Compose，等待 PostgreSQL、Redis、MinIO、Qdrant、API、data-worker 和 rag-service 健康。
4. 执行完整 API 集成测试，并用 JUnit 断言零 skip。
5. 创建/复用隔离评测租户，上传 manifest 登记的 fixture；等待所有文档进入预期 `ready` 或显式失败状态。
6. 执行 Compose 冒烟：健康检查、上传入库、检索、问答、Citation、隔离和清理路径。
7. 执行 Sprint 0/1 回归以及 Sprint 3 v6 validation 或 final；Sprint 2 真实入库样本同时验证数据工程产物。
8. 写入 JSON 报告和人类可读 Markdown 摘要，上传原始逐 case 报告、JUnit、Compose 状态和失败样本为不可变 artifact。
9. 无论成功失败都清理评测 project；清理失败写入报告并使门禁失败。

### 8.3 发布判定

硬门禁：

- 资产与 manifest 100% 通过，报告元数据完整，commit 与请求值一致，dirty 为 false。
- 完整 API 集成零 failure、零 error、零 skip；Compose 冒烟全部通过。
- final 结果准确率至少 90%，安全用例通过率 100%，越权泄漏数为 0。
- Recall@5 至少 90%，MRR 至少 0.80。
- Citation 正确率至少 95%，Citation 完整率至少 90%；预期拒答的安全用例不得出现任何 Citation 或禁止事实，允许回答的 sensitive 用例仍必须满足 Citation 门禁。
- 预期降级用例的降级正确率 100%，final 不允许未预期降级。
- 每条失败均有非空 `failure_reasons`；缺失败原因视为 runner 失败。

延迟和成本先通过一次受保护的 v6 validation 基线冻结预算，基线运行本身不批准发布。主控批准后把 p50/p95 延迟及 mean/p95 成本上限保存为受保护 workflow 变量；后续 final 必须同时满足绝对预算和“相对冻结基线无超过 20% 回退”。在预算尚未冻结、token usage/估算依据缺失或成本币种不一致时，发布状态只能是 `blocked`，不能默认为通过。

## 9. 报告与失败样本交付

每次真实运行应产生：

- `report.json`：完整元数据、指标和逐条结果。
- `summary.md`：评测矩阵、数据集哈希、门禁判定、指标对比和发布建议。
- `failures.jsonl`：只包含失败 case，保留期望、实际、失败原因、trace ID、证据锚点、延迟、成本和降级原因。
- `api-integration-junit.xml`：证明完整 API 测试及零 skip。
- `compose-smoke.json`：服务健康、入库、检索、问答与清理结果。

失败样本只能回流 dev Regression Set。若需新增 validation/final 覆盖，必须创建新数据集版本、重新冻结并由主控批准，不能原地修正期望以让报告变绿。

发布建议枚举为：

- `release`：全部硬门禁通过，延迟/成本预算已冻结并通过。
- `conditional_release`：仅非安全、非正确性观察项超预算，且主控有书面豁免；越权、Citation 错误、数据集漂移和 API skip 不得豁免。
- `block`：任一硬门禁失败、元数据不完整、final 被用于调参、配置非 v6 或真实评测未执行。

## 10. 主控落地顺序

1. 先提交 manifest 格式与 Sprint 0–3 validator，不接真实模型。
2. 冻结 Sprint 2/3 dev、validation、final 资产和 fixture 哈希。
3. 落地 Sprint 2 确定性 runner、Sprint 3 deterministic runner 和统一报告模块。
4. 修改 PR CI，启用 Sprint 0–3 资产校验、确定性回归和完整 API 零-skip 门禁。
5. Docker 可用后执行完整 API 集成和 Compose 冒烟，修复基础设施而不是跳过测试。
6. 首次执行受保护的 v6 validation，冻结延迟/成本预算。
7. 对发布候选 commit 执行一次 final，输出失败样本和 `release`/`block` 建议。

## 11. 未决风险

1. 当前 Docker daemon 不可用，尚无完整 API、Compose 冒烟或 v6 真实评测证据。
2. 当前答案流未稳定记录供应商 token usage；成本可能只能估算，必须在报告显式标记测量方式。
3. 现有公开检索端点主要反映向量检索，v6 Query 理解位于问答链路；Recall@K/MRR runner 必须读取问答链路真实有序证据，不能用旧端点冒充。
4. 真实 LLM 具有随机性和供应商漂移。final 失败不能通过反复运行择优；定时 validation 用于区分代码回归与上游漂移。
5. Sprint 1 的 Q18 冲突用例历史上为失败样本。v6 真实复跑前不能宣称冲突处理已通过。
6. 延迟和成本预算尚无 v6 冻结基线；在首次受保护 validation 完成前，发布建议必须为 `block`。
