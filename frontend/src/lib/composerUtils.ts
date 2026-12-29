import type { KnowledgeBaseCatalog } from "../types/api";

export type MentionKind = "metric" | "table" | "column";

export interface MentionCandidate {
  kind: MentionKind;
  id: string;
  label: string;
  subLabel?: string;
  insertText: string;
  searchText: string;
}

export interface MentionTrigger {
  trigger: "@" | "#";
  query: string;
  startIndex: number;
  endIndex: number;
}

export function buildMentionCandidates(
  catalog: KnowledgeBaseCatalog | null
): MentionCandidate[] {
  if (!catalog) return [];
  const candidates: MentionCandidate[] = [];
  const seenCols = new Set<string>();

  for (const metric of catalog.metrics || []) {
    const label = metric.name.trim();
    if (!label) continue;
    const aliases = (metric.aliases || []).filter(Boolean);
    const desc = metric.description?.trim() || "";
    candidates.push({
      kind: "metric",
      id: `metric:${metric.id || label}`,
      label,
      subLabel: desc || (aliases.length ? `别名：${aliases.join("、")}` : undefined),
      insertText: label,
      searchText: [label, ...aliases, desc].join(" ").toLowerCase(),
    });
  }

  for (const table of catalog.tables || []) {
    const label = table.name.trim();
    if (!label) continue;
    const desc = table.description?.trim() || "";
    candidates.push({
      kind: "table",
      id: `table:${table.id || label}`,
      label,
      subLabel: desc || (table.role ? `${table.role} 表` : undefined),
      insertText: label,
      searchText: [label, desc, table.role || ""].join(" ").toLowerCase(),
    });

    for (const col of table.columns || []) {
      const colName = col.name.trim();
      if (!colName) continue;
      const key = colName.toLowerCase();
      if (seenCols.has(key)) continue;
      seenCols.add(key);
      const colDesc = col.description?.trim() || "";
      const colAliases = (col.aliases || []).filter(Boolean);
      candidates.push({
        kind: "column",
        id: `column:${table.name}.${colName}`,
        label: colName,
        subLabel: colDesc ? `${colDesc} · ${table.name}` : table.name,
        insertText: colDesc || colName,
        searchText: [colName, colDesc, ...colAliases, table.name]
          .join(" ")
          .toLowerCase(),
      });
    }
  }

  return candidates;
}

const BOUNDARY_CHAR_RE = /[\s,.;:!?()[\]{}<>'"，。；：！？（）【】、]/;

export function detectMentionTrigger(
  text: string,
  cursorPos: number
): MentionTrigger | null {
  const safeCursor = Math.max(0, Math.min(cursorPos, text.length));
  const before = text.slice(0, safeCursor);

  let triggerIdx = -1;
  let triggerChar: "@" | "#" | null = null;

  for (let i = before.length - 1; i >= 0; i -= 1) {
    const ch = before[i];
    if (ch === "@" || ch === "#") {
      if (i === 0 || BOUNDARY_CHAR_RE.test(before[i - 1])) {
        triggerIdx = i;
        triggerChar = ch;
      }
      break;
    }
    if (/\s/.test(ch)) {
      break;
    }
  }

  if (triggerIdx < 0 || !triggerChar) return null;

  const query = before.slice(triggerIdx + 1);
  return {
    trigger: triggerChar,
    query,
    startIndex: triggerIdx,
    endIndex: safeCursor,
  };
}

export function filterMentionCandidates(
  candidates: MentionCandidate[],
  trigger: "@" | "#",
  query: string,
  limit = 8
): MentionCandidate[] {
  const q = query.trim().toLowerCase();
  const priority: Record<MentionKind, number> =
    trigger === "#"
      ? { table: 0, column: 1, metric: 2 }
      : { metric: 0, table: 1, column: 2 };

  const matched = q
    ? candidates.filter((c) => c.searchText.includes(q))
    : candidates.filter((c) => (trigger === "#" ? c.kind !== "metric" : true));

  const pool = matched.length > 0 || q ? matched : candidates;

  return [...pool]
    .sort((a, b) => {
      const pDiff = priority[a.kind] - priority[b.kind];
      if (pDiff !== 0) return pDiff;
      if (q) {
        const aExact = a.label.toLowerCase().startsWith(q) ? 0 : 1;
        const bExact = b.label.toLowerCase().startsWith(q) ? 0 : 1;
        if (aExact !== bExact) return aExact - bExact;
      }
      return a.label.localeCompare(b.label, "zh-CN");
    })
    .slice(0, limit);
}

export function applyMentionSelection(
  text: string,
  startIndex: number,
  endIndex: number,
  insertText: string
): { nextText: string; nextCursor: number } {
  const safeStart = Math.max(0, Math.min(startIndex, text.length));
  const safeEnd = Math.max(safeStart, Math.min(endIndex, text.length));
  const insertion = `${insertText} `;
  const nextText = `${text.slice(0, safeStart)}${insertion}${text.slice(safeEnd)}`;
  return {
    nextText,
    nextCursor: safeStart + insertion.length,
  };
}
