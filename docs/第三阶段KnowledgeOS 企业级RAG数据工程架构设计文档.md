# KnowledgeOS 企业级 RAG 数据工程架构设计文档

> 文档定位：企业技术方案评审、GitHub 项目 README、AI Agent / RAG Engineer 面试项目说明  
> 阶段：第三阶段——数据工程设计  
> 版本：v1.0

## 一、第三阶段总体目标

### 1.1 为什么企业 RAG 需要独立的数据工程体系

企业 RAG 的价值不取决于模型是否能生成流畅文字，而取决于系统能否持续提供**正确、授权、可追溯且最新**的企业知识。原始数据通常分散在文档、业务系统、数据库、网页和代码仓库中，且存在格式不统一、内容重复、版本冲突、权限复杂、更新频繁等问题。若直接将原始内容写入向量库，检索结果将不可控，并可能造成过期回答或数据泄露。

因此，数据工程是 KnowledgeOS 的知识生产线：把非结构化和半结构化企业数据转化为可治理的知识资产，再进一步生成 RAG 可检索知识。

```text
原始企业数据
    ↓
统一接入与解析
    ↓
清洗、质量评估、结构化与权限标注
    ↓
企业知识资产
    ↓
Chunk、Embedding、向量索引
    ↓
RAG 可检索知识
```

### 1.2 数据工程在整体 RAG 架构中的位置

数据工程位于企业数据源与 RAG Engine 之间，是离线知识构建、增量更新、质量治理和索引维护的核心层。它向 RAG Engine 输出带有版本、权限、来源和质量信息的标准知识单元；RAG Engine 再负责查询理解、检索、重排、上下文构建和答案生成。

### 1.3 数据质量为什么决定 RAG 效果

模型只能基于召回的上下文回答问题。低质量解析、错误切片、缺失 Metadata、过期版本或重复文档都会直接降低召回准确性，并放大幻觉与权限风险。数据质量决定“能否找到正确资料”；检索与生成策略决定“能否正确使用资料”。

### 1.4 第三阶段解决的问题

- 建立多源企业数据统一接入与标准对象模型。
- 建立从解析、清洗、切片到向量入库的完整知识加工流水线。
- 建立以租户、权限、版本、来源和质量为核心的 Metadata 规范。
- 建立增量更新、删除、重建索引及数据运营机制。
- 为第四阶段 RAG Engine、后续 Agent 与企业治理能力提供可靠知识底座。

## 二、企业数据源体系总结

|数据类别|典型格式与特点|更新频率|业务价值|RAG 处理难点|
|---|---|---|---|---|
|文档数据|PDF、Word、Excel、PPT、Markdown；非结构化或半结构化|按制度、项目或人工维护更新|制度、手册、方案、报告等核心显性知识|版式复杂、扫描件 OCR、表格、图片与版本混杂|
|数据库数据|关系表、视图、报表、业务记录|小时级、日级或实时|业务事实、指标、订单、产品与客户数据|字段语义、增量同步、权限、敏感数据与时效性|
|企业系统数据|Confluence、Jira、Slack、CRM、OA 等 API 数据|实时至日级|协作知识、项目进展、流程记录与客户上下文|连接器稳定性、API 限流、会话噪声与复杂 ACL|
|Web 数据|HTML、网页正文、FAQ、帮助中心|按发布节奏或定时抓取|外部公开资料、产品文档、竞品和行业知识|网页结构变化、重复页面、抓取合规与内容时效|
|代码仓库数据|Git 仓库、Markdown、源码、Issue、PR|随提交变化|技术规范、接口说明、代码实现与变更记录|代码语义切片、分支与版本关联、机密信息扫描|

### 2.1 分阶段数据源范围

**MVP（一个人、三个月）**：PDF、Word、Markdown、TXT、Excel；可选接入受控网页。优先完成高价值文件型知识的可靠入库。

**企业增强版本**：补充 PPT、Web Crawl、数据库 Connector，以及 Confluence、Jira、Slack、CRM、OA、GitHub/GitLab 等企业系统连接器，并支持增量和实时同步。

## 三、统一数据接入架构总结

KnowledgeOS 采用“连接器适配、统一对象、统一处理”的架构，避免每一种数据源重复建设解析、治理与索引能力。

```text
Source Connector Layer
  文件上传 / API Connector / Database Connector / Web Crawler / Git Connector
                              ↓
Unified Knowledge Object
  内容、结构、来源、版本、权限、时间、租户、处理状态
                              ↓
Data Processing Pipeline
  Parse → Clean → Chunk → Metadata Enrichment → Embedding
                              ↓
Knowledge Index
  文档库 / 对象存储 / 向量库 / 关键词索引
```

Connector 只负责鉴权、变更发现、拉取与来源映射；后续处理均进入同一流水线。每个对象必须携带来源标识、外部对象 ID、内容哈希、更新时间、租户和原始权限，确保可去重、可增量同步、可审计与可追溯。

## 四、企业文档解析体系总结

### 4.1 Document Processing Pipeline

```text
文件上传或外部同步
    ↓
格式识别
    ↓
Parser Router
    ↓
内容提取
    ↓
结构保留
    ↓
文本标准化
    ↓
Unified Document Object
```

### 4.2 各类文件处理策略

|类型|处理方式|重点保留信息|
|---|---|---|
|PDF|区分文本 PDF 与扫描 PDF；扫描件经 OCR 后进行版面校验|页码、标题层级、段落、表格、图片引用、页眉页脚|
|Word|读取文档结构、标题样式、段落、列表、表格与批注状态|标题树、段落顺序、表格、来源文件与版本|
|Excel|按工作表、表头、数据区域与说明区提取；将表格转为可读语义单元|工作表名、行列标题、指标口径、数据时间范围|
|PPT|以幻灯片为基本结构，提取标题、正文、备注和图表说明|页码、幻灯片标题、图表描述与演讲者备注|
|HTML|提取正文，移除导航、广告、脚本和重复模板|页面标题、层级标题、URL、发布时间、链接来源|
|Markdown|按标题层级、代码块、列表和表格解析|标题路径、代码语言、链接与仓库路径|

图片本身不应被无条件转换为知识文本：需要保留图片位置、说明、OCR 或视觉解析结果、置信度和原始引用。表格应同时保留结构化表示与适合检索的自然语言摘要。所有文档都需保留原始来源、页码或位置定位信息，以支撑引用展示和问题回溯。

## 五、数据清洗与质量治理总结

### 5.1 Cleaning Pipeline

```text
Validation
    ↓
Deduplication
    ↓
Normalization
    ↓
Error Correction
    ↓
Quality Evaluation
```

### 5.2 治理策略

- **Validation**：检查文件可读性、格式、大小、空内容、恶意文件、解析完整性和必填 Metadata。
- **Deduplication**：以文件哈希、来源 ID、内容指纹和语义相似度识别完全重复或近重复文档；保留权威版本。
- **Normalization**：统一编码、换行、空白、日期、单位、标题格式和特殊字符。
- **Error Correction**：识别 OCR 断词、乱码、错别字、页眉页脚噪声、目录重复及 PDF 版面错序；保留原文以支持追溯。
- **Quality Evaluation**：从完整性、可读性、结构性、权威性和新鲜度评分，为检索排序和人工复核提供依据。

可进入知识库的数据必须满足：解析成功、内容有效、来源明确、租户与权限可确定、质量达到阈值。空文档、重复副本、低置信 OCR、无授权来源、失效且未标记历史价值的文档应被隔离、人工复核或过滤，不得直接进入在线检索集合。

## 六、Chunk 切片体系总结

### 6.1 为什么固定长度 Chunk 效果不好

固定长度切片容易在句子、条款、表格或标题边界处截断，造成语义不完整；不同类型文档的信息密度和结构差异较大，统一大小无法兼顾召回精度与上下文完整性。因此 KnowledgeOS 采用“结构优先、语义补充、类型适配”的切片策略。

### 6.2 按文档类型的切片方案

|文档类型|推荐策略|说明|
|---|---|---|
|技术文档|Hierarchy Chunk|按文档、章节、小节、接口或代码块保留层级关系|
|制度文件|Clause Chunk|以章节、条款、适用范围、流程和例外条件为边界|
|合同|Contract Clause Chunk|以合同条款、定义、责任、期限、违约与附件为边界|
|产品说明|Section Chunk|按功能、场景、配置步骤、限制条件和 FAQ 分段|
|FAQ|Question-Answer Chunk|问题与完整答案作为不可拆分单元|

### 6.3 参数与 Parent-Child 设计

Chunk Size 以 token 为度量，MVP 建议以 500–1,000 tokens 为主要范围，表格、条款和问答以语义完整性优先；Overlap 建议 10%–20%，仅用于必要上下文衔接，避免大量重复召回。

采用 Parent-Child Chunk：父级保存完整章节或结构单元，子级保存适合精确检索的小粒度内容。检索阶段先命中子级，再按需要扩展父级上下文，兼顾召回精度和回答完整性。

每个 Chunk 必须绑定其 document_id、标题路径、页码/位置、版本、权限、质量、来源和 embedding 信息，避免脱离文档语境。

## 七、Metadata 体系总结

Metadata 是 KnowledgeOS 的数据治理层、权限层和检索增强层。

### 7.1 Document Metadata

|字段类别|关键字段|作用|
|---|---|---|
|身份与归属|document_id、knowledge_base_id、tenant_id、source、source_object_id|唯一标识、租户隔离、来源追溯|
|内容与版本|title、document_type、version、status、content_hash、created_at、updated_at|版本判断、变更检测与生命周期管理|
|治理与质量|owner、department、authority_level、quality_score、effective_date、expiry_date|权威性、时效与排序|
|安全|permission、security_level、allowed_roles、allowed_departments|检索前权限过滤|

### 7.2 Chunk Metadata

|字段类别|关键字段|作用|
|---|---|---|
|定位|chunk_id、document_id、parent_chunk_id、chunk_index|定位、父子扩展和重组|
|引用|page、section、heading_path、source_url|Citation 与可读来源展示|
|安全|tenant_id、security_level、permission_scope|多租户与权限过滤|
|检索|document_type、department、tags、language、quality_score|过滤、路由与排序增强|
|向量|embedding_model、embedding_version、vector_dimension、indexed_at|模型一致性和索引运维|

Metadata 通过 `tenant_id` 强制实现租户隔离；通过角色、部门、项目与 ACL 范围实现权限控制；通过文档状态、版本、日期、部门和类型实现数据过滤；通过质量、权威性、新鲜度与标题路径提升检索排序；通过页码、章节和来源 URL 支撑可验证 Citation。

## 八、Embedding 与向量存储体系总结

```text
Qualified Chunk
    ↓
Embedding Service
    ↓
Vector Validation
    ↓
Vector + Metadata Payload
    ↓
Qdrant Collection
```

Embedding 模型选择需综合评估中文语义能力、长文本上下文能力、领域适配性、向量维度、批处理吞吐、推理延迟、部署方式和单位 token 成本。对于 KnowledgeOS，选择 **BGE-M3** 作为默认 Embedding 模型：其多语言与中文能力较好，适用于企业混合知识场景，并支持后续与混合检索架构协同。

向量数据库选择 **Qdrant**：其 Payload Filter 能较好承载 tenant、权限、部门、版本等 Metadata 过滤，适合企业 RAG 的检索前权限约束；同时具备成熟的 Collection、索引、分片和运维能力，便于从 MVP 扩展至多集合、冷热分层与高规模索引。

每次向量写入前需验证文本非空、维度正确、模型版本一致，并检测异常或重复向量。向量存储的逻辑记录为：`vector + chunk payload + index lifecycle state`，原文和原始文件则保存在关系库/对象存储中。

## 九、向量数据生命周期管理总结

### 9.1 新增文档

```text
Upload / Source Event
    ↓
Processing
    ↓
Quality Gate
    ↓
Embedding
    ↓
Index
    ↓
Available
```

新文档生成明确的 document_id、source_object_id 与初始版本，并仅在所有 Chunk 成功通过质量门后标记为在线可检索。

### 9.2 文档修改

采用不可覆盖的版本管理：检测内容哈希或外部版本变化后，生成新版本，执行差异化重处理和增量向量更新。旧版本在新版本验证成功后归档或失效，不应继续作为默认检索结果；对于法规、制度等场景，可按有效日期保留历史可追溯性。

### 9.3 文档删除

删除先执行权限与影响检查，再进行软删除：文档状态标记为 `deleted`，立即从在线检索过滤；随后异步删除或清理关联向量、关键词索引和派生文件。保留必要的审计记录与合规保留策略。

### 9.4 索引重建

Embedding 模型升级、Chunk 策略调整、Metadata 规范变更或大范围解析修复时，需要重建索引。推荐采用双 Collection 切换：新 Collection 离线全量构建与评测，通过质量校验后以别名或路由切换流量，保留旧 Collection 以便快速回滚。

## 十、数据运营体系总结

### 10.1 数据质量评估

|层级|核心指标|
|---|---|
|文档质量|完整性、可读性、结构性、权威性、新鲜度、解析成功率|
|Chunk 质量|语义完整性、长度分布、语义独立性、重复率、Metadata 完整性|
|Embedding 质量|生成成功率、维度一致性、空/异常向量率、重复向量率、模型版本一致性|
|检索质量|Recall@K、Precision@K、MRR、Hit Rate、引用正确率与用户满意度|

### 10.2 更新机制

- **新增**：经完整入库流水线与质量门后发布。
- **修改**：通过版本差异检测执行增量重处理，并替换在线版本。
- **删除**：软删除先下线，异步清理向量和派生索引。
- **定期同步**：文件系统可按日同步，业务系统可按小时同步，高时效来源采用 webhook 或 CDC 等事件驱动同步。

### 10.3 数据监控指标

|分类|指标示例|
|---|---|
|数据规模|文档数、Chunk 数、向量数、租户数、各数据源占比|
|处理指标|入库吞吐、解析失败率、队列积压、Embedding 成功率、端到端处理时延|
|质量指标|平均质量分、重复率、缺失 Metadata 率、过期文档数、低质量 OCR 比例|
|检索指标|检索延迟、Recall@K、MRR、无答案率、权限过滤命中率|
|用户反馈|查询量、点赞率、差评率、人工纠错数、热门知识与空白知识主题|
|成本指标|Embedding token/调用成本、向量存储容量、对象存储、重建索引成本|

## 十一、第三阶段完整数据架构图

```text
Enterprise Data
  PDF / Word / Excel / PPT / Web / Database / Enterprise Systems / Git
                                ↓
Connector Layer
  File Connector / API Connector / Database Connector / Web & Git Connector
                                ↓
Unified Knowledge Object
  content + structure + source + version + tenant + permission
                                ↓
Document Processing
  Format Detection → Parser Router → Content Extraction → Structure Preservation
                                ↓
Cleaning & Quality Gate
  Validation → Deduplication → Normalization → Error Correction → Quality Score
                                ↓
Chunking
  Semantic / Hierarchy / Clause / Parent-Child Chunk
                                ↓
Metadata Enrichment
  identity + security + governance + citation + retrieval payload
                                ↓
Embedding Pipeline
  BGE-M3 → validation → batch generation
                                ↓
Knowledge Index
  Qdrant Vector Database + keyword index + object storage + relational metadata
                                ↓
Knowledge Governance
  version / lifecycle / sync / audit / monitoring / evaluation
                                ↓
RAG Engine
  query understanding → permission filter → retrieval → rerank → answer + citation
```

## 十二、MVP 版本数据工程范围

MVP 目标是在一个人、三个月周期内形成稳定、可演示的企业 RAG 数据闭环，而不是一次覆盖所有企业数据生态。

|能力|MVP 必须实现|
|---|---|
|数据源|PDF、Word、Markdown、TXT、Excel；可选受控 HTML|
|解析|格式识别、文本/标题/页码提取、基础表格提取、扫描 PDF OCR 与失败标记|
|清洗|空文档校验、文件/内容去重、编码与格式标准化、基础 OCR 噪声处理|
|Chunk|Markdown/标题层级切分、语义边界切分、基础 Parent-Child、FAQ 问答单元|
|Metadata|document_id、chunk_id、tenant_id、来源、页码/章节、版本、状态、部门、基础权限、质量分|
|Embedding|BGE-M3 批量生成、模型版本记录、失败重试与向量校验|
|Vector|Qdrant Collection、Payload Filter、基础向量索引、文档级更新和软删除|
|运营|任务状态、处理失败告警、基础质量看板、版本管理、日级定期同步|

## 十三、企业增强版本规划

- 扩展 Connector：Confluence、Jira、Slack、CRM、OA、SharePoint、数据库、GitHub/GitLab 与更多云盘。
- 建设细粒度权限系统：RBAC + ACL + ABAC、SSO、外部系统 ACL 同步与审计。
- 建立数据血缘：记录每个 Chunk、向量和回答引用从何处产生、经过何种处理版本。
- 引入自动分类与标签推荐，辅助知识库路由、领域检索和治理分工。
- 建设知识图谱，连接文档、实体、项目、制度、客户和业务流程，支持关系检索与 Agent 推理。
- 支持实时同步、事件驱动更新、变更影响分析与大规模异步任务调度。
- 引入自动质量评估、评测集回归、主动发现空白知识与人工审核闭环。

## 十四、第三阶段技术评审

### 14.1 评审结论

当前方案已经具备企业级 RAG 数据底座的核心设计要素，可支撑高质量 Demo、生产原型和后续 Agent 能力建设。它不是简单的“上传文件后做向量化”，而是包含数据接入、质量治理、权限隔离、版本生命周期和可观测性的知识基础设施。

### 14.2 优势

- 形成从原始数据到 RAG 可检索知识的端到端闭环。
- 以 Metadata 驱动租户隔离、权限控制、检索过滤和可验证引用。
- 按文档语义与结构设计 Chunk，避免单一固定长度策略。
- 支持版本管理、软删除、增量更新和双 Collection 重建，具备长期运营基础。
- BGE-M3 + Qdrant 的技术组合兼顾中文能力、MVP 实现效率和企业扩展性。

### 14.3 不足与风险

- 复杂企业 ACL、SSO 与跨系统权限同步尚需在增强版落实。
- 扫描件、复杂图表、跨页表格及多模态内容的解析质量需要专项评测。
- 大规模实时同步、千万级向量、冷热分层和分布式任务调度尚未进入 MVP。
- 缺少真实业务评测集时，质量分与检索指标可能无法反映实际用户体验。
- 接入外部系统时需额外评估 API 限流、数据合规、敏感信息和数据驻留要求。

### 14.4 优化方向

优先建设可重复的评测集与质量回归机制；随后强化权限策略引擎、异步任务平台、数据血缘和可观测性；在数据规模增长后再引入分片、压缩、冷热分层及实时同步机制。

### 14.5 整体评分

|维度|评分|
|---|---:|
|数据接入与标准化|9/10|
|文档理解与知识加工|9/10|
|Metadata 与治理设计|9/10|
|生命周期与运营能力|8.5/10|
|企业安全与权限落地|7.5/10|
|大规模生产成熟度|7.5/10|
|**综合评分**|**8.5/10**|

> 结论：KnowledgeOS 已完成第三阶段数据工程架构设计，可进入第四阶段 RAG Engine 核心系统设计，并优先推进 Query Understanding、Hybrid Retrieval、Reranker、Context Management、Citation 与 RAG Evaluation。
