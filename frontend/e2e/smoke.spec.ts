import { expect, test, type Page } from "@playwright/test";

const ADMIN_USER = {
  id: "u_admin",
  username: "admin",
  display_name: "系统管理员",
  role: "admin",
  is_active: true,
};

const KB_LIST = [
  {
    id: "retail_demo",
    name: "全渠道零售经营数据",
    description: "2025 全年订单、商品、渠道与活动测试数仓",
    dialect: "postgres",
    table_count: 2,
    tables: ["fact_orders", "dim_channels"],
    visibility: "public",
    can_edit: true,
    owner_name: "系统管理员",
  },
];

async function installApiMocks(page: Page) {
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();

    if (path === "/api/health") {
      return route.fulfill({
        json: { status: "ok", database: "ok", embedding_provider: "openai_compatible" },
      });
    }
    if (path === "/api/auth/sso/providers") {
      return route.fulfill({ json: [] });
    }
    if (path === "/api/auth/login" && method === "POST") {
      return route.fulfill({
        json: { access_token: "mock-jwt-token", token_type: "bearer", user: ADMIN_USER },
      });
    }
    if (path === "/api/auth/logout") {
      return route.fulfill({ json: { status: "ok" } });
    }
    if (path === "/api/auth/me") {
      return route.fulfill({ json: ADMIN_USER });
    }
    if (path === "/api/knowledge-bases") {
      return route.fulfill({ json: KB_LIST });
    }
    if (path === "/api/knowledge-bases/drift-alerts") {
      return route.fulfill({ json: [] });
    }
    if (path === "/api/knowledge-bases/retail_demo/catalog") {
      return route.fulfill({
        json: {
          id: "retail_demo",
          name: "全渠道零售经营数据",
          description: "演示数仓",
          dialect: "postgres",
          column_labels: { channel_name: "渠道", gmv: "成交额" },
          tables: [],
          metrics: [],
        },
      });
    }
    if (path === "/api/knowledge-bases/retail_demo/editor") {
      return route.fulfill({
        json: {
          knowledge_base_id: "retail_demo",
          knowledge_base_name: "全渠道零售经营数据",
          knowledge_base_description: "演示数仓",
          datasource_id: "local_dw",
          datasource_kind: "local_dw",
          dialect: "postgres",
          tables: [
            {
              name: "fact_orders",
              source_name: "fact_orders",
              role: "fact",
              description: "订单事实表",
              row_count: 2460,
              columns: [
                {
                  name: "order_id",
                  original_name: "order_id",
                  data_type: "text",
                  role: "pk",
                  description: "订单号",
                  aliases: [],
                  sample_values: [],
                  cardinality: 2460,
                  null_ratio: 0,
                  is_enum_indexed: false,
                  enum_values: [],
                },
                {
                  name: "channel_id",
                  original_name: "channel_id",
                  data_type: "text",
                  role: "fk",
                  description: "渠道外键",
                  aliases: [],
                  sample_values: [],
                  cardinality: 6,
                  null_ratio: 0,
                  is_enum_indexed: false,
                  enum_values: [],
                },
                {
                  name: "gmv",
                  original_name: "gmv",
                  data_type: "numeric",
                  role: "measure",
                  description: "成交额",
                  aliases: [],
                  sample_values: [],
                  cardinality: 1000,
                  null_ratio: 0,
                  is_enum_indexed: false,
                  enum_values: [],
                },
              ],
            },
            {
              name: "dim_channels",
              source_name: "dim_channels",
              role: "dimension",
              description: "渠道维表",
              row_count: 6,
              columns: [
                {
                  name: "channel_id",
                  original_name: "channel_id",
                  data_type: "text",
                  role: "pk",
                  description: "渠道 ID",
                  aliases: [],
                  sample_values: [],
                  cardinality: 6,
                  null_ratio: 0,
                  is_enum_indexed: false,
                  enum_values: [],
                },
                {
                  name: "channel_name",
                  original_name: "channel_name",
                  data_type: "text",
                  role: "dimension",
                  description: "渠道名称",
                  aliases: [],
                  sample_values: ["天猫旗舰店", "抖音直播间"],
                  cardinality: 6,
                  null_ratio: 0,
                  is_enum_indexed: true,
                  enum_values: ["天猫旗舰店", "抖音直播间"],
                },
              ],
            },
          ],
          metrics: [],
          suggested_joins: [
            {
              from_column: "fact_orders.channel_id",
              to_column: "dim_channels.channel_id",
              reason: "外键关联",
            },
          ],
        },
      });
    }
    if (path === "/api/mcp/servers") return route.fulfill({ json: [] });
    if (path === "/api/ingestion/drafts") return route.fulfill({ json: [] });
    if (path === "/api/ingestion/jobs") return route.fulfill({ json: [] });
    if (path === "/api/datasources") return route.fulfill({ json: [] });
    if (path === "/api/sessions") return route.fulfill({ json: [] });
    if (path === "/api/reports") return route.fulfill({ json: [] });
    if (path === "/api/admin/overview") {
      return route.fulfill({
        json: {
          total_users: 2,
          active_users: 2,
          admin_count: 1,
          total_kbs: 1,
          public_kbs: 1,
          private_kbs: 0,
          total_sessions: 3,
          total_saved_reports: 1,
          total_mcp_servers: 0,
          public_mcp_servers: 0,
        },
      });
    }
    if (path === "/api/admin/users") return route.fulfill({ json: [] });
    if (path === "/api/admin/departments") return route.fulfill({ json: [] });
    if (path === "/api/admin/policies") return route.fulfill({ json: [] });
    if (path === "/api/admin/audit-logs") {
      return route.fulfill({
        json: {
          stats: {
            total_queries: 0,
            today_queries: 0,
            error_count: 0,
            avg_elapsed_ms: 0,
            success_rate: 100,
          },
          items: [],
        },
      });
    }
    if (path === "/api/admin/admin-audit-logs") {
      return route.fulfill({ json: { total: 0, items: [] } });
    }
    if (path === "/api/admin/observability") {
      return route.fulfill({
        json: {
          summary: {
            days: 7,
            today_tokens: 0,
            today_cost_cny: 0,
            period_tokens: 0,
            period_cost_cny: 0,
            today_queries: 0,
            period_queries: 0,
            p50_ms: 0,
            p95_ms: 0,
            error_rate: 0,
            default_daily_token_quota: 0,
            slow_sql_threshold_ms: 2000,
            metrics_protected: false,
          },
          daily_trend: [],
          top_users: [],
          top_kbs: [],
          runtime: {
            uptime_seconds: 12,
            active_chat_streams: 0,
            http_total_requests: 5,
            http_5xx_count: 0,
            http_p50_ms: 10,
            http_p95_ms: 20,
            sql_total_executions: 0,
            sql_p50_ms: 0,
            sql_p95_ms: 0,
            slow_sql_count: 0,
            llm_total_calls: 0,
            llm_error_count: 0,
            llm_error_breakdown: {},
            llm_total_tokens: 0,
            llm_total_cost_cny: 0,
            quota_rejections: 0,
          },
        },
      });
    }
    if (path === "/api/admin/traces") {
      return route.fulfill({
        json: {
          otel_enabled: true,
          otlp_configured: false,
          service_name: "metric-pilot",
          traces: [
            {
              trace_id: "0123456789abcdef0123456789abcdef",
              root_name: "chat.stream",
              started_at: new Date().toISOString(),
              total_duration_ms: 420.5,
              status: "ok",
              span_count: 3,
              user: "admin",
              kb_id: "retail_demo",
              mode: "auto",
              query_preview: "预测未来3个月GMV",
              spans: [
                {
                  span_id: "1111111111111111",
                  parent_span_id: "",
                  name: "chat.stream",
                  agent: "api",
                  start_offset_ms: 0,
                  duration_ms: 420.5,
                  status: "ok",
                  attributes: { "mp.agent": "api" },
                },
                {
                  span_id: "2222222222222222",
                  parent_span_id: "1111111111111111",
                  name: "agent.supervisor",
                  agent: "supervisor",
                  start_offset_ms: 5,
                  duration_ms: 120,
                  status: "ok",
                  attributes: { "mp.agent": "supervisor" },
                },
                {
                  span_id: "3333333333333333",
                  parent_span_id: "1111111111111111",
                  name: "agent.python_sandbox",
                  agent: "python_sandbox",
                  start_offset_ms: 130,
                  duration_ms: 280,
                  status: "ok",
                  attributes: { "mp.agent": "python_sandbox" },
                },
              ],
            },
          ],
        },
      });
    }
    if (path === "/api/admin/llm-configs") {
      return route.fulfill({
        json: {
          effective: {
            strong: {
              source: "env",
              name: "环境变量默认（LLM_MODEL）",
              model_name: "deepseek-v4-pro",
              base_url: "https://api.deepseek.com",
            },
            fast: {
              source: "env",
              name: "环境变量默认（LLM_FAST_MODEL）",
              model_name: "deepseek-chat",
              base_url: "https://api.deepseek.com",
            },
          },
          items: [],
        },
      });
    }
    if (path === "/api/feedback") {
      return route.fulfill({
        json: {
          stats: { pending_count: 0, up_count: 0, down_count: 0, golden_count: 0 },
          items: [],
        },
      });
    }
    if (path === "/api/feedback/golden") {
      return route.fulfill({ json: [] });
    }
    if (path === "/api/chat" && method === "POST") {
      const events = [
        { type: "agent_step", agent: "synthesizer", step: "汇总结论", status: "running" },
        {
          type: "sql",
          sql: "SELECT channel_name, SUM(gmv) AS gmv FROM fact_orders JOIN dim_channels ON fact_orders.channel_id = dim_channels.channel_id GROUP BY channel_name",
        },
        {
          type: "result",
          columns: ["channel_name", "gmv"],
          rows: [
            { channel_name: "天猫旗舰店", gmv: 120000 },
            { channel_name: "抖音直播间", gmv: 85000 },
          ],
          row_count: 2,
          truncated: false,
        },
        {
          type: "chart",
          chart_type: "bar",
          title: "各渠道 GMV 对比",
          option: {
            xAxis: { type: "category", data: ["天猫旗舰店", "抖音直播间"] },
            yAxis: { type: "value" },
            series: [{ type: "bar", name: "gmv", data: [120000, 85000] }],
          },
        },
        { type: "answer_delta", delta: "## 核心结论\n\n" },
        { type: "answer_delta", delta: "- **天猫旗舰店**：120,000\n" },
        { type: "answer_delta", delta: "- **抖音直播间**：85,000" },
        {
          type: "answer",
          message: "## 核心结论\n\n- **天猫旗舰店**：120,000\n- **抖音直播间**：85,000",
          follow_up_suggestions: [],
        },
        {
          type: "done",
          session_id: "sess_e2e_1",
          elapsed_ms: 1200,
          usage: {
            prompt_tokens: 100,
            completion_tokens: 50,
            total_tokens: 150,
            llm_calls: 1,
            estimated_cost_cny: 0.001,
          },
          lineage: {
            kb_name: "全渠道零售经营数据",
            dialect: "postgres",
            tables: ["fact_orders", "dim_channels"],
            sql_count: 1,
            rls_applied: true,
            masking_applied: false,
          },
        },
      ];
      const sseBody = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: sseBody,
      });
    }
    return route.fulfill({ json: {} });
  });
}

test.describe("MetricPilot E2E smoke tests", () => {
  test("login, stream Markdown + ECharts + lineage bar + copy button", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await installApiMocks(page);

    await page.goto("/");
    await page.getByPlaceholder("例如：zhangsan 或 admin").fill("admin");
    await page.getByPlaceholder("至少 6 位字符").fill("admin123456");
    await page.getByRole("button", { name: "立即登录" }).click();

    await expect(page.getByText("全渠道零售经营数据", { exact: true }).last()).toBeVisible();

    const input = page.locator("textarea").first();
    await input.fill("各渠道 GMV 对比");
    await input.press("Enter");

    await expect(page.locator("h2", { hasText: "核心结论" })).toBeVisible();
    await expect(page.locator("li", { hasText: "天猫旗舰店" })).toBeVisible();
    await expect(page.getByText("口径来源")).toBeVisible();
    await expect(page.getByText("RLS 行级过滤生效")).toBeVisible();
    await expect(page.getByRole("button", { name: "复制 Markdown" })).toBeVisible();
    await expect(page.locator("canvas").first()).toBeVisible();
    expect(errors).toEqual([]);
  });

  test("open Admin Console and traverse all 8 tabs with zero runtime errors", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await installApiMocks(page);

    await page.addInitScript(() => {
      window.localStorage.setItem("metricpilot.auth_token", "mock-jwt-token");
    });
    await page.goto("/");
    await page.getByRole("button", { name: "后台" }).click();
    await expect(page.getByText("管理后台")).toBeVisible();

    const tabs = [
      "用户管理",
      "知识库权限",
      "MCP 工具",
      "审计日志",
      "纠偏与案例",
      "成本与监控",
      "部门与安全",
      "模型配置",
    ];
    for (const label of tabs) {
      await page.getByRole("button", { name: new RegExp(label) }).first().click();
      await page.waitForTimeout(150);
      if (label === "成本与监控") {
        await page.getByRole("button", { name: "链路追踪 (OTel)" }).click();
        await expect(page.getByText("agent.python_sandbox").first()).toBeVisible();
      }
    }
    await expect(page.getByText("deepseek-v4-pro")).toBeVisible();
    expect(errors).toEqual([]);
  });

  test("open Data Hub and render interactive SVG ER diagram", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await installApiMocks(page);

    await page.addInitScript(() => {
      window.localStorage.setItem("metricpilot.auth_token", "mock-jwt-token");
    });
    await page.goto("/");
    await page.getByRole("button", { name: /数据中心/ }).click();
    await page.getByRole("button", { name: "编辑表与指标" }).click();
    await page.getByRole("button", { name: "表关系图 (ER)" }).click();

    await expect(page.locator("svg").filter({ hasText: "fact_orders" }).first()).toBeVisible();
    await expect(page.getByText("fact_orders.channel_id = dim_channels.channel_id").first()).toBeVisible();
    expect(errors).toEqual([]);
  });
});
