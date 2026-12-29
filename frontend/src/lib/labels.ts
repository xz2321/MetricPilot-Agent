const CJK_RE = /[\u4e00-\u9fff]/;

const EXACT_LABELS: Record<string, string> = {
  // Core metrics
  gmv: "成交总额",
  net_sales: "净销售额",
  gross_profit: "毛利额",
  gross_margin: "毛利率(%)",
  gross_margin_rate: "毛利率(%)",
  gross_margin_pct: "毛利率(%)",
  gross_margin_rate_pct: "毛利率(%)",
  margin_rate: "毛利率(%)",
  profit_margin: "毛利率(%)",
  refund_amount: "退款额",
  refund: "退款额",
  refund_rate: "退款率(%)",
  refund_rate_pct: "退款率(%)",
  refund_count: "退款单数",
  order_count: "订单数",
  orders: "订单数",
  total_orders: "订单总数",
  aov: "客单价",
  avg_order_value: "客单价",
  quantity: "销量",
  qty: "销量",
  units: "销量",
  revenue: "销售额",
  sales: "销售额",
  profit: "利润",
  cost: "成本",
  discount: "折扣额",
  discount_amount: "折扣额",
  discount_rate: "折扣率(%)",
  conversion_rate: "转化率(%)",
  repurchase_rate: "复购率(%)",
  customer_count: "客户数",
  user_count: "用户数",
  users: "用户数",
  sku_count: "商品数",
  share: "占比(%)",
  ratio: "占比(%)",
  pct: "占比(%)",
  mom: "环比",
  mom_pct: "环比(%)",
  mom_change: "环比变化",
  yoy: "同比",
  yoy_pct: "同比(%)",
  yoy_change: "同比变化",
  delta: "变化量",
  diff: "变化量",
  change: "变化量",
  cum_pct: "累计占比(%)",
  cumulative_pct: "累计占比(%)",
  rank: "排名",
  total: "合计",
  avg: "均值",
  on_time_rate: "准时率(%)",
  delivery_hours: "配送时长",
  avg_delivery_hours: "平均配送时长",
  delay_rate: "延迟率(%)",

  // Dimensions
  category: "商品品类",
  sub_category: "二级品类",
  subcategory: "二级品类",
  channel: "销售渠道",
  channel_name: "销售渠道",
  region: "大区",
  province: "省份",
  city: "城市",
  store: "门店",
  store_name: "门店",
  product: "商品",
  product_name: "商品名称",
  sku_name: "商品名称",
  sku_id: "商品编号",
  brand: "品牌",
  campaign: "营销活动",
  campaign_name: "营销活动",
  member_tier: "会员等级",
  customer_tier: "会员等级",
  tier: "会员等级",
  level: "等级",
  customer_id: "客户编号",
  order_id: "订单编号",
  status: "状态",
  order_status: "订单状态",
  payment_method: "支付方式",
  carrier: "快递公司",
  courier: "快递公司",
  express: "快递公司",
  warehouse: "仓库",
  date: "日期",
  order_date: "下单日期",
  month: "月份",
  order_month: "月份",
  ym: "年月",
  quarter: "季度",
  year: "年份",
  week: "周",
  day: "天",
  period: "周期",
  material_id: "物料编号",
  material_name: "物料名称",
  lead_time_days: "采购提前期(天)",
  safety_stock: "安全库存",
  unit_cost: "单位成本",
  supplier_id: "供应商编号",
  supplier_name: "供应商名称",
  warehouse_id: "仓库编号",
  warehouse_name: "仓库名称",
  defect_rate: "不良率(%)",
  on_time_delivery_rate: "准时交付率(%)",

  // System / statuses / intents
  file_upload: "文件导入",
  external_db: "外部数据库",
  external_postgres: "外部 PostgreSQL",
  external_mysql: "外部 MySQL",
  local_dw: "内置数仓",
  pending_review: "待审核",
  published: "已发布",
  failed: "失败",
  succeeded: "已完成",
  running: "执行中",
  queued: "排队中",
  data_query: "数据查询",
  data_analysis: "深度分析",
  report: "报表模式",
  autonomous: "自主体检",
  mcp_only: "外部工具",
  tool_only: "内置工具",
  chat: "常规对话",
  clarify: "需澄清",
  out_of_scope: "超出范围",

  // Built-in / MetricPilot MCP tools
  list_knowledge_bases: "查看知识库",
  query_data: "快速查数",
  analyze_question: "深度归因分析",
  get_current_time: "获取当前时间",
  resolve_relative_date_range: "解析相对日期",
};

const MONTH_TOKENS: Record<string, string> = {
  jan: "1月",
  feb: "2月",
  mar: "3月",
  apr: "4月",
  may: "5月",
  jun: "6月",
  jul: "7月",
  aug: "8月",
  sep: "9月",
  sept: "9月",
  oct: "10月",
  nov: "11月",
  dec: "12月",
};

const PREFIX_TOKENS: Record<string, string> = {
  prev: "上期",
  last: "上期",
  curr: "本期",
  cur: "本期",
  avg: "平均",
  total: "总",
  sum: "总",
  max: "最高",
  min: "最低",
};

const NOUN_TOKENS: Record<string, string> = {
  gmv: "成交额",
  sales: "销售额",
  net: "净",
  gross: "毛",
  profit: "利润",
  margin: "毛利",
  refund: "退款",
  order: "订单",
  orders: "订单",
  customer: "客户",
  user: "客户",
  product: "商品",
  sku: "商品",
  category: "品类",
  channel: "渠道",
  region: "大区",
  delivery: "配送",
  shipping: "配送",
  time: "时间",
  hours: "时长",
  days: "天数",
  delay: "延迟",
  late: "延迟",
  ontime: "准时",
  cost: "成本",
  price: "价格",
  qty: "销量",
  quantity: "销量",
  discount: "折扣",
};

const SUFFIX_TOKENS: Record<string, string> = {
  rate: "率",
  pct: "(%)",
  percent: "(%)",
  ratio: "占比",
  share: "占比",
  amount: "额",
  amt: "额",
  count: "数",
  cnt: "数",
  mom: "环比",
  yoy: "同比",
  change: "变化",
  diff: "变化",
  delta: "变化",
  growth: "增长",
};

function tokenizeIdentifier(raw: string): string[] {
  return raw
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .split(/[_\-\s]+/)
    .map((t) => t.trim().toLowerCase())
    .filter(Boolean);
}

function translateCompound(raw: string): string | null {
  const tokens = tokenizeIdentifier(raw);
  if (tokens.length < 2) return null;

  const timeParts: string[] = [];
  const prefixParts: string[] = [];
  const coreParts: string[] = [];
  const suffixParts: string[] = [];
  let recognized = 0;
  let hasCoreOrMetric = false;

  for (const tok of tokens) {
    if (tok in MONTH_TOKENS) {
      timeParts.push(MONTH_TOKENS[tok]);
      recognized += 1;
    } else if (/^m(1[0-2]|[1-9])$/.test(tok)) {
      timeParts.push(`${tok.slice(1)}月`);
      recognized += 1;
    } else if (/^q[1-4]$/.test(tok)) {
      timeParts.push(`Q${tok[1]}`);
      recognized += 1;
    } else if (tok in PREFIX_TOKENS) {
      prefixParts.push(PREFIX_TOKENS[tok]);
      recognized += 1;
    } else if (tok in NOUN_TOKENS) {
      coreParts.push(NOUN_TOKENS[tok]);
      recognized += 1;
      hasCoreOrMetric = true;
    } else if (tok in SUFFIX_TOKENS) {
      suffixParts.push(SUFFIX_TOKENS[tok]);
      recognized += 1;
      hasCoreOrMetric = true;
    }
  }

  if (!hasCoreOrMetric || recognized / tokens.length < 0.6) {
    return null;
  }

  return `${timeParts.join("")}${prefixParts.join("")}${coreParts.join("")}${suffixParts.join("")}`;
}

let dynamicLabels: Record<string, string> = {};

export function setDynamicColumnLabels(labels: Record<string, string>): void {
  const next: Record<string, string> = {};
  for (const [k, v] of Object.entries(labels || {})) {
    const key = String(k || "").trim().toLowerCase();
    const val = String(v || "").trim();
    if (key && val && CJK_RE.test(val)) {
      next[key] = val;
    }
  }
  dynamicLabels = next;
}

export function splitBilingualLabel(raw: string): { zh: string | null; raw: string } {
  const cleaned = String(raw ?? "").trim();
  if (!cleaned || CJK_RE.test(cleaned)) {
    return { zh: null, raw: cleaned };
  }
  const lower = cleaned.toLowerCase();
  const dynamic = dynamicLabels[lower];
  if (dynamic) {
    return { zh: dynamic, raw: cleaned };
  }
  const exact = EXACT_LABELS[lower];
  if (exact) {
    return { zh: exact, raw: cleaned };
  }
  const composed = translateCompound(cleaned);
  return { zh: composed, raw: cleaned };
}

export function formatBilingualLabel(raw: string): string {
  const cleaned = String(raw ?? "").trim();
  if (!cleaned) return "";
  if (cleaned.includes(" · ")) {
    const parts = cleaned
      .split(/\s*·\s*/)
      .map((part) => part.trim())
      .filter(Boolean);
    if (parts.length > 1) {
      return parts
        .map((part) => {
          const { zh, raw: partRaw } = splitBilingualLabel(part);
          return zh ? `${zh} (${partRaw})` : partRaw;
        })
        .join(" · ");
    }
  }
  const { zh, raw: singleRaw } = splitBilingualLabel(cleaned);
  return zh ? `${zh} (${singleRaw})` : singleRaw;
}
