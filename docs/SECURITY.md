# MetricPilot-Agent 安全架构与防护说明

本文档概述 MetricPilot-Agent 在认证鉴权、只读 SQL 护栏、行级隔离（RLS）、列级脱敏血缘、隔离沙箱及审计配额方面的纵深防御设计。

## 1. 认证与权限边界

- **密码与会话令牌**：使用零外部依赖的 `scrypt` 加盐哈希存储密码；采用 HS256 JWT（携带 `jti` 与 `token_version`），支持改密/重置密码即时踢下线、登出 `jti` 黑名单注销（内存 / Redis 共享）以及前端单飞无感续期。
- **登录防爆破限流**：支持内存滑动窗口或 Redis 共享限流（`REDIS_URL`），可按部署拓扑配置 `TRUST_PROXY_HEADERS`。
- **OIDC SSO 单点登录**：基于无状态 HMAC 签名 `state`（300s 有效期）防 CSRF，固定配置回调地址避免开放重定向，JWT 通过 URL `#` Fragment 回传不进入服务端访问日志。
- **API Key（`mp_sk_...`）细粒度授权**：
  - 仅持久化 SHA-256 哈希，明文只在创建时返回一次。
  - `CurrentUser` 显式区分 `auth_via`（`jwt` / `api_key`）并强校验 `api_key_scopes`：
    - 无 `admin` scope 的 API Key 禁止访问 `/api/admin/*`（即便属于管理员账号）。
    - 禁止任何 API Key 调用 `/api/api-keys` 自管密钥。
    - `/api/open/v1/ask` 与 ChatOps 回调要求 `chat` 或 `query` scope。
    - SQL 工作台（运行 / `EXPLAIN` / AI 副驾驶）要求 `query` scope。
- **资源归属隔离**：知识库支持 `public` / `team`（指定部门）/ `private` 三级可见性；会话、报表、订阅、告警、导入任务与黄金案例均强制校验归属与可见性。历史无主报表（`owner_id IS NULL`）仅允许管理员修改，杜绝普通用户抢占。

## 2. 只读 SQL 护栏与行级隔离（RLS）

- **多方言 AST 校验**（`security/sql_guard.py`）：基于 `sqlglot` 支持 `postgres` / `mysql` / `starrocks` / `doris` / `clickhouse` / `mssql`，仅放行单条 `SELECT` / CTE / 集合查询，拦截 DML/DDL/锁表/导出语句与危险系统函数（如 `pg_sleep`、`dblink`、`load_file`、`xp_cmdshell`、`OPENROWSET`、`url()` 等）。
- **Schema / 表白名单与限流**：强制限定知识库授权表清单、行数 `LIMIT`/`TOP` 上限与只读事务超时。
- **全链路 RLS 强制注入**（`security/data_policy.py`）：
  - `PolicyEnforcedQueryExecutor.rewrite_sql()` 在对话取数、SQL 工作台、**`EXPLAIN` 执行计划体检**、零模型报表刷新、定时订阅推送及阈值告警等路径统一注入行级过滤谓词。
  - **`EXPLAIN` 采用 fail-closed 策略**：RLS 重写失败立即返回 HTTP 400 阻断，绝不在原始 SQL 上执行。
  - **报表筛选候选过滤**：`GET /api/reports/filter-options/{kb_id}` 自动对受 RLS 限制维度取允许值交集。

## 3. 列级敏感数据脱敏与血缘追踪

- **7 种内置脱敏策略**：`phone`、`email`、`id_card`、`bank_card`、`name`、`redact`、`hash`。
- **防别名与嵌套查询绕过**：`resolve_sql_mask_targets()` 基于 `sqlglot` 对作用域自底向上追踪血缘，覆盖：
  - 列别名与表达式（如 `SELECT phone AS contact`、`COALESCE(unit_cost, 0) AS c`）
  - 单层与多层嵌套 `WITH` CTE + `SELECT *`
  - 衍生子查询（Derived Table）
  - 顶层及 CTE 内部的 `UNION` / `UNION ALL` 分支合并
- **筛选样本脱敏**：`sanitize_filter_options_for_policies()` 从全局筛选候选中剔除受脱敏策略保护的列，防止泄露原始枚举样本值。
- **敏感字段自动扫描**：后台「部门与安全」提供 `GET /api/admin/policies/suggest`，自动扫描知识库表/列元数据并推荐对应脱敏策略，支持单行与批量一键启用。

## 4. 沙箱隔离、防 SSRF 与防 XSS

- **受控 Python 分析沙箱**：AST 导入白名单 + 双下划线/危险函数拦截 + 无密钥隔离子进程 + 超时强杀。
- **SSRF 防护**：外部数据库直连（拦截平台自身库与未授权私网地址）、MCP 服务地址（`validate_mcp_url`）以及定时推送 / 告警 / 飞书异步回调 Webhook（`validate_webhook_url`）均强制执行目标 URL 合法性校验。
- **XSS 与动态图表防护**：前端全仓零 `dangerouslySetInnerHTML` / `innerHTML` / `eval`；AI 动态绘图配置强制通过脚本拦截、series 白名单、桑基图 DAG 环路检测与底层数值溯源核验。

## 5. 配额控制与双轨审计

- **每日 Token 配额**：对话 `/api/chat`、开放接口 `/api/open/v1/ask` 与飞书/钉钉/企微 ChatOps 回调均强制校验用户每日 Token 限额（超额返回 HTTP 429 并计入 Prometheus 指标）。
- **双轨审计日志**：
  - `QueryAuditLogModel` 记录所有问数 SQL、耗时、Token 消耗与状态（含 Open API / ChatOps）。
  - `AdminAuditLogModel` 记录角色变更、重置密码、部门/策略变更、知识库删除、黄金 SQL 审核及缓存清理等管理操作。

## 6. 生产部署安全 Checklist

- 设置 `APP_ENV=production`，并配置强随机 `JWT_SECRET_KEY`、`APP_SECRET_KEY` 及默认管理员强密码（`startup_guard.py` 启动时自动强检）。
- 显式配置 `CORS_ALLOWED_ORIGINS` 白名单，禁止通配符 `*`。
- 前置 Nginx / Caddy 启用 HTTPS 与网关级限流；多副本部署配置 `REDIS_URL` 共享限流、黑名单与缓存。
- 对接外部数仓时务必使用**数据库侧只读账号**并遵循最小表权限原则。
