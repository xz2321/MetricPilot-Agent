import { BarChart3, LayoutDashboard, Search, Sparkles } from "lucide-react";
import type { KnowledgeBaseSummary } from "../types/api";

interface EmptyStateProps {
  activeKb: KnowledgeBaseSummary | undefined;
  onSelectPrompt: (prompt: string, mode?: "auto" | "report" | "autonomous") => void;
}

const STARTER_PROMPTS: Array<{
  icon: typeof LayoutDashboard;
  tag: string;
  title: string;
  prompt: string;
  mode?: "auto" | "report" | "autonomous";
}> = [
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

export function EmptyState({ activeKb, onSelectPrompt }: EmptyStateProps) {
  return (
    <div className="mx-auto flex max-w-3xl flex-col items-center justify-center px-4 py-12 text-center">
      <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
        {activeKb ? `${activeKb.name} · ${activeKb.table_count} 张表` : "Multi-Agent ChatBI"}
      </span>
      <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
        人人都是数据分析师 · 一句话出数出报表
      </h1>
      <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-500">
        支持一句话多卡经营报表（KPI + 图表 + 归因 + Excel/PDF 导出）、快速问数、交互澄清追问与 Excel/CSV/外部库自助接入。
      </p>

      <div className="mt-8 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-2">
        {STARTER_PROMPTS.map((item) => {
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
