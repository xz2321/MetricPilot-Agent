import { useMemo, useState } from "react";
import { KeyRound, Link2, Table2 } from "lucide-react";
import type { SuggestedJoin, TableProfile } from "../../types/api";

interface SchemaErDiagramProps {
  tables: TableProfile[];
  joins: SuggestedJoin[];
}

interface TableNodePos {
  table: TableProfile;
  x: number;
  y: number;
  width: number;
  height: number;
  colYs: Record<string, number>;
}

const NODE_WIDTH = 270;
const HEADER_HEIGHT = 38;
const ROW_HEIGHT = 24;
const PADDING_BOTTOM = 10;
const COL_GAP = 160;
const ROW_GAP = 28;
const PAD_X = 32;
const PAD_Y = 28;

function parseColumnRef(ref: string): { table: string; column: string } {
  const parts = ref.split(".");
  if (parts.length >= 2) {
    return {
      table: parts[parts.length - 2].trim(),
      column: parts[parts.length - 1].trim(),
    };
  }
  return { table: "", column: ref.trim() };
}

function roleBadge(role: string): { label: string; color: string; bg: string } {
  if (role === "pk") return { label: "PK", color: "#92400e", bg: "#fef3c7" };
  if (role === "fk") return { label: "FK", color: "#3730a3", bg: "#e0e7ff" };
  if (role === "time") return { label: "时间", color: "#075985", bg: "#e0f2fe" };
  if (role === "measure") return { label: "指标", color: "#065f46", bg: "#d1fae5" };
  return { label: "维度", color: "#475569", bg: "#f1f5f9" };
}

export function SchemaErDiagram({ tables, joins }: SchemaErDiagramProps) {
  const [hoveredJoinIdx, setHoveredJoinIdx] = useState<number | null>(null);
  const [hoveredTable, setHoveredTable] = useState<string | null>(null);

  const layout = useMemo(() => {
    const facts = tables.filter((t) => t.role === "fact");
    const dims = tables.filter((t) => t.role !== "fact");
    let leftCol: TableProfile[];
    let rightCol: TableProfile[];
    if (facts.length > 0 && dims.length > 0) {
      leftCol = facts;
      rightCol = dims;
    } else {
      const mid = Math.ceil(tables.length / 2);
      leftCol = tables.slice(0, mid);
      rightCol = tables.slice(mid);
    }

    const posMap: Record<string, TableNodePos> = {};
    const placeColumn = (colTables: TableProfile[], x: number) => {
      let y = PAD_Y;
      for (const tbl of colTables) {
        const visibleCols = tbl.columns.slice(0, 14);
        const overflow = tbl.columns.length > 14 ? 1 : 0;
        const height = HEADER_HEIGHT + (visibleCols.length + overflow) * ROW_HEIGHT + PADDING_BOTTOM;
        const colYs: Record<string, number> = {};
        visibleCols.forEach((c, idx) => {
          colYs[c.name.toLowerCase()] = y + HEADER_HEIGHT + idx * ROW_HEIGHT + ROW_HEIGHT / 2;
        });
        posMap[tbl.name.toLowerCase()] = { table: tbl, x, y, width: NODE_WIDTH, height, colYs };
        y += height + ROW_GAP;
      }
      return y;
    };

    const leftH = placeColumn(leftCol, PAD_X);
    const rightH = placeColumn(rightCol, PAD_X + NODE_WIDTH + COL_GAP);
    const width =
      rightCol.length > 0
        ? PAD_X * 2 + NODE_WIDTH * 2 + COL_GAP
        : PAD_X * 2 + NODE_WIDTH;
    const height = Math.max(leftH, rightH, 260) + PAD_Y;

    const edges = joins
      .map((j, idx) => {
        const from = parseColumnRef(j.from_column);
        const to = parseColumnRef(j.to_column);
        const srcNode = posMap[from.table.toLowerCase()];
        const dstNode = posMap[to.table.toLowerCase()];
        if (!srcNode || !dstNode || srcNode === dstNode) return null;
        const y1 =
          srcNode.colYs[from.column.toLowerCase()] ?? srcNode.y + HEADER_HEIGHT / 2;
        const y2 =
          dstNode.colYs[to.column.toLowerCase()] ?? dstNode.y + HEADER_HEIGHT / 2;
        const srcIsLeft = srcNode.x < dstNode.x;
        const x1 = srcIsLeft ? srcNode.x + srcNode.width : srcNode.x;
        const x2 = srcIsLeft ? dstNode.x : dstNode.x + dstNode.width;
        const dx = Math.max(48, Math.abs(x2 - x1) * 0.5);
        const c1x = srcIsLeft ? x1 + dx : x1 - dx;
        const c2x = srcIsLeft ? x2 - dx : x2 + dx;
        const midX = (x1 + x2) / 2;
        const midY = (y1 + y2) / 2;
        const d =
          srcNode.x === dstNode.x
            ? `M ${srcNode.x + srcNode.width} ${y1} C ${srcNode.x + srcNode.width + 64} ${y1}, ${dstNode.x + dstNode.width + 64} ${y2}, ${dstNode.x + dstNode.width} ${y2}`
            : `M ${x1} ${y1} C ${c1x} ${y1}, ${c2x} ${y2}, ${x2} ${y2}`;
        const labelX = srcNode.x === dstNode.x ? srcNode.x + srcNode.width + 48 : midX;
        return {
          idx,
          join: j,
          fromTable: from.table.toLowerCase(),
          toTable: to.table.toLowerCase(),
          path: d,
          x1: srcNode.x === dstNode.x ? srcNode.x + srcNode.width : x1,
          y1,
          x2: srcNode.x === dstNode.x ? dstNode.x + dstNode.width : x2,
          y2,
          labelX,
          labelY: midY,
          shortLabel: `${from.column} = ${to.column}`,
        };
      })
      .filter((e): e is NonNullable<typeof e> => e !== null);

    return { nodes: Object.values(posMap), edges, width, height };
  }, [tables, joins]);

  if (tables.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 py-10 text-center text-xs text-slate-400">
        当前没有可展示的数据表
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
        <div className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-sm bg-indigo-600" />
            事实表 ({tables.filter((t) => t.role === "fact").length})
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-sm bg-emerald-600" />
            维度表 ({tables.filter((t) => t.role !== "fact").length})
          </span>
          <span className="inline-flex items-center gap-1">
            <Link2 className="h-3 w-3 text-indigo-500" />
            外键关联 ({layout.edges.length})
          </span>
        </div>
        <span className="text-slate-400">悬停表或连线可高亮关联关系</span>
      </div>

      <div className="overflow-auto rounded-xl border border-slate-200 bg-slate-50/70 p-2">
        <svg
          width={Math.max(layout.width, 640)}
          height={layout.height}
          viewBox={`0 0 ${Math.max(layout.width, 640)} ${layout.height}`}
          className="mx-auto block select-none"
        >
          <defs>
            <marker
              id="er-dot"
              viewBox="0 0 8 8"
              refX="4"
              refY="4"
              markerWidth="6"
              markerHeight="6"
            >
              <circle cx="4" cy="4" r="3" fill="#6366f1" />
            </marker>
            <marker
              id="er-dot-active"
              viewBox="0 0 8 8"
              refX="4"
              refY="4"
              markerWidth="7"
              markerHeight="7"
            >
              <circle cx="4" cy="4" r="3.2" fill="#4f46e5" />
            </marker>
          </defs>

          {layout.edges.map((edge) => {
            const active =
              hoveredJoinIdx === edge.idx ||
              hoveredTable === edge.fromTable ||
              hoveredTable === edge.toTable;
            const dimmed =
              (hoveredJoinIdx !== null && hoveredJoinIdx !== edge.idx) ||
              (hoveredTable !== null && !active);
            return (
              <g
                key={`${edge.join.from_column}-${edge.join.to_column}-${edge.idx}`}
                onMouseEnter={() => setHoveredJoinIdx(edge.idx)}
                onMouseLeave={() => setHoveredJoinIdx(null)}
                className="cursor-pointer"
                style={{ opacity: dimmed ? 0.25 : 1, transition: "opacity 150ms" }}
              >
                <path
                  d={edge.path}
                  fill="none"
                  stroke={active ? "#4f46e5" : "#94a3b8"}
                  strokeWidth={active ? 2.5 : 1.6}
                  strokeDasharray={active ? undefined : "4 3"}
                  markerStart={active ? "url(#er-dot-active)" : "url(#er-dot)"}
                  markerEnd={active ? "url(#er-dot-active)" : "url(#er-dot)"}
                />
                <g transform={`translate(${edge.labelX}, ${edge.labelY})`}>
                  <rect
                    x={-58}
                    y={-10}
                    width={116}
                    height={20}
                    rx={10}
                    fill={active ? "#4f46e5" : "#ffffff"}
                    stroke={active ? "#4338ca" : "#cbd5e1"}
                    strokeWidth={1}
                  />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize={9.5}
                    fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                    fill={active ? "#ffffff" : "#475569"}
                  >
                    {edge.shortLabel.length > 20
                      ? `${edge.shortLabel.slice(0, 19)}…`
                      : edge.shortLabel}
                  </text>
                </g>
              </g>
            );
          })}

          {layout.nodes.map((node) => {
            const isFact = node.table.role === "fact";
            const tKey = node.table.name.toLowerCase();
            const isHovered = hoveredTable === tKey;
            const visibleCols = node.table.columns.slice(0, 14);
            const extraCount = node.table.columns.length - visibleCols.length;
            return (
              <g
                key={node.table.name}
                onMouseEnter={() => setHoveredTable(tKey)}
                onMouseLeave={() => setHoveredTable(null)}
                className="cursor-pointer"
              >
                <rect
                  x={node.x}
                  y={node.y}
                  width={node.width}
                  height={node.height}
                  rx={10}
                  fill="#ffffff"
                  stroke={isHovered ? (isFact ? "#4f46e5" : "#059669") : "#cbd5e1"}
                  strokeWidth={isHovered ? 2 : 1.2}
                />
                <path
                  d={`M ${node.x + 10} ${node.y} H ${node.x + node.width - 10} A 10 10 0 0 1 ${node.x + node.width} ${node.y + 10} V ${node.y + HEADER_HEIGHT} H ${node.x} V ${node.y + 10} A 10 10 0 0 1 ${node.x + 10} ${node.y} Z`}
                  fill={isFact ? "#4f46e5" : "#059669"}
                />
                <foreignObject
                  x={node.x + 10}
                  y={node.y + 6}
                  width={node.width - 20}
                  height={HEADER_HEIGHT - 12}
                >
                  <div className="flex items-center justify-between gap-1 text-white">
                    <span className="flex items-center gap-1 truncate text-[12px] font-semibold">
                      <Table2 className="h-3.5 w-3.5 shrink-0 opacity-90" />
                      <span className="truncate font-mono">{node.table.name}</span>
                    </span>
                    <span className="shrink-0 rounded bg-white/20 px-1.5 py-0.5 text-[9.5px] font-medium">
                      {isFact ? "事实" : "维度"} · {node.table.row_count.toLocaleString()}
                    </span>
                  </div>
                </foreignObject>
                {visibleCols.map((col, idx) => {
                  const rowY = node.y + HEADER_HEIGHT + idx * ROW_HEIGHT;
                  const badge = roleBadge(col.role);
                  return (
                    <g key={col.name}>
                      {idx > 0 && (
                        <line
                          x1={node.x + 8}
                          y1={rowY}
                          x2={node.x + node.width - 8}
                          y2={rowY}
                          stroke="#f1f5f9"
                          strokeWidth={1}
                        />
                      )}
                      <rect
                        x={node.x + 10}
                        y={rowY + 5}
                        width={28}
                        height={14}
                        rx={4}
                        fill={badge.bg}
                      />
                      <text
                        x={node.x + 24}
                        y={rowY + 12}
                        textAnchor="middle"
                        dominantBaseline="central"
                        fontSize={8.5}
                        fontWeight={600}
                        fill={badge.color}
                      >
                        {badge.label}
                      </text>
                      <text
                        x={node.x + 44}
                        y={rowY + 12}
                        dominantBaseline="central"
                        fontSize={10.5}
                        fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                        fill="#1e293b"
                      >
                        {col.name.length > 20 ? `${col.name.slice(0, 19)}…` : col.name}
                      </text>
                      <text
                        x={node.x + node.width - 10}
                        y={rowY + 12}
                        textAnchor="end"
                        dominantBaseline="central"
                        fontSize={9}
                        fill="#94a3b8"
                      >
                        {(col.data_type || "").slice(0, 10)}
                      </text>
                    </g>
                  );
                })}
                {extraCount > 0 && (
                  <text
                    x={node.x + node.width / 2}
                    y={node.y + HEADER_HEIGHT + visibleCols.length * ROW_HEIGHT + 12}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize={9.5}
                    fill="#94a3b8"
                  >
                    其余 {extraCount} 个字段已折叠
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      {layout.edges.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {layout.edges.map((e) => (
            <button
              key={`pill-${e.idx}`}
              type="button"
              onMouseEnter={() => setHoveredJoinIdx(e.idx)}
              onMouseLeave={() => setHoveredJoinIdx(null)}
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] transition ${
                hoveredJoinIdx === e.idx
                  ? "border-indigo-400 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-white text-slate-600"
              }`}
              title={e.join.reason || ""}
            >
              <KeyRound className="h-2.5 w-2.5 text-amber-500" />
              {e.join.from_column} = {e.join.to_column}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
