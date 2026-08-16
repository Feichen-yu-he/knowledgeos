# KnowledgeOS Sprint 0：技术方案与第一阶段开发计划

> 文档目的：统一 KnowledgeOS MVP 的技术决策、工程目录边界与第一阶段开发优先级，供项目协作、跨窗口查看与后续实施使用。
>
> 项目定位：面向企业私有知识的 RAG 知识管理与 AI 知识助手平台，核心价值为资料治理、授权检索、证据化回答与可持续演进。

---

## 一、Sprint 0 技术栈决策

### 1.1 总体原则

- 以个人开发可交付为前提：优先减少运维复杂度和不必要的服务拆分。
- 以企业级展示为目标：权限、版本、审计、引用和评测从数据模型与服务边界开始设计。
- 以 AI Agent / RAG Engineer 面试价值为导向：清晰展现数据工程、Hybrid RAG、可信回答和可演进架构。
- MVP 采用“模块化单体 + 独立异步数据处理 + 独立 RAG 服务”；暂不引入完整微服务集群。

### 1.2 最终技术栈

| 领域 | 最终选择 | 选择理由 |
|---|---|---|
| 后端 | Python + FastAPI | Python 与 RAG、文档解析、Embedding、评测生态契合；FastAPI 支持异步、流式响应、WebSocket 与自动 API 文档，适合 AI 服务。 |
| 前端 | Next.js + TypeScript | 可同时构建员工问答工作台与管理后台；类型约束适合知识库、权限、文档状态和 Citation 等复杂领域对象。 |
| RAG / Agent 编排 | LangChain + LangGraph | LangChain 用于模型、Retriever 与工具集成；LangGraph 将查询、检索、重排、证据验证、回答/拒答建模为可控状态机。 |
| 关系数据库 | PostgreSQL | 作为业务事实来源，保存租户、组织、权限、知识库、文档、版本、会话、任务、审计和评测数据；可提供关键词全文检索。 |
| 向量数据库 | Qdrant | Payload Filter 适合 tenant、知识库、部门、角色、版本与状态的检索前过滤；本地 Docker 体验好，后续可演进至集群。 |
| 缓存与任务协调 | Redis | 用于异步队列、任务状态、短期缓存、限流和分布式锁；不保存唯一业务事实。 |
| 对象存储 | MinIO（兼容 S3） | 保存原始文件、解析产物、附件与归档；适合本地开发和私有化部署。 |
| Embedding | BGE-M3 | 适合中文与中英混合企业文本；支持本地/私有部署，便于控制数据边界和模型成本。 |
| Reranker | BGE Reranker 系列 | 通过交叉编码精排提升最终证据相关性，是 Hybrid Retrieval 的关键补充。 |
| LLM | DeepSeek API 为默认；保留 OpenAI-compatible Provider 抽象 | 中文能力与成本适合 MVP；业务层不绑定供应商，可用 OpenAI 作为质量基线，并在未来切换私有模型服务。 |
| 部署 | Docker Compose + Nginx | 本地、Demo 和单机云服务器环境一致，交付成本低；后续可演进为云端容器平台和企业私有化部署。 |

### 1.3 模型与数据原则

- 业务服务只依赖 `ChatModel`、`EmbeddingModel`、`Reranker` 等抽象，不直接耦合具体厂商 SDK。
- 每条检索与生成 Trace 记录模型、Prompt、Embedding 版本、Token、延迟、成本及错误状态。
- 一个 Qdrant Collection 对应一个 Embedding 模型版本；模型切换通过双写、回归评测和别名切换完成。
- PostgreSQL 是文档元数据和权限事实来源；Qdrant 中的向量与 Payload 可由其重建。
- 权限策略坚持“先授权、再检索；先证据、后生成”。

---

## 二、Monorepo 项目目录设计

```text
knowledgeos/
├── apps/
│   ├── web/                    # Next.js 前端
│   ├── api/                    # FastAPI 业务后端
│   ├── rag-service/            # RAG 与 Agent 智能服务
│   └── data-worker/            # 文档处理、Embedding、索引任务
│
├── packages/
│   ├── contracts/              # 跨服务 API、事件、数据结构契约
│   ├── config/                 # 共享配置约定、环境变量 Schema
│   ├── prompt-assets/          # Prompt 模板、版本与结构化输出规范
│   └── eval-datasets/          # RAG 黄金集、标注规范、评测样本
│
├── infra/
│   ├── compose/                # Docker Compose 本地与 Demo 部署
│   ├── nginx/                  # 反向代理、HTTPS、路由配置
│   ├── postgres/               # 初始化、备份与恢复脚本
│   ├── qdrant/                 # Collection、索引与迁移配置
│   ├── minio/                  # Bucket 与初始化配置
│   ├── observability/          # 日志、指标、Trace 配置
│   └── environments/           # dev / staging / production 配置模板
│
├── docs/
│   ├── architecture/           # 系统、服务和数据架构
│   ├── product/                # PRD、MVP 范围、用户流程
│   ├── api/                    # API 契约与调用说明
│   ├── data-governance/        # Metadata、Chunk、版本、权限规范
│   ├── rag/                    # 检索、Prompt、Citation、评测设计
│   ├── security/               # 租户隔离、RBAC、审计、安全边界
│   ├── operations/             # 部署、备份、故障处理、Runbook
│   └── demo/                   # 演示脚本、示例资料、面试材料
│
├── tests/
│   ├── integration/            # 跨服务与基础设施集成测试
│   ├── e2e/                    # 用户端到端流程测试
│   ├── security/               # 越权、租户隔离、提示词注入测试
│   └── rag-evaluation/         # 检索与回答质量回归测试
│
├── scripts/                    # 初始化、示例数据、迁移、评测等辅助脚本
├── .github/                    # CI、代码检查与镜像构建工作流
├── .env.example                # 环境变量示例，不含真实密钥
├── README.md                   # 项目入口、启动与演示说明
└── Makefile                    # 常用开发与部署命令入口
```

### 2.1 前端：`apps/web`

```text
apps/web/
├── src/
│   ├── app/                    # 页面路由与布局
│   ├── features/
│   │   ├── auth/               # 登录与身份状态
│   │   ├── chat/               # 对话、流式回答、历史与反馈
│   │   ├── citation/           # 引用卡片、原文定位、版本展示
│   │   ├── knowledge-base/     # 知识库管理
│   │   ├── documents/          # 上传、处理状态、版本与重试
│   │   ├── admin/              # 用户、组织、角色与权限管理
│   │   └── operations/         # 处理任务与基础运营看板
│   ├── components/             # 通用 UI 组件
│   ├── lib/                    # API Client、鉴权、流式响应工具
│   ├── hooks/                  # 通用前端状态与交互逻辑
│   ├── stores/                 # 前端状态管理
│   └── types/                  # 前端领域类型
├── public/                     # 静态资源
└── tests/                      # 前端单元与组件测试
```

职责：提供员工问答、知识库管理、文档上传、Citation 展示和基础运营界面；不直接访问数据库、向量库或模型服务，不在浏览器侧做权限或 RAG 决策。

### 2.2 业务后端：`apps/api`

```text
apps/api/
├── src/
│   ├── api/                    # HTTP API、路由、请求响应模型
│   ├── core/                   # 配置、鉴权、中间件、异常处理
│   ├── modules/
│   │   ├── identity/           # 用户、组织、部门、角色、RBAC
│   │   ├── tenant/             # 租户隔离
│   │   ├── knowledge-base/     # 知识库生命周期与成员关系
│   │   ├── document/           # 文档元数据、版本、状态、软删除
│   │   ├── conversation/       # 会话、消息、历史与反馈
│   │   ├── ingestion/          # 提交和跟踪数据处理任务
│   │   ├── audit/              # 审计事件与操作记录
│   │   └── operations/         # 基础运营数据与管理能力
│   ├── repositories/           # PostgreSQL 数据访问层
│   ├── services/               # 跨领域业务编排
│   ├── clients/                # RAG、Worker、对象存储客户端
│   └── migrations/             # 数据库迁移
└── tests/
```

职责：维护确定性业务规则与事实数据，构建服务端授权上下文，管理知识库和文档生命周期，向 RAG 服务传递受权范围，绝不把权限放宽交给模型处理。

### 2.3 RAG 服务：`apps/rag-service`

```text
apps/rag-service/
├── src/
│   ├── api/                    # 内部 RAG API、流式回答接口
│   ├── graph/                  # LangGraph 状态机与节点编排
│   ├── query/                  # Query 分析、改写、扩展、路由
│   ├── retrieval/
│   │   ├── vector/             # Qdrant 向量检索
│   │   ├── keyword/            # PostgreSQL FTS / BM25 检索
│   │   ├── hybrid/             # RRF 融合与候选去重
│   │   └── filters/            # tenant、知识库、角色、版本过滤
│   ├── reranking/              # BGE Reranker 调用与排序策略
│   ├── context/                # 上下文预算、去重、压缩、引用编号
│   ├── generation/             # Prompt、LLM 调用、结构化输出
│   ├── citation/               # 引用绑定、证据校验、原文定位
│   ├── confidence/             # 证据充分性、拒答、澄清策略
│   ├── providers/              # DeepSeek / OpenAI-compatible 适配
│   ├── evaluation/             # 离线评测、Trace 分析与回归
│   └── observability/          # Token、延迟、模型与检索 Trace
└── tests/
```

职责：在受权上下文内完成查询理解、检索、重排、证据验证、生成和 Citation；模型与检索策略可独立迭代，但不可绕过 API 服务修改业务事实或权限。

### 2.4 数据处理服务：`apps/data-worker`

```text
apps/data-worker/
├── src/
│   ├── workers/                # 队列消费者与任务调度
│   ├── ingestion/              # 文件校验、上传接收、任务创建
│   ├── parsers/                # PDF、DOCX、Markdown、TXT、Excel 解析器
│   ├── cleaning/               # 清洗、去噪、规范化、去重
│   ├── chunking/               # 结构优先切分、递归兜底、父子关系
│   ├── metadata/               # 页码、标题、版本、ACL 等 Metadata 构建
│   ├── embedding/              # BGE-M3 向量生成与模型版本管理
│   ├── indexing/               # Qdrant 写入、更新、删除与重建
│   ├── storage/                # MinIO / S3 原文件与解析产物操作
│   ├── quality/                # 文档质量检查、异常与失败重试
│   └── connectors/             # V2 外部系统连接器预留
└── tests/
```

职责：将企业原始资料转换为可治理、可检索的知识资产。该服务是耗时、可失败、可重试的离线 Pipeline，不阻塞在线问答。

### 2.5 共享包、基础设施与文档

- `packages/contracts/`：定义 API 请求响应、异步任务事件、Citation、权限上下文和评测结果等跨服务契约。
- `packages/config/`：统一环境变量、配置校验和服务配置约定。
- `packages/prompt-assets/`：集中管理系统 Prompt、回答与拒答模板及版本号。
- `packages/eval-datasets/`：保存脱敏黄金问题、预期来源、风险标签和评测说明。
- `infra/`：将 Docker、Nginx、数据服务、可观测性与环境配置标准化，保证本地、测试、Demo 的一致性。
- `docs/`：沉淀架构、数据治理、RAG、权限、安全、部署和 Demo 材料，使项目可评审、可交付、可讲解。

---

## 三、第一阶段开发计划

### 3.1 阶段目标与边界

第一阶段对应 MVP 第一个月，目标是形成以下最小闭环：

```text
管理员创建知识库
  → 上传资料
  → 异步解析、Chunk、Embedding 与索引
  → 受权用户检索到对应资料
```

本阶段不实现完整聊天、Hybrid Search、Reranker、Agent、外部 Connector 和复杂 ACL；这些能力进入后续阶段。

### 3.2 优先级任务清单

| 优先级 | 任务名称 | 负责模块 | 目标 | 完成标准 | 依赖关系 |
|---|---|---|---|---|---|
| P0 | 冻结 MVP 范围与验收样本 | 产品、`docs/`、评测资产 | 明确首月只交付数据入库与基础受权检索，防止范围失控 | 完成 MVP 边界、支持文件格式、演示场景、脱敏示例资料和至少 20 条基础检索问题 | 无 |
| P0 | 初始化 Monorepo 与工程规范 | 根目录、`apps/`、`packages/`、CI | 建立统一仓库和基础规范 | 四个应用可独立启动；环境变量模板、依赖锁定、代码检查与 README 完备 | MVP 范围冻结 |
| P0 | 本地基础设施环境 | `infra/compose/` | 提供一致的开发与 Demo 环境 | PostgreSQL、Qdrant、Redis、MinIO、前端、API、Worker 可统一启动；具备健康检查和数据卷 | Monorepo 初始化 |
| P0 | 核心数据模型与数据库迁移 | `apps/api`、PostgreSQL | 建立企业知识治理的数据底座 | 已定义 tenant、用户、部门、角色、知识库、成员、文档、处理任务等实体；业务对象含 `tenant_id` 和审计时间字段 | 基础设施环境 |
| P0 | 身份认证与基础授权上下文 | `apps/api`、`apps/web` | 实现基础身份、租户隔离和知识库级访问控制 | 用户只能读取本租户且有成员关系的知识库；服务端可向 RAG 服务传递可信受权范围 | 核心数据模型 |
| P0 | 知识库与文档管理 API | `apps/api` | 管理知识库和文档业务生命周期 | 支持创建知识库、成员关系、文档记录、处理状态查询、软删除；状态含上传、处理中、成功、失败、已删除 | 核心数据模型、基础授权 |
| P0 | 文件上传与对象存储 | `apps/api`、MinIO | 接收并保存原始知识资料 | 支持 PDF、DOCX、Markdown、TXT；完成类型、大小、空文件校验；原文件保存到对象存储并创建处理任务 | 文档管理 API |
| P0 | 异步任务与任务状态闭环 | `apps/data-worker`、Redis、API | 让耗时数据处理不阻塞用户交互 | Worker 可消费队列任务；进度、错误、重试次数回写数据库；失败任务可以人工重试 | 文件上传、基础设施 |
| P0 | 文档解析与标准化 | `apps/data-worker/parsers` | 输出统一文档结构 | 支持 PDF、DOCX、Markdown、TXT；提取正文、标题层级、页码或段落位置；解析异常必须明确标记 | 异步任务 |
| P0 | 清洗、Chunk 与 Metadata 构建 | `apps/data-worker/cleaning`、`chunking`、`metadata` | 构建可治理、可引用、可检索的 Chunk | 完成空内容过滤、基础去重、结构优先切分；Chunk 含 tenant、知识库、文档、页码/章节、版本、状态、权限 Metadata | 文档解析 |
| P0 | BGE-M3 向量化与 Qdrant 索引 | `apps/data-worker/embedding`、`indexing` | 将有效 Chunk 写入可过滤向量索引 | 批量生成向量并写入 Qdrant；Payload 具备权限和版本字段；记录模型版本；失败可重试；向量入库成功率不低于 95% | Chunk 与 Metadata |
| P0 | 文档更新、软删除与索引一致性 | API、Worker、Qdrant | 避免过期、删除或失败文档被继续检索 | 删除后不再被检索；更新生成新版本；失败索引不标记可用；PostgreSQL 与 Qdrant 状态一致 | 文档 API、索引能力 |
| P1 | 最小管理台：知识库、上传、处理状态 | `apps/web` | 让 Demo 用户无需接口工具即可完成资料入库 | 管理员可创建知识库、上传资料、查看状态、查看失败原因并重试；普通用户不能执行管理操作 | 文档 API、异步任务 |
| P1 | 基础受权向量检索验证接口 | `apps/rag-service`、API、Qdrant | 验证索引可用，且没有越权检索 | 给定用户和问题，只返回其有权范围的 Top-K Chunk；结果含标题、位置和 Chunk 标识；跨租户、跨知识库泄露为 0 | 授权上下文、向量索引 |
| P1 | 第一阶段测试、Trace 与验收 | `tests/`、各服务 | 建立数据闭环与权限回归保护 | 覆盖上传、解析、Chunk、索引、软删除、权限过滤、失败重试；保留任务日志和检索 Trace；可端到端稳定演示 | 全部前置任务 |

### 3.3 第一阶段验收标准

以下流程能够在本地 Docker 环境中稳定演示：

1. 管理员登录后创建知识库，并添加成员。
2. 管理员上传一份支持格式的资料。
3. Worker 完成解析、清洗、Chunk、BGE-M3 向量化和 Qdrant 索引。
4. 有权限用户可检索到对应 Chunk、文档标题与原文位置。
5. 无权限用户以及其他租户用户无法检索到该资料。
6. 删除、失败和重试场景有明确状态、日志和一致的检索结果。

### 3.4 后续阶段衔接

第一阶段完成后，第二阶段再建设 Hybrid Search、Reranker、Context 组装、LLM 问答、Citation、对话历史与反馈；第三阶段补齐运营管理、测试部署与交付材料，再进入企业增强和 Agent 自动化演进。
