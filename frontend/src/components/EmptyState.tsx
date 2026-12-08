import { BarChart3, Compass, HelpCircle, Search } from "lucide-react";
import type { KnowledgeBaseSummary } from "../types/api";

interface EmptyStateProps {
  activeKb: KnowledgeBaseSummary | undefined;
  onSelectPrompt: (prompt: string) => void;
}

const STARTER_PROMPTS = [
  {
    icon: BarChart3,
    tag: "趋势与绘图",
    title: "2025年各月成交总额与订单数趋势",
    prompt: "按月查看2025年成交总额(GMV)和订单数的销售趋势",
  },
  {
    icon: Search,
    tag: "异动归因",
    title: "定位3月业绩下滑的核心原因",
    prompt: "为什么2025年3月成交总额出现明显下滑？请按渠道和品类拆解原因",
  },
  {
    icon: Compass,
    tag: "渠道对比",
    title: "各销售渠道 GMV 与毛利率表现",
    prompt: "2025年各销售渠道的成交总额、净销售额和毛利率分别是多少？",
  },
  {
    icon: HelpCircle,
    tag: "交互追问",
    title: "体验模糊提问下的 HITL 澄清",
    prompt: "帮我分析一下数据",
  },
];

export function EmptyState({ activeKb, onSelectPrompt }: EmptyStateProps) {
  return (
    <div className="mx-auto flex max-w-3xl flex-col items-center justify-center px-4 py-12 text-center">
      <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
        {activeKb ? `${activeKb.name} · ${activeKb.table_count} 张表` : "Multi-Agent ChatBI"}
      </span>
      <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
        用自然语言探索你的业务指标
      </h1>
      <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-500">
        支持快速取数、多维异常归因、交互式澄清追问、确定性 ECharts 绘图，以及 Excel/CSV 与外部 MySQL/PostgreSQL 数据接入。
      </p>

      <div className="mt-8 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-2">
        {STARTER_PROMPTS.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.title}
              type="button"
              onClick={() => onSelectPrompt(item.prompt)}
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
                {item.prompt}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
