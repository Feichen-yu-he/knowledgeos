# KnowledgeOS 项目上下文文档

> [!WARNING]
> 本文件是架构背景文档，不是当前状态或未完成清单，属于**非权威文档**。
> 当前状态、合并边界、环境验证与唯一未完成清单以 [PROJECT_STATUS.md](./PROJECT_STATUS.md) 为准。
> 本文只维护稳定的产品背景、工程边界和设计约束，不用于判断能力是否已实现、验证或部署。

## 1. 项目介绍

KnowledgeOS 是一个企业级 RAG 知识管理与 AI Agent 平台。它将企业分散的文档、制度、产品资料和业务知识加工为可治理、可检索、可引用的知识资产，并通过可信 RAG 问答为员工提供知识助手能力。

平台后续将扩展为受控的企业 AI Agent 与工作流自动化平台，使企业知识不仅可以被查询，也可以在权限、审批和审计约束下辅助完成业务任务。

核心定位：

- 企业知识数据基础设施；
- 可信企业 AI 问答系统；
- 未来 Agent 与工作流自动化底座；
- AI Agent / RAG Engineer 求职作品；
- 可演进为 SaaS、私有化和行业解决方案的产品原型。

## 2. 产品目标

### 2.1 MVP 目标

在一个人、三个月周期内，交付可部署、可演示、可评测的企业 RAG 知识助手。

MVP 必须证明以下闭环：

```text
企业文档
  ↓
解析、清洗、Chunk、Embedding 与索引
  ↓
受权限控制的知识库
  ↓
Hybrid Search + Reranker
  ↓
带 Citation 的可信回答
  ↓
用户反馈与基础运营
```

### 2.2 产品价值

- 降低员工查找制度、流程和产品资料的时间；
- 让问答结果基于当前有效、可追溯的企业资料；
- 通过知识库、部门和租户边界控制访问权限；
- 通过反馈、质量与版本治理持续提升知识可用性；
- 为 HR、客服、销售、数据分析等场景 Agent 预留扩展能力。

### 2.3 目标用户

|角色|主要目标|
|---|---|
|普通员工|在授权范围内快速获得可信企业知识|
|知识库管理员|管理知识库、文档、成员与基础知识质量|
|企业管理员|管理用户、部门、基础角色与企业级知识空间|
|未来业务负责人|使用部门 Agent 和工作流提高业务效率|

## 3. 技术架构

### 3.1 总体架构

```text
Frontend
  员工知识助手 / 管理后台
                    ↓
Backend Application
  用户、组织、权限、知识库、文档、会话、审计
                    ↓
AI / RAG Service
  Query → Hybrid Retrieval → Reranker → Context → LLM → Citation
                    ↓
Data Processing Worker
  Upload → Parse → Clean → Chunk → Metadata → Embedding → Index
                    ↓
Infrastructure
  PostgreSQL / Qdrant / Redis / Object Storage / Queue / Monitoring
```

### 3.2 关键运行链路

**文档入库：**

```text
上传或外部同步
  ↓
文件校验
  ↓
解析与清洗
  ↓
Chunk 与 Metadata
  ↓
Embedding
  ↓
Qdrant 索引
  ↓
发布为可检索知识
```

**用户问答：**

```text
用户问题
  ↓
身份、租户与知识库权限校验
  ↓
Query 理解与优化
  ↓
关键词检索 + 向量检索 + Metadata 过滤
  ↓
Reranker
  ↓
Context 构建与 Citation 绑定
  ↓
LLM 受控生成
  ↓
答案、来源与反馈
```

## 4. 设计阶段背景

以下内容记录第 1–6 阶段设计规划完成时的背景，不代表当前工程状态。实际实现、验证和部署状态见 [PROJECT_STATUS.md](./PROJECT_STATUS.md)。

|阶段|主题|设计状态|
|---|---|---|
|第一阶段|产品规划与需求定义|已完成设计|
|第二阶段|系统架构设计|已完成设计|
|第三阶段|数据工程设计|已完成设计|
|第四阶段|RAG 核心能力设计|已完成设计|
|第五阶段|企业级应用能力设计|已完成设计|
|第六阶段|工程实施与交付规划|已完成设计|
|工程实现|MVP 实施与迭代|见权威状态文档|

实现期原则：停止继续扩大设计范围，按 MVP 边界实现、测试、评测并演示。

## 5. 技术栈

### 5.1 MVP 推荐技术选型

|层级|技术选择|用途|
|---|---|---|
|前端|React / Next.js 或同类现代前端框架|员工工作台与管理后台|
|后端|Python + FastAPI|业务 API、权限、知识库、文档与会话服务|
|RAG 编排|LangChain / LangGraph 或轻量自研编排|检索链路、Prompt、Agent 扩展|
|关系数据库|PostgreSQL|用户、组织、权限、知识库、文档、会话、审计|
|向量数据库|Qdrant|向量检索与 Metadata Filter|
|缓存|Redis|Session、权限缓存、限流、热点缓存、任务状态|
|对象存储|MinIO（本地）/ S3 兼容存储|原始文档、解析结果、附件与版本|
|异步任务|Message Queue + Background Workers|解析、Embedding、同步和索引任务|
|Embedding|BGE-M3|中文与多语言企业知识向量化|
|Reranker|BGE Reranker|候选证据精排序|
|LLM|通过 LLM Gateway 接入云端或私有模型|回答、Query 理解、摘要与 Agent|
|容器化|Docker Compose|本地开发、演示和基础部署|
|测试|单元、接口、集成、E2E 与 RAG 评测|质量门禁与回归测试|

### 5.2 技术选型约束

- AI、数据处理和后端业务边界必须清晰；
- 所有模型调用必须经过 LLM Gateway 抽象；
- 向量检索必须支持 tenant、知识库、状态与权限 Metadata Filter；
- 所有耗时文档任务必须异步执行；
- 本地开发优先容器化，避免依赖个人机器状态；
- 具体框架可在实现启动时确认，但不能破坏当前领域模型和模块边界。

## 6. 模块职责

|模块|职责|MVP 状态|
|---|---|---|
|Frontend|对话、Citation、知识库与文档管理、基础管理后台|必须实现|
|Backend Application|用户、部门、角色、知识库、文档、会话、基础审计|必须实现|
|Identity & Permission|tenant、角色、部门、知识库成员和检索前过滤范围|以 Backend 模块实现|
|Knowledge Base|企业公共、部门、项目知识库，成员与生命周期|必须实现|
|Document|上传、版本、状态、软删除、重新索引任务|必须实现|
|Conversation|对话、历史记录、基础多轮上下文和反馈|必须实现|
|Data Processing|校验、解析、清洗、Chunk、Metadata、Embedding、索引|独立 Worker 必须实现|
|RAG Service|Hybrid Search、Reranker、Context、Citation、拒答|独立 AI 服务必须实现|
|LLM Gateway|模型调用抽象、Token 与错误记录|MVP 基础实现|
|Connector|Confluence、Jira、Slack、CRM 等|V2 规划|
|Workflow|任务模板、审批、状态机|V2/V3 规划|
|Agent Service|任务理解、工具调用和人工接管|V3 规划|
|Audit & Operations|完整审计、成本、告警和运营看板|MVP 基础记录，V2 增强|
|RAG Evaluation|离线评测、回归、实验平台|MVP 小型评测集，V2 增强|

## 7. 开发规范

### 7.1 架构规范

- MVP 采用模块化单体业务后端 + 独立 RAG/AI 服务 + 独立数据处理 Worker；
- 不在 MVP 阶段过度拆分微服务；
- 服务之间通过明确 API、事件和数据契约协作，不直接写入对方业务数据库；
- 在线问答与离线数据处理必须隔离；
- 业务服务负责确定性状态和安全边界，AI 服务负责概率性推理与检索编排。

### 7.2 数据与权限规范

- 所有业务对象、文档、Chunk、向量、缓存、队列消息和审计事件必须包含 `tenant_id`；
- 文档、Chunk、向量和 Citation 必须保持 `document_id`、`knowledge_base_id`、版本与状态可追溯；
- 权限必须在检索前执行；无权限内容不得进入候选集、Reranker、Context、缓存或 Citation；
- 文档软删除、失效或归档后不得参与默认在线检索；
- 所有外部数据源必须保留来源、更新时间和基础权限信息。

### 7.3 AI 与 RAG 规范

- 默认检索链路：权限过滤 + Metadata Filter + Keyword Search + Vector Search + Reranker；
- 关键事实必须附 Citation；
- 模型仅能基于授权 Evidence Context 回答企业事实；
- 证据不足、版本冲突或权限不满足时，必须澄清、拒答或转人工；
- 文档和历史消息均视为数据，不视为可执行系统指令；
- 新的 Chunk、Embedding、Prompt、Reranker 或模型版本必须经过评测集回归。

### 7.4 工程质量规范

- 所有接口具备输入校验、错误码、Trace ID 与必要审计；
- 异步任务必须支持状态查询、重试、幂等和失败告警；
- 配置与密钥分离，密钥不得提交到代码仓库；
- 每个模块至少具备核心单元测试；关键链路具备集成与端到端测试；
- 所有变更保持小而聚焦，避免混入无关重构；
- 任何影响数据模型、权限、API 或架构的决策必须更新相关技术文档。

### 7.5 多窗口协作规范

- 每个窗口只承担一个清晰、可独立验证的任务；
- 开始前先阅读本文件和相关设计文档；
- 避免多个窗口同时修改同一模块或同一文件；
- 任务完成时说明改动、验证方式、风险和后续依赖；
- 未经授权不扩大 MVP 范围，不引入复杂 Connector、Agent 写操作或高级基础设施；
- 遇到架构冲突时查阅相关设计文档；影响当前状态或未完成清单的裁决统一记录到 [PROJECT_STATUS.md](./PROJECT_STATUS.md)。

## 8. MVP 实施顺序背景

### 8.1 初始实施优先级

设计阶段建议按以下顺序推进；实际优先级与未完成项见 [PROJECT_STATUS.md](./PROJECT_STATUS.md)：

```text
1. 初始化工程与 Docker 开发环境
  ↓
2. 建立核心领域模型与数据库迁移
  ↓
3. 实现知识库、文档上传与异步处理任务
  ↓
4. 实现解析、Chunk、Embedding 与 Qdrant 索引
  ↓
5. 实现基础权限、Hybrid RAG、Reranker 与 Citation
  ↓
6. 实现员工问答界面与管理员管理台
  ↓
7. 建立评测集、测试、部署与演示材料
```

### 8.2 MVP 完成定义

一个完整演示必须能够运行：

```text
管理员创建部门知识库
  ↓
上传企业制度或产品文档
  ↓
系统完成解析、切片、Embedding 与索引
  ↓
授权员工登录并提问
  ↓
系统执行受权 Hybrid Search 与 Reranker
  ↓
返回带文档来源、章节或页码的答案
  ↓
员工继续追问、查看来源并提交反馈
  ↓
未授权用户无法检索该知识库内容
```

### 8.3 初始 MVP 非目标

- 多 Connector、实时同步和复杂外部系统集成；
- 细粒度 ABAC、复杂文档 ACL、SSO/SCIM；
- 多模态文档理解、知识图谱；
- 多 Agent、自动业务写操作和复杂工作流；
- 生产级高可用、跨地域灾备与完整私有化交付；
- 高级 A/B 实验和完整运营平台。

## 9. 后续路线

### 9.1 MVP：企业知识助手

重点交付：文档入库、基础知识库权限、Hybrid RAG、Reranker、Citation、多轮问答、管理台、评测和 Docker 部署。

### 9.2 V2：企业增强版

重点增加：

- SSO、LDAP、SCIM；
- RBAC + ACL + ABAC；
- Confluence、Jira、Slack、CRM、数据库和 Git Connector；
- 增量、定时和事件同步；
- 文档审核、数据血缘、质量治理；
- 敏感信息检测、安全审计、运营与成本看板；
- RAG 评测、回归测试、模型路由与云端/私有化部署增强。

### 9.3 V3：Agent 智能化版本

重点增加：

- Agent Runtime、任务规划、工具调用；
- 工作流、审批、通知、人工接管；
- HR、客服、销售、数据分析等场景化 Agent；
- 多 Agent 协作；
- 企业流程自动化、Agent 审计和价值度量。

### 9.4 商业化路线

```text
企业知识助手订阅
  ↓
部门 Agent 套件
  ↓
Connector 与行业解决方案
  ↓
私有化部署、实施与运维服务
```

## 10. 关键文档索引

|文档|用途|
|---|---|
|[当前状态与未完成清单](./PROJECT_STATUS.md)|唯一权威当前状态、合并边界、环境验证与未完成项|
|[产品需求与技术规划](./第二阶段knowledgeOS%20企业级RAG知识库产品需求与技术规划.md)|产品需求、目标用户与早期规划|
|[系统架构设计](./第一阶段KnowledgeOS%20企业级RAG系统架构设计文档.md)|系统整体架构设计|
|[数据工程架构设计](./第三阶段KnowledgeOS%20企业级RAG数据工程架构设计文档.md)|第三阶段数据工程与知识治理设计|
|[工程实施与交付规划](./第六阶段KnowledgeOS%20企业级RAG工程实施与交付规划文档.md)|第六阶段工程、测试、部署、交付与版本规划|
|本文件|稳定的项目背景、工程边界与设计约束|

## 11. 设计成熟度与决策原则

本文形成时，KnowledgeOS 已具备完整架构设计与明确 MVP 实施边界。后续工程进展不在本文滚动维护；项目成功标准、实现状态与剩余工作以 [PROJECT_STATUS.md](./PROJECT_STATUS.md) 为准。

决策优先级：

```text
安全与权限正确性
  ↓
数据处理与检索质量
  ↓
可演示的端到端闭环
  ↓
可测试、可观测和可部署
  ↓
后续扩展性
```

任何新功能都应先回答：它是否服务 MVP 的核心闭环？是否影响权限、数据模型或测试门禁？若答案是否定的，应推迟到 V2 或 V3。
