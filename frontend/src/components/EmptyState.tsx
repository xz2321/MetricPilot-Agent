import { BarChart3, LayoutDashboard, Search, Sparkles } from "lucide-react";
import type { KnowledgeBaseSummary } from "../types/api";

interface EmptyStateProps {
  activeKb: KnowledgeBaseSummary | undefined;
  onSelectPrompt: (prompt: string, mode?: "auto" | "report" | "autonomous") => void;
}

interface StarterPrompt {
  icon: typeof LayoutDashboard;
  tag: string;
  title: string;
  prompt: string;
  mode?: "auto" | "report" | "autonomous";
}

const RETAIL_PROMPTS: StarterPrompt[] = [
  {
    icon: Sparkles,
    tag: "AI 自主体检 · 无需提问",
    title: "自主分析当前知识库，发现异动并给出诊断建议",
    prompt: "",
    mode: "autonomous",
  },
  {
    icon: LayoutDashboard,
    tag: "一句话报表",
    title: "一键生成 2025 全渠道经营复盘看板",
    prompt: "生成一份2025年全渠道零售年度经营复盘报表，涵盖核心KPI、月度趋势、渠道表现及品类结构",
    mode: "report",
  },
  {
    icon: Search,
    tag: "异动归因",
    title: "定位3月业绩下滑的核心原因",
    prompt: "为什么2025年3月成交总额出现明显下滑？请按渠道和品类拆解原因",
  },
  {
    icon: BarChart3,
    tag: "趋势与绘图",
    title: "2025年各月成交总额与订单数趋势",
    prompt: "按月查看2025年成交总额(GMV)和订单数的销售趋势",
  },
];

const ERP_PROMPTS: StarterPrompt[] = [
  {
    icon: Sparkles,
    tag: "AI 自主供应链诊断 · 无需提问",
    title: "自动扫描交付延迟、不良率与缺货风险",
    prompt: "",
    mode: "autonomous",
  },
  {
    icon: LayoutDashboard,
    tag: "一句话报表",
    title: "一键生成 2025 供应链 ERP 运营看板",
    prompt: "生成一份2025年供应链ERP运营复盘报表，涵盖采购总额、准时交付率、不良率、月度趋势及分仓货值",
    mode: "report",
  },
  {
    icon: Search,
    tag: "供应链异动归因",
    title: "拆解 7-8 月交付延期与不良率飙升原因",
    prompt: "为什么2025年7月和8月准时交付率明显下滑、质检不良率上升？请按供应商、物料品类和仓库拆解原因",
  },
  {
    icon: BarChart3,
    tag: "趋势与库存",
    title: "按月对比采购总额与准时交付率趋势",
    prompt: "按月统计2025年采购总额、准时交付率(OTD)与平均交付延迟天数趋势",
  },
];

const SAAS_PROMPTS: StarterPrompt[] = [
  {
    icon: Sparkles,
    tag: "AI 自主 SaaS 体检 · 无需提问",
    title: "自动扫描 MRR 增长、流失异动与工单风险",
    prompt: "",
    mode: "autonomous",
  },
  {
    icon: LayoutDashboard,
    tag: "一句话报表",
    title: "一键生成 2025 SaaS 订阅与留存看板",
    prompt: "生成一份2025年B2B SaaS订阅增长与留存复盘报表，涵盖MRR/ARR、扩容与流失趋势、行业分布及健康分",
    mode: "report",
  },
  {
    icon: Search,
    tag: "流失归因",
    title: "拆解 Q3 客户流失 MRR 飙升的根本原因",
    prompt: "为什么2025年8月和9月流失MRR明显上升？请结合行业、客户规模、售后工单类型与健康分拆解原因",
  },
  {
    icon: BarChart3,
    tag: "收入趋势",
    title: "按月查看 MRR 与扩容 / 流失金额趋势",
    prompt: "按月统计2025年MRR、扩展MRR和流失MRR的走势",
  },
];

const GENERIC_PROMPTS: StarterPrompt[] = [
  {
    icon: Sparkles,
    tag: "AI 自主体检 · 无需提问",
    title: "自主分析当前知识库，发现异动并给出诊断建议",
    prompt: "",
    mode: "autonomous",
  },
  {
    icon: LayoutDashboard,
    tag: "一句话报表",
    title: "一键生成当前知识库核心经营看板",
    prompt: "请基于当前知识库的核心业务指标，生成一份包含KPI、趋势图与结构拆解的综合复盘报表",
    mode: "report",
  },
  {
    icon: Search,
    tag: "异动诊断",
    title: "排查最近周期的关键指标波动与原因",
    prompt: "请分析最近几个周期核心指标是否出现明显异常波动，并按主要维度拆解原因",
  },
  {
    icon: BarChart3,
    tag: "趋势与分布",
    title: "查看核心指标月度趋势与 Top 分布",
    prompt: "请按月度展示核心指标的趋势变化，并列出表现最好的 Top 10 维度",
  },
];

function pickPrompts(kbId?: string): StarterPrompt[] {
  if (!kbId || kbId === "retail_demo") return RETAIL_PROMPTS;
  if (kbId === "supply_chain_erp") return ERP_PROMPTS;
  if (kbId === "saas_metrics_demo") return SAAS_PROMPTS;
  return GENERIC_PROMPTS;
}

export function EmptyState({ activeKb, onSelectPrompt }: EmptyStateProps) {
  const prompts = pickPrompts(activeKb?.id);
  return (
    <div className="mx-auto flex max-w-3xl flex-col items-center justify-center px-4 py-12 text-center">
      <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
        {activeKb ? `${activeKb.name} · ${activeKb.table_count} 张表` : "Multi-Agent ChatBI"}
      </span>
      <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
        人人都是数据分析师 · 一句话出数出报表
      </h1>
      <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-500">
        支持一句话多卡经营报表（KPI + 图表 + 归因 + Excel/Word/PPT/PDF 导出）、快速问数、交互澄清追问与 Excel/CSV/外部库自助接入。
      </p>

      <div className="mt-8 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-2">
        {prompts.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.title}
              type="button"
              onClick={() => onSelectPrompt(item.prompt, item.mode)}
              className="group rounded-xl border border-slate-200 bg-white p-4 shadow-sm transition hover:border-indigo-300 hover:shadow"
            >
              <div className="flex items-center gap-2 text-xs font-medium text-indigo-600">
                <Icon className="h-3.5 w-3.5" />
                {item.tag}
              </div>
              <div className="mt-1.5 text-sm font-medium text-slate-900 group-hover:text-indigo-700">
                {item.title}
              </div>
              <div className="mt-1 line-clamp-1 text-xs text-slate-400">
                {item.prompt || "自动全局摸底 → 异常扫描 → 假设下钻验证 → 输出 P0/P1 行动建议"}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
