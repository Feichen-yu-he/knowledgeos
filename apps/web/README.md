# KnowledgeOS Web

KnowledgeOS Monorepo 中的 Next.js 前端应用。第一阶段已提供可实际使用的知识库管理、文档入库和 Evidence Retrieval 工作台；浏览器只调用同源 API，不直接访问数据库、向量库或模型服务。

## Local development

```bash
cd apps/web
cp .env.example .env.local
pnpm install
pnpm dev
```

Open [http://localhost:3000](http://localhost:3000), which is the recommended local URL. The development server proxies `/api/v1/*` to `BACKEND_URL` (default `http://localhost:8000`). `http://127.0.0.1:3000` is also allowed for local testing through `allowedDevOrigins`; use one hostname consistently during a login session because cookies are host-scoped. Start the backend separately to see the health check report `在线`.

## Commands

```bash
pnpm dev
pnpm typecheck
pnpm lint
pnpm build
```

## Structure

```text
src/
├── app/             # App Router 页面与布局
├── features/        # 按领域划分的前端模块
├── components/      # 通用 UI 组件
├── lib/             # API Client 等通用基础能力
├── hooks/           # 通用交互逻辑预留
├── stores/          # 前端状态管理预留
└── types/           # 跨功能前端类型预留
public/              # 静态资源
tests/               # 单元与组件测试
```

第一阶段页面包括登录、Evidence Retrieval、知识库管理和文档处理。管理员或知识库 owner/editor 可创建知识库、管理成员、上传资料、查看任务状态、重试失败任务、上传新版本和软删除文档；有权用户可按授权知识库范围检索证据。

对话、LLM 回答、Citation 组装与 Agent 保留 feature 边界，但在后续阶段才进入产品导航。

## API conventions

- Browser calls use `NEXT_PUBLIC_API_BASE_URL`, defaulting to `/api/v1`.
- `next.config.ts` proxies local API calls to the FastAPI backend, avoiding a browser-side backend URL and matching production gateway usage.
- `lib/api/client.ts` 只承载通用请求、序列化和错误处理；具体端点归属于对应 `features/*/api`。
- `features/auth`、`knowledge-base`、`documents` 和 `retrieval` 已分别承载对应的 API 契约、运行时响应校验与页面状态。
- Evidence 卡片使用 API 提供的原始文件名、章节、页码、版本与相关度；前端不自行生成权限范围、任务状态或检索结论。
- 权限、租户隔离、文件校验与 RAG 决策不在浏览器中实现。

## Authentication

- `/login` 使用 `POST /api/v1/auth/login` 登录；成功后只保存响应中的当前用户展示信息。
- 登录令牌完全由后端通过 HttpOnly Cookie 管理。前端不读取 Cookie 中的 JWT，也不向 Web Storage、URL、日志或 React 状态写入 Token。
- 应用启动时通过 `GET /api/v1/auth/me` 恢复当前用户；`POST /api/v1/auth/logout` 成功后回到 `/login`。
- `AuthGate` 只负责加载、跳转和错误恢复体验，不是权限安全边界。tenant、角色、知识库成员和资源权限必须由后端判定。
