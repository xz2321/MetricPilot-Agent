<div align="center">

# MetricPilot-Agent · 数航

**基于 LangGraph Multi-Agent、双向 MCP 与 PostgreSQL 的全栈智能问数（ChatBI）与自动归因分析平台**

[![CI](https://github.com/xz2321/MetricPilot-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/xz2321/MetricPilot-Agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791?logo=postgresql&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-2.x-6E56CF)
![License](https://img.shields.io/badge/License-MIT-green)

</div>

MetricPilot-Agent 是一套从零构建的企业级智能数据分析与问数引擎，打通「**多路元数据召回 → SQL 生成与自修正 → 确定性统计与归因 → 交互式图表 → HITL 歧义追问 → 自助数据接入与知识库在线治理**」完整闭环：

- **AI 自主经营体检与深度诊断（Autonomous Analyst Agent）**：支持零提问一键发起 **5 阶段自主分析闭环**（`analyst_profiler` 画像规划 → `analyst_scanner` 并发摸底 + 纯 Python **IQR / Z-Score / 帕累托 80/20 / 跨期归因**异动扫描 → `analyst_hypothesizer` 提出可证伪假设 → `analyst_verifier` 并发下钻验证 → 触发式有界多跳反思 `analyst_reflector` 顺藤摸瓜深挖 SKU/活动 → `analyst_synthesizer` 输出 `已证实/部分成立/已证伪` 裁定与 **P0/P1/P2** 建议 + **Python 数字防幻觉核验（Fidelity Score）**）；前端支持实时异动预警条、阶段分组折叠轨迹、假设一键定位证据卡与行动建议一键深挖。
- **Multi-Agent 混合编排与快慢模型分层提速**：Supervisor 总控（多轮上下文改写 + 二级歧义分级 + `fast_sql` / `complex_analysis` / `report` / `autonomous` / `tool_only` / `chitchat` 分流 + 入口写操作/注入拦截）+ SQL Agent（三路元数据召回与 `EXPLAIN` 自修正）+ 确定性统计与 ECharts 绘图 Agent + 内置工具与受控 MCP ReAct Agent + 数字一致性防幻觉 Synthesizer；通过 `LLM_FAST_MODEL`（如 `deepseek-chat`）承担路由、蓝图规划与首轮 SQL 生成，强模型（`LLM_MODEL`）专注 SQL 修复与深度综合洞察，实测 4 卡经营报表生成从 `164.3s` 降至 `39.9s`（提速约 `4.1×`）。
- **CRAG 扩召回、空结果自愈与缺数容错闭环**：混合检索自动沿外键 1-hop 扩散补全维度表；首轮判定上下文不足时自动触发 1 轮 CRAG 扩召回并升级强模型重生成；针对 `0` 行结果与单行 `NULL`/`0` 值聚合结果自动执行**时间越界识别**、**低阈值枚举重召回**与**高基数文本列受控采样**自修正；面对半缺半有复合提问先交付可算部分图表与结论，缺数部分明确说明并提供**跨知识库一键切换重查**、**上传补数/外库直连快捷入口**及**快模型门控自动回退外部 MCP 兜底**。
- **一句话智能报表（Report Mode）**：「一句话报表」模式下自动规划 3~4 张互补分析卡片（顶部核心 KPI + 趋势走势 + 结构对比 + 排行明细），跨卡片统一口径与时间范围，并发执行 SQL 并流式渐进渲染看板，支持单卡下钻追问、多 Sheet 美化 Excel（`.xlsx`）导出、PDF 打印与全屏演示。
- **我的常用报表与秒级零模型刷新**：支持将任意已生成的分析报表或「自主体检档案」收藏至侧边栏「我的常用报表」持久化保存；点击「刷新数据」直接跳过大模型与向量检索，经 `sqlglot` 二次安全校验后并发重跑全部卡片 SQL 并重算 KPI、ECharts 配置与**复查对比（本次 vs 上次刷新 KPI 涨跌及新增/消除异动）**，**0 次 LLM 调用**、实测 `0.07s ~ 0.63s` 完成全量刷新；ChatBI 问答与报表卡片共享前端零请求 11 种视图一键切换（自动 / 柱状 / 条形 / 折线 / 环形 / 漏斗 / 帕累托 / 堆叠 / 热力 / 散点 / 瀑布）。
- **自动时间感知与内置时间工具**：每次对话自动向编排节点与 SQL Agent 注入当前系统日期/时间/星期，并内置 `get_current_time` 与 `resolve_relative_date_range` 工具，直接响应时间查询并精确锚定“上个月 / 本周 / 去年”等相对时间口径。
- **人机协同追问（HITL）**：基于原生异步 `PostgresCheckpointSaver` 与 LangGraph `interrupt()` / `Command(resume=...)`，面对阻塞性歧义暂停并推送可点击选项卡片，用户确认后从断点续跑，且历史会话回放时自动标记已选择项。
- **两层专业数据分析图表与受控 AI 动态兜底绘图**：Python 确定性函数完成缺失周期零填充（含数字/季度/周/ISO 日期自然排序，排除 `*_days` / `lead_time` 等时长列误判为时间轴）、环比增速（MoM）、IQR/Z-Score 离群与帕累托集中度扫描、跨期维度归因以及诊断报告**数字忠实度核验（Fidelity Verifier）**；**Tier 1 确定性模板库**基于自然语言意图与数据形态自动路由并生成专业分析师图表（热力图、四象限散点图含中位线分区、漏斗图、瀑布归因桥、帕累托 80/20 线、堆叠柱状/面积、水平条形 TopN、双轴与环形图）；多指标量纲差异 ≥ 15× 时**自动切换左右双 Y 轴**防「矮柱子」，前端支持**指标显隐胶囊**实时重算 Y 轴刻度，并将分类轴标题独立居中渲染在画布下方彻底避免旋转标签重叠；**Tier 2 有界 AI 动态兜底引擎**针对模板外需求（雷达图、桑基图、旭日图、矩形树图、南丁格尔玫瑰图、箱线图、极坐标、单行核心 KPI 仪表盘）生成纯 JSON ECharts 配置并强制通过 **XSS/脚本拦截、series 白名单、桑基 DAG 环路检测与底层数值溯源核验**，遇到无 GeoJSON 地理底图或单值无意义图表时自动零额外模型调用优雅降级并附带透明说明。图表工具栏内置 **配色选择器**（7 套专业色板 + 自定义品牌主色取色器），支持单图切换与「设为全局默认」，并同步作用于放大视图与高清 PNG 导出。
- **全屏数据中心与知识库在线编辑**：支持 **Excel（多 Sheet）/ CSV（UTF-8/GBK 自动探测）上传** 与 **外部 PostgreSQL / MySQL 只读直连**；支持**知识库在线编辑**（含内置数仓 `local_dw` 表字段物理类型校验与同步变更）、跨知识库字段主键隔离、以及失败上传任务保留目标知识库原子重试。
- **多会话并发流式、轨迹自动收起与完整持久化**：前端支持多会话互不阻塞的并发 SSE 流式输出与按会话独立终止，智能体执行轨迹在流式运行期间实时展开并在完成后自动折叠收起（支持按阶段聚合与明细切换）；后端完整持久化 SQL、结果表（最多 200 行）、图表配置、工具执行轨迹（`agent` / 参数 / 返回值）、追问卡片、提示与错误信息，并支持会话删除。
- **全链路容错与友好告警体系**：Embedding 服务异常或超时时自动降级为 PostgreSQL 关键词 `ILIKE` + `pg_trgm` 枚举检索（小/中库兜底全表加载）并在前端醒目提示；大模型 `401 / 402 / 403 / 429` 致命接口错误统一分类、立即早停并推送清晰中文告警（杜绝无效重试与占位兜底文案）；外部 PostgreSQL / MySQL 连接配置 10s 超时、连接/认证/权限/SSL/查询超时故障自动脱敏转为中文提示且零无效 SQL 重写；前端配备顶层 React `ErrorBoundary` 防白屏与长流 SSE 断连一键恢复（`重新拉取会话结果` / `重新提问`）。
- **双向 MCP（`mcp 2.x`）**：内置 SSRF 防护的 MCP 客户端供智能体调用外部工具；同时通过 `MCPServer` 在 `/mcp` 暴露 `list_knowledge_bases`、`query_data`、`analyze_question` 工具与 `kb://{kb_id}/schema` 只读资源。
- **多方言 SQL 安全护栏**：基于 `sqlglot` AST 校验（支持 `postgres` / `mysql` / `starrocks` / `doris` / `clickhouse` / `mssql`），仅允许单条只读 `SELECT` / CTE / 集合查询，拦截 DML/DDL/危险系统函数（含 `xp_cmdshell`、`OPENROWSET`、`url()` 等），强制 Schema 与知识库表白名单、行数 `LIMIT`/`TOP` 上限与只读事务超时保护。
- **多用户 RBAC 隔离与管理员后台**：内置零依赖 `scrypt` 密码哈希 + HS256 JWT（支持 `token_version` 改密/重置密码即时踢下线）与滑动窗口防爆破限流（可配置 `TRUST_PROXY_HEADERS`）；知识库 / 会话 / 报表 / 导入任务 / 草稿全面支持 `owner_id` 与 `public`/`private` 隔离；管理员后台提供用户管理、全局 **「查询审计日志」**（统计、耗时与 SQL 预览筛选）以及 **「MCP 工具」** 集中下发。
- **加密多 MCP 管理与细粒度工具授权**：外部 MCP Token 通过 `build_secret_box` 对称加密存储，支持公共下发 + 个人私有、单工具独立勾选与 `mcp_tool_overrides` 白名单交集、多服务 ReAct 冲突消歧路由；对外 `/mcp` 服务端仅暴露 `public` 知识库，并支持可选 `MCP_SERVER_API_KEY` Bearer 鉴权。
- **生产级安全加固与部署体验**：严格 CORS 域名白名单、外部数据库直连 SSRF 与平台自身库防护（`ALLOW_PRIVATE_EXTERNAL_DB`）、双语中英文表头/图表动态标签同步、防重叠高清宽幅导出 PNG、可收起侧边栏与待审核草稿红点角标、历史会话搜索/重命名/批量清理、前端 `manualChunks` + `React.lazy` 按需拆包（入口包 `132.36 kB`），以及根目录 `docker-compose.yml` 一键全栈启动（PostgreSQL + FastAPI + Nginx）。
- **定时报表订阅与消息推送（主动送数 + 只读看板直达）**：基于现有零模型并发刷新与异动扫描，支持为常用报表配置每天 / 每周 / 固定间隔调度及**仅异动时推送**；内置 SSRF 防护与加密存储的 **飞书 / 钉钉 / 企业微信 / 通用 Webhook**（含 HMAC 加签）、手动立即推送测试及完整推送日志审计。每次推送自动生成带有效期的**只读交互式看板快照链接**（默认 7 天有效、自动隐藏 SQL，可通过 `PUBLIC_BASE_URL` / `SUBSCRIPTION_ATTACH_SHARE_LINK` 配置）：飞书卡片附主按钮直达，钉钉/企微附 Markdown 链接，通用 Webhook 附 `share_url` 字段。
- **用户反馈纠偏与黄金 SQL 案例库（越用越准）**：问答结果底部支持一键点赞（再次点击可取消、同消息去重更新）与口径纠偏（附说明与参考 SQL）；管理员或知识库负责人在后台 **「纠偏与案例」** 标签页审核后，经 `sqlglot` 安全校验入库并自动同步 `pgvector`（`entity_type="few_shot"`），SQL Agent 检索时自动召回匹配案例（向量优先、关键词兜底）并注入 Prompt 优先复用，同时统计 `hit_count` 命中次数。
- **成本控制与运维可观测性**：基于 LangChain 回调按快/慢模型分层统计每次问数的 Token 消耗与预估费用（CNY），支持全局与按用户配置**每日 Token 配额上限**；内置线程安全 Prometheus `/metrics` 端点（可选 `METRICS_API_KEY` Bearer 鉴权），暴露 HTTP/SQL P50/P95、慢 SQL、LLM 错误分类、活跃流式数与配额拦截计数；管理员后台 **「成本与监控」** 标签页提供 7/14/30 天消耗趋势、用户配额在线调整、知识库成本排行与进程实时指标看板。
- **企业级权限与单点登录（部门共享 / RLS / 脱敏血缘 / OIDC SSO）**：支持部门创建与成员分配、知识库三级可见性（`public` / `team` 指定部门 / `private`）；基于 `sqlglot` AST 自动注入**行级过滤（RLS）**（含 `EXPLAIN` fail-closed 强制重写），支持 `phone` / `email` / `id_card` / `bank_card` / `name` / `redact` / `hash` 7 种**敏感字段脱敏**及自底向上 **CTE / 衍生子查询 / `UNION` 血缘追踪**（堵住改别名绕过），管理后台内置**一键扫描敏感字段**（`GET /api/admin/policies/suggest`）与一键批量保护；在对话取数、SQL 工作台、筛选候选值与零模型报表刷新全链路强制生效；内置无状态 HMAC `state` 的标准 **OIDC SSO** 一键登录（可对接飞书/钉钉/企微网关并按部门名自动入组）。详情见 [`docs/SECURITY.md`](docs/SECURITY.md)。
- **多实例高可用与规范化演进**：登录/注册限流器支持 **Redis 滑动窗口**（`REDIS_URL`，纯标准库 RESP 实现且故障自动降级内存）；定时推送调度采用 PostgreSQL `FOR UPDATE SKIP LOCKED` 乐观推进防多副本重复发送，并提供独立 Worker 进程（`python -m metric_pilot.scripts.worker`、`RUN_EMBEDDED_WORKERS=false`、`docker-compose.yml` `--profile ha`）；内置 **Alembic** 版本化异步迁移（`0001` / `0002` / `0003`）、**StarRocks / Apache Doris** 方言扩展与知识库**一键表结构漂移巡检**（`POST /api/knowledge-bases/{kb_id}/check-drift`）。
- **安全闭环增强（定时 RLS / 脱敏 + 管理操作审计 + 策略沙盒）**：定时报表推送执行前强制校验创建人启用状态与知识库访问权，并按创建人策略自动注入 RLS 与敏感字段脱敏；新增 `app.admin_audit_logs` 记录角色变更、重置密码、部门/策略配置、知识库删除/批量指标导入、黄金 SQL 审核及公开 MCP / 报表分享操作（后台「审计日志」支持问数 SQL 审计与管理操作审计切换）；「部门与安全」提供**权限规则试跑预览沙盒**，可模拟指定成员实时查看改写后 SQL 与脱敏样例结果。
- **热点缓存、推送重试与自动化 CI**：新增按知识库版本号与权限指纹隔离的 **Redis / 进程内 LRU 热点问数缓存**（命中可 0 Token 秒回，输入框支持「跳过缓存」开关，`/metrics` 暴露命中/未命中计数，策略/知识库/黄金 SQL 变更自动失效，管理后台 **「成本与监控」** 支持查看缓存状态及按全部或指定知识库一键手动清空并记入审计日志 `POST /api/admin/cache/clear`）；Webhook 推送支持 429/5xx/网络抖动**指数退避自动重试**；新增 `.github/workflows/ci.yml` 自动执行后端 `ruff` + `pytest`、前端 `tsc/vite build` 与 `docker compose config` 校验。
- **看板交互筛选、只读分享与自动漂移告警**：报表顶部支持**全局日期与维度联动筛选**（`sqlglot` AST 安全注入并复用零模型并发刷新）；常用报表支持生成**带有效期、可选隐藏 SQL 源码的免登录只读分享链接**（`/?share=<token>`，支持浏览计数与随时撤销），升级 **A4 横版 PDF 打印**（自动将 ECharts 画布快照为高清图避免分页截断）；后台 Worker 与嵌入式任务定期巡检外部数仓**表结构漂移**并去重写入告警中心（支持可选 Webhook 推送与前端「知道了」确认）。
- **口径文档自动提炼指标（冷启动提效）**：知识库管理页支持上传 `.md` / `.txt` / `.pdf` / `.docx` 指标口径说明文档（`POST /api/knowledge-bases/{kb_id}/extract-metrics`），自动结合当前表结构通过快模型提炼指标编码、口径、公式与同义词（附确定性正则解析兜底），人工核对后一键批量入库并同步 `pgvector` 检索索引。
- **Token 级流式输出与在线模型配置（热切换）**：最终回答综合节点通过 `_JsonFieldStreamExtractor` 从 LLM 流式响应实时抽取 `answer_delta` SSE 事件逐字上屏；新增 `app.llm_configs` 表（Alembic `0004_llm_configs`）与后台 **「模型配置」** 标签页，支持强/快双层模型 API Key 加密托管、常用预设一键填入、在线连通性探测与**免重启热切换**（`reload_runtime_llms`）。
- **ClickHouse & SQL Server（MSSQL）只读连接器**：新增零原生 ODBC 依赖的 **ClickHouse HTTP API**（强制 `readonly=1`、`max_execution_time`）与纯 Python **SQL Server `python-tds`**（`READ UNCOMMITTED`、`SET PARSEONLY ON` 预检）连接器，全面打通表结构探测、查询执行、`sqlglot` 安全护栏、RLS/脱敏、看板筛选与结构漂移巡检。
- **前端工程化单测与后台模块化**：引入 **Vitest** 单元测试套件（`format`、`labels`、`chartBuilder` 共 `11` 条用例）与 **Playwright** 端到端冒烟测试（登录流式 Markdown/图表/血缘、后台 8 标签页巡检、ER 图渲染）并纳入 GitHub Actions CI；将 `AdminModal.tsx` 拆解为 `AdminUsersTab`、`AdminMcpTab`、`AdminAuditTab`、`AdminLlmTab`，并拆分后端 `admin.py`（`admin_audit` / `admin_access` / `admin_llm`）与前端 `useChatStream.ts` / `ReportFilterAndShareBar.tsx`。
- **全场景流式输出、快捷导出与 ECharts 按需瘦身**：将 `stream_json_field` 共享流式引擎接入普通对话、**一句话报表**与 **AI 自主体检**（`report_summary_delta`）；单轮明细表支持一键导出 **CSV / Excel（`.xls`）**，回答卡片支持一键 **复制 Markdown**；ECharts 切换为 `echarts/core` 按需引入，图表包体积从 `1,036.33 kB`（gzip `343.42 kB`）降至 **`798.58 kB`（gzip `264.66 kB`，瘦身 `22.9%`）**。
- **口径血缘条、知识库配置迁移与 ER 关系图**：问答与报表底部自动展示 **口径来源/可信度条**（知识库、方言、引用表、SQL 条数、RLS 行级过滤与脱敏生效标识）；知识库支持 **JSON 配置包导出/导入**（含表列描述、同义词、指标与经 `sqlglot` 校验的黄金 SQL）；数据中心编辑器内置纯 SVG 交互式 **实体关系图（ER 图）** 可视化外键关联。
- **生产安全基线与运维闭环**：新增 `startup_guard.py` 在 `APP_ENV=production` 启动时强制拦截弱 `JWT_SECRET_KEY` / `APP_SECRET_KEY` / 默认弱口令与通配符 CORS；JWT 携带 `jti` 并新增 `POST /api/auth/logout` 黑名单注销与 `POST /api/auth/refresh` **前端单飞无感续期**（到期前自动轮换并支持标签页切换/聚焦校验及多标签安全同步，支持 Redis HA）；临时上传文件支持按 `UPLOAD_RETENTION_HOURS`（默认 `72h`）自动清理。
- **受控 Python 沙箱高级建模（Code Interpreter）**：面向预测、线性回归、皮尔逊相关性、K-Means 聚类、RFM 分群与 Welch A/B 显著性检验（`python_sandbox.py` + `python_agent.py`），通过 **AST 导入白名单 + 双下划线/危险函数拦截 + 无密钥隔离子进程 + 超时强杀** 安全执行 `numpy`/`math`/`statistics` 代码（预注入 `linear_forecast` / `pearson_corr` / `kmeans_cluster` / `welch_ttest`），自动失败重试 1 次并将校验后的动态预测曲线、结果表与可折叠代码卡片回传前端。
- **自定义指标阈值告警（主动盯盘哨兵）与业务指标目录**：新增 `app.metric_alert_rules` / `app.metric_alert_events`（Alembic `0005_metric_alerts`）与 `/api/alerts/*`，支持按固定间隔/每日/每周定时执行零模型只读 SQL 监测（强制经 `sqlglot` AST 与 RLS/脱敏校验），越界自动推送飞书 / 钉钉 / 企微 / Webhook / SMTP 邮件，内置冷却期防刷屏、多实例 `SKIP LOCKED` 调度与未读告警角标确认；面向业务人员新增只读 **「指标字典与数据目录」**（公式、同义词、依赖字段、表字段与枚举预览），支持一键 **「立即分析」** 或带公式模板 **「设阈值告警」**。
- **全能效率增强（看板拼装 · 微调 SQL · Word/PPT 导出 · 效率三件套）**：对话卡片支持一键 **「固定到看板」**（追加到已有看板或新建自定义看板，支持卡片上移/下移/删除）；问答与报表 SQL 面板支持分析师 **「编辑重跑」**（强制经 `sqlglot` 只读校验与 RLS/脱敏保护，0 Token 秒级重绘图表并可持久化回写卡片）；报表支持携当前配色高清图表快照一键导出 **Word（`.docx`）与 16:9 PowerPoint（`.pptx`）**；内置 **`Ctrl/Cmd + K` 全局快捷搜索**、**SMTP 邮件 HTML 早报推送**（附只读看板按钮）以及 **暗色模式（Dark Mode，含 ECharts 坐标轴对比度自动适配）**。
- **OpenTelemetry 分布式链路追踪与瀑布图**：接入标准 OTel SDK（`observability/tracing.py`），为 `chat.stream`、Supervisor、SQL 检索/生成/执行、Python 沙箱、报表与自主体检打满父子 Span 埋点；支持可选 `OTEL_EXPORTER_OTLP_ENDPOINT` 对接 Jaeger / Langfuse，同时内置线程安全 RingBuffer 与后台 **「成本与监控 → 链路追踪 (OTel)」** 交互式瀑布耗时图，回答血缘条附带可复制 `Trace ID`。
- **分析交互与工作流全升级（下钻 / 联动筛选 / 自动选库 / `@#` 补全）**：图表支持点击数据点一键 **下钻追问** 或在看板中 **联动筛选整板卡片**（复用零模型 `/api/reports/filter`）；输入框支持 **`@指标 / #表`** 语义联想补全、个人 **常用问法收藏** 及 **自动选库（Auto-Route KB）** 开关；支持用户消息 **编辑重问**、AI 回答 **跳过缓存重新生成** 与明细表内关键词筛选 + 智能合计/均值行；全链路修复 `singleTilde: false` 保留中文波浪号范围并完善窄屏抽屉与暗色模式对比度。
- **平台扩展包（Alembic `0006_platform_extensions`）**：
  - **多轮会话复盘导出与只读分享**：支持导出 Markdown（`.md`）/ Word（`.docx`）复盘文档及生成带有效期、可选隐藏 SQL 的只读分享链接（`/?session_share=<token>`）。
  - **轻量 SQL 工作台与分析师副驾驶**：表/字段树点击插入、`Ctrl+Enter` 只读运行出图（支持运行中 `AbortController` 取消）、**图表类型一键切换**、双语表头（同步当前知识库字段描述）/ 表内搜索 / 点击排序 / 合计均值汇总行与 **CSV / Excel 导出**、**`EXPLAIN` 执行计划体检**（强制 RLS、全表扫描预警、预估行数与代价）、**AI 解释 / 优化 SQL**、一键固定到看板与沉淀为官方指标。
  - **在线评测中心（Eval Workbench）**：后台 **「质量评测」** 标签页支持自定义 `.json` 评测集上传、零 Token 基准 SQL 健康校验、异步实时 Agent 实测以及 ECharts 通过率/忠实度/耗时趋势对比图。
  - **个人分析偏好记忆 & 官方指标口径版本回滚**：支持持久化保存默认时间范围/单位/简洁风格/自定义指令并自动注入 Prompt（纳入缓存指纹隔离）；指标目录新增 **「口径版本」** 时间轴、Diff 摘要与一键回滚。
  - **开放 API Key（`mp_sk_...`）与群机器人双向问数**：SHA-256 哈希托管并强制校验细粒度 **`scopes`**（禁止无 `admin` scope 的 Key 访问管理接口、禁止 Key 自管密钥），统一接入每日 Token 配额与查询审计日志；提供同步 `/api/open/v1/ask` 与飞书/钉钉/企微双向回调（含飞书 Verification Token、钉钉 HMAC-SHA256 验签与经 SSRF 校验的飞书异步交互卡片回推）。

---

## 系统效果展示

### 1. 主工作台：自然语言问数与双轴趋势图
![主工作台：自然语言问数与双轴趋势图](docs/screenshots/01-workbench-trend.png)

### 2. 人机协同（HITL）：阻塞性歧义自动识别与可点击追问
![人机协同（HITL）：歧义检测与可点击追问卡片](docs/screenshots/02-hitl-clarification.png)

### 3. 内置时间工具与全链路执行轨迹可视化
![内置时间工具与自动系统时间注入轨迹](docs/screenshots/03-builtin-time-tool.png)

### 4. 全屏数据接入中心与知识库在线编辑器
![全屏数据接入中心与知识库在线编辑器](docs/screenshots/04-data-hub-editor.png)

### 5. 一句话智能报表：多卡经营复盘看板与 Excel/PDF 导出
![一句话智能报表：多卡经营复盘看板与 Excel/PDF 导出](docs/screenshots/05-one-sentence-report.png)

### 6. 我的常用报表 & 体检档案：零模型并发刷新与复查对比
![我的常用报表与体检档案零模型并发刷新](docs/screenshots/06-saved-report-fast-refresh.png)

### 7. AI 自主经营体检：无提问全局扫描与实时异动预警
![AI 自主经营体检总览与实时异动预警扫描](docs/screenshots/07-autonomous-diagnosis-dashboard.png)

### 8. 自主假设验证、多跳深挖、数字防幻觉核验与 P0-P2 行动建议
![自主假设验证与 P0-P2 优先级行动建议](docs/screenshots/08-autonomous-hypotheses-actions.png)

### 9. CRAG 缺数容错：部分交付图表结论与跨知识库一键重查
![CRAG 部分交付与跨知识库一键重查](docs/screenshots/09-crag-partial-cross-kb.png)

### 10. 专业图表与 AI 动态兜底绘图：渠道→品类桑基流向图
![专业图表与 AI 动态兜底绘图：桑基图](docs/screenshots/10-dynamic-sankey-chart.jpg)

### 11. 单行核心 KPI 动态仪表盘与阶段轨迹自动收起
![单行核心 KPI 动态仪表盘与轨迹自动收起](docs/screenshots/11-dynamic-gauge-chart.png)

### 12. 管理后台：部门管理、RLS/脱敏策略与权限试跑沙盒
![管理后台部门管理、RLS/脱敏策略与权限试跑沙盒](docs/screenshots/12-admin-access-rls-sandbox.png)

### 13. 管理后台：Token 成本统计、配额控制与 Prometheus 实时监控
![管理后台成本统计、配额控制与 Prometheus 实时监控](docs/screenshots/13-admin-observability-cost.png)

### 14. 管理后台：在线模型配置与强/快双模型热切换
![管理后台在线模型配置与强/快双模型热切换](docs/screenshots/14-admin-llm-config.png)

### 15. 管理后台：问数 SQL 审计日志与详情弹窗
![管理后台问数 SQL 审计日志与详情弹窗](docs/screenshots/15-admin-audit-detail.png)

### 16. 轻量 SQL 工作台：表字段点击插入、EXPLAIN 体检与明细预览
![轻量 SQL 工作台与 EXPLAIN 执行计划体检](docs/screenshots/16-sql-workbench-copilot.png)

### 17. 管理后台：在线评测中心（ECharts 对比图与自定义评测集）
![管理后台在线评测中心与对比图表](docs/screenshots/17-eval-workbench.png)

### 18. 暗色模式与供应链 ERP 多行业知识库工作台
![暗色模式与供应链 ERP 知识库工作台](docs/screenshots/18-dark-mode-erp.png)

---

## 系统架构

```mermaid
flowchart TD
    UI["React 19 + TypeScript + Tailwind + ECharts 工作台"]
    ExtMCP["外部 Agent / IDE (Cursor / Claude)"]

    subgraph API["FastAPI 应用层 (SSE + REST + MCPServer)"]
        ChatAPI["POST /api/chat (SSE 流式 + HITL Resume + 一句话报表)"]
        ReportsAPI["/api/reports/* (常用报表 CRUD · 零模型并发刷新 · 多Sheet XLSX 导出)"]
        IngestAPI["/api/ingestion/*, /api/datasources/*, /api/knowledge-bases/*/editor"]
        MCPServer["MCPServer (/mcp: Tools + kb://{kb_id}/schema)"]
    end

    subgraph Engine["LangGraph Multi-Agent 编排引擎 (Postgres Checkpointer + 快慢模型分层)"]
        Router["Supervisor / Router (Fast LLM)<br/>系统时间注入 · 多轮改写 · 歧义分级 · 复杂度/报表路由"]
        Clarify["HITL interrupt()<br/>结构化选项追问 (上限 2 轮)"]
        ReportAgent["Report Agent<br/>蓝图规划(Fast) → 并发多卡 SQL+Viz → 摘要合成(Strong)"]
        AutoAgent["Autonomous Analyst Agent<br/>摸底扫描 → 确定性异动 → 假设下钻 → 反思深挖 → 防幻觉核验"]
        SQLAgent["SQL Agent (快写强修)<br/>表/列/指标/枚举四维混合检索 · sqlglot 护栏 · EXPLAIN 自修正"]
        ToolAgent["Builtin & MCP Tool Agent<br/>内置时间工具 + SSRF 防护外部 MCP ReAct"]
        VizAgent["Analysis & Viz Agent<br/>缺失周期补齐 · 环比/异常归因 · ECharts Spec"]
        Synth["Synthesizer (Strong LLM)<br/>数字一致核验 · 洞察汇总"]
    end

    subgraph Storage["统一底座: PostgreSQL 16 (单容器)"]
        AppSchema["app schema: 元数据 · 加密数据源 · 常用报表(saved_reports) · 会话轨迹 · Checkpointer"]
        VecIndex["pgvector (HNSW) + pg_trgm (GIN)<br/>单事务原子同步"]
        DWSchema["dw schema: 原创全渠道零售数仓 + 上传暂存表"]
    end

    ExtDB["外部只读数据库 (MySQL / PostgreSQL 直连)"]
    ExtTools["外部 MCP Server (Streamable HTTP)"]

    UI --> ChatAPI
    UI --> ReportsAPI
    UI --> IngestAPI
    ExtMCP --> MCPServer
    ChatAPI --> Router
    MCPServer --> Router

    Router -->|阻塞歧义| Clarify
    Clarify -->|用户确认 resume| Router
    Router -->|一句话报表| ReportAgent
    Router -->|AI 自主体检| AutoAgent
    Router -->|Fast Path 简单取数| SQLAgent
    Router -->|复杂分析/归因 并行扇出| SQLAgent
    Router -->|时间查询 / 外部工具| ToolAgent
    ReportAgent -->|并发多卡子查询| SQLAgent
    AutoAgent -->|多轮并发下钻与反思追查| SQLAgent
    ReportsAPI -->|零模型并发 SQL 刷新| DWSchema
    ReportsAPI -->|零模型并发 SQL 刷新| ExtDB
    ReportsAPI <--> AppSchema

    SQLAgent --> VecIndex
    SQLAgent --> DWSchema
    SQLAgent --> ExtDB
    ToolAgent --> ExtTools

    SQLAgent --> VizAgent
    ToolAgent --> Synth
    VizAgent --> Synth
    Synth --> UI
```

---

## 目录结构

```text
metric-pilot/
├── backend/
│   ├── pyproject.toml
│   ├── alembic/             # Alembic 异步版本化数据库迁移脚本 (0001 / 0002 / 0003 / 0004 / 0005)
│   ├── src/metric_pilot/
│   │   ├── cache/           # 按权限指纹与知识库版本号隔离的 Redis / LRU 热点问数缓存
│   │   ├── config/          # Pydantic Settings + structlog 请求日志 + 故障友好分类
│   │   ├── security/        # scrypt/JWT、SecretBox、Redis 限流器、RLS/脱敏、管理操作审计与 sqlglot 护栏
│   │   ├── db/              # PG 引擎、ORM 模型 (29 张表，含 llm_configs)、异步 Checkpointer、仓储与只读执行器
│   │   ├── retrieval/       # 可插拔 Embedding + PG 混合检索 (pgvector + pg_trgm)
│   │   ├── datasources/     # CSV/XLSX 解析、PG/MySQL/StarRocks/Doris/ClickHouse/MSSQL 直连与漂移巡检告警 (drift)
│   │   ├── ingestion/       # Profiler 画像、LLM 增强、口径文档提炼 (MD/TXT/PDF/DOCX)、原子发布/编辑
│   │   ├── analytics/       # 确定性时序、跨期归因、异常诊断/数字核验、专业图表模板与有界动态绘图 (dynamic_charts)
│   │   ├── tools/           # 内置时间工具与系统时间 Prompt 注入
│   │   ├── mcp/             # SSRF 防护、MCP Client、MCPServer (/mcp)
│   │   ├── agents/          # SQL Agent、Autonomous Analyst、Report Agent、在线 LLM 热加载与 Token 流式 Orchestrator
│   │   ├── api/             # FastAPI 路由（含 /api/auth/sso、/api/admin/llm-configs、reports/sql_workbench/report_exports、/metrics）
│   │   ├── observability/   # LLM Token 计费回调、每日配额追踪与线程安全 Prometheus 指标注册表
│   │   ├── reports/         # 全局筛选 AST 引擎（含脱敏/RLS 样本净化）、SKIP LOCKED 定时推送与重试引擎
│   │   └── scripts/         # seed_demo、evaluate、eval_autonomous、eval_charts 与独立高可用 worker
│   └── tests/               # 单元测试与安全回归（含 CTE/UNION 脱敏血缘、EXPLAIN RLS、API Key scopes、多量纲双轴等，255 cases）
├── frontend/                # React 19 + TypeScript + Vite + Tailwind + ECharts (chartLayout / ChartPalettePopover 拆分) + Vitest (41 tests) + Playwright E2E (7 specs)
├── docs/                    # SECURITY.md 安全架构说明与 README 展示截图（screenshots/）
├── docker/                  # 单容器 pgvector/pg16 Compose 与扩展初始化 SQL
├── docker-compose.yml       # 一键全栈部署编排（PostgreSQL + Backend + Frontend Nginx）
├── evals/                   # 12 题冒烟集 + 100/110 题基准 + 150 题完整评测集 (v3.0) + 自主体检评测集 + 12 题专业图表与动态兜底评测集 (charts_benchmark)
├── .env.example
├── LICENSE
└── README.md
```

---

## 快速开始

### 1. 环境准备

- Python `>= 3.12` + [uv](https://docs.astral.sh/uv/)
- Docker Desktop / Docker Compose
- Node.js `>= 18` + npm

### 2. 配置环境变量

```bash
cp .env.example .env
```

在 `.env` 中填入：
- `APP_SECRET_KEY`：Fernet 密钥（可用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成）
- `LLM_API_KEY`、`LLM_MODEL`、`LLM_BASE_URL`：OpenAI 兼容强模型接口（默认 `deepseek-v4-pro`）
- `LLM_FAST_MODEL`（可选，建议 `deepseek-chat`）：低延迟快模型，启用“快写强修 + 规划/摘要分层”提速；留空则自动复用 `LLM_MODEL`
- `EMBEDDING_PROVIDER`：支持 `tei`、`openai_compatible`（如阿里云百炼 `text-embedding-v4`）或无外部模型依赖的 `deterministic`
- 安全与生产配置（可选，详见 `.env.example`）：`JWT_SECRET_KEY`、`DEFAULT_ADMIN_USERNAME` / `DEFAULT_ADMIN_PASSWORD`、`CORS_ALLOWED_ORIGINS`、`MCP_SERVER_API_KEY`、`TRUST_PROXY_HEADERS`、`ALLOW_PRIVATE_EXTERNAL_DB` 与限流窗口参数

> 如需一键拉起全栈（PostgreSQL + 后端 + 前端 Nginx），可直接执行：`docker compose up -d --build`（默认访问 `http://127.0.0.1:5173`）。

### 3. 启动 PostgreSQL（`pgvector` + `pg_trgm`）

```bash
docker compose -f docker/docker-compose.yaml up -d
```

### 4. 安装后端依赖并初始化全渠道零售演示库

```bash
cd backend
uv sync
# 使用配置的云端或本地 TEI Embedding：
uv run python -m metric_pilot.scripts.seed_demo
# 若暂未部署 Embedding 服务，可使用内置确定性本地向量模式：
uv run python -m metric_pilot.scripts.seed_demo --embedding-provider deterministic
```

演示库默认包含 **3 套独立行业公共知识库**，开箱即可切换演示：
- **全渠道零售经营数据**（`dw` / `retail_demo`）：5 张关联表（`fact_orders`、`dim_channels`、`dim_products`、`dim_customers`、`dim_campaigns`，覆盖 2025 全年 2,460 笔订单及 3 月异动归因埋点）和 7 个标准业务指标。
- **供应链与 ERP 运营数据**（`dw_erp` / `supply_chain_erp`）：5 张关联表（`fact_purchase_orders` 1,800 单、`fact_inventory_snapshots` 1,440 行、`dim_suppliers`、`dim_warehouses`、`dim_materials`，内置 Q3 华南核心芯片延期与不良率飙升埋点）和 6 个标准指标。
- **B2B SaaS 订阅与留存数据**（`dw_saas` / `saas_metrics_demo`）：5 张关联表（`fact_subscriptions`、`fact_product_usage`、`fact_support_tickets`、`dim_accounts`、`dim_plans`，内置 Q3 先进制造客户同步异常引发健康分下滑与流失 MRR 飙升埋点）和 6 个标准指标。

```bash
# 一键灌入供应链 ERP 与 B2B SaaS 两套多行业演示库：
uv run python -m metric_pilot.scripts.seed_industry_demos
# 仅灌入单套或使用确定性本地向量：
uv run python -m metric_pilot.scripts.seed_industry_demos --dataset erp --embedding-provider deterministic
```

### 5. 启动后端与前端

```bash
# 终端 1：启动 FastAPI（含 /mcp 服务端）
cd backend
uv run uvicorn metric_pilot.api.main:app --host 127.0.0.1 --port 8000 --reload

# 终端 2：启动 React 前端工作台
cd frontend
npm install
npm run dev
```

- 前端工作台：`http://127.0.0.1:5173`
- 后端 Swagger 文档：`http://127.0.0.1:8000/docs`
- MCP Server（Streamable HTTP）：`http://127.0.0.1:8000/mcp`

---

## 测试与评测

### 运行自动化测试与代码检查

```bash
cd backend
uv run ruff check src tests
uv run pytest -v

cd ../frontend
npm test
npm run build
npm run test:e2e
```

### 运行评测基准

项目提供 **12 题快速冒烟评测集**（`evals/retail_benchmark_v1.json`）、**100 题基准集**（`evals/retail_benchmark_v2_100.json`）、**110 题鲁棒性增强集**（`evals/retail_benchmark_v2_110.json`）以及 **150 题完整全链路评测集**（`evals/retail_benchmark_v3_150.json`，覆盖 **15 个类别 × 10 题**：基础聚合、多表维度、TopN、指标别名、枚举召回、趋势图表、高阶复杂 SQL、复杂归因、HITL 追问与时间工具、边界拒答、数据不足与自愈鲁棒性、客户与商品深度分析、高阶窗口与队列计算、多轮对话追问、复杂边界与对抗安全）：

```bash
cd backend
# 运行 12 题快速冒烟评测集（报告输出至 evals/latest_report.json）：
uv run python -m metric_pilot.scripts.evaluate --base-url http://127.0.0.1:8000

# 运行 150 题完整版全链路评测集（支持多轮上下文 setup_queries、--concurrency 并发及过滤参数）：
uv run python -m metric_pilot.scripts.evaluate --dataset ../evals/retail_benchmark_v3_150.json --base-url http://127.0.0.1:8000 --concurrency 5

# 按类别或难度抽样执行（例如只测 高阶窗口与队列计算 与 复杂边界与对抗安全）：
uv run python -m metric_pilot.scripts.evaluate --dataset ../evals/retail_benchmark_v3_150.json --categories 高阶窗口与队列计算 复杂边界与对抗安全 --base-url http://127.0.0.1:8000

# 运行 AI 自主经营体检 3 场景评测集（评测异常召回率、卡片 SQL 成功率、反思深挖与数字忠实度）：
uv run python -m metric_pilot.scripts.eval_autonomous --base-url http://127.0.0.1:8000

# 运行 12 题专业图表与动态兜底专项评测集（Tier 1 专业内置图表 + Tier 2 有界 AI 动态绘图 + Tier 3 异常降级）：
uv run python -m metric_pilot.scripts.eval_charts --base-url http://127.0.0.1:8000

# 或使用进程内模式抽样运行指定用例：
uv run python -m metric_pilot.scripts.evaluate --in-process --embedding-provider deterministic --ids agg_total_gmv_orders hitl_vague_request refusal_logistics
```

> **150 题全链路实测基准**（`retail_demo`，DeepSeek + Qwen `text-embedding-v4`，全量 150 题端到端实测）：综合通过率 **99.3%（149/150）**，SQL 执行成功率 **100%**，结果集精确匹配率 **99.0%**，图表 / 归因 / HITL 追问 / 时间工具 / 拒答 / 时间越界 / 部分交付准确率均 **100%**；**14/15 大类达 100%**，P50 中位耗时 **4.32s**，并配套 **255 条后端 pytest**、**41 条前端 Vitest** 与 **7 条 Playwright E2E** 自动化测试。
> **AI 自主经营体检评测基准**（`evals/autonomous_benchmark.json`，3 大端到端场景实测，强制校验 `checked_numbers > 0` 防兜底假满分）：综合通过率 **100%（3/3）**，埋点异常召回均值 **91.7%**，24/24 张自主取数与多跳反思卡片 SQL 执行成功率 **100%**，报告数字防幻觉忠实度平均 **99.0%**（`282/285`，最高 `100%`）。
> **专业图表与动态兜底评测基准**（`evals/charts_benchmark.json`，12 题端到端实测）：综合通过率 **100%（12/12）**——Tier 1 确定性专业模板（热力/散点/漏斗/帕累托/堆叠/水平条形）**6/6（100%）**，Tier 2 有界动态绘图（雷达/桑基/玫瑰/单行仪表盘）安全与数值溯源校验 **4/4（100%）**，Tier 3 缺失 GeoJSON/单值防误绘优雅降级 **2/2（100%）**，P50 中位耗时 **4.41s**。
> **三套独立评测合计**：**164 / 165（99.4%）**。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
