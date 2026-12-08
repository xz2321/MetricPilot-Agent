const numberFmt = new Intl.NumberFormat("zh-CN", {
  maximumFractionDigits: 2,
});

export function isNumericValue(val: unknown): boolean {
  if (typeof val === "number") return Number.isFinite(val);
  if (typeof val === "string" && val.trim() !== "") {
    return /^-?\d+(\.\d+)?$/.test(val.trim());
  }
  return false;
}

export function formatCellValue(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "number") return numberFmt.format(val);
  if (typeof val === "string" && /^-?\d+(\.\d+)?$/.test(val.trim())) {
    const parsed = Number(val.trim());
    if (Number.isFinite(parsed) && val.trim().length <= 15) {
      return numberFmt.format(parsed);
    }
  }
  return String(val);
}

export function exportRowsToCsv(
  columns: string[],
  rows: Array<Record<string, unknown>>,
  filename = "metricpilot-export.csv"
): void {
  const escapeCell = (v: unknown) => {
    const str = v === null || v === undefined ? "" : String(v);
    if (/[",\n\r]/.test(str)) {
      return `"${str.replaceAll('"', '""')}"`;
    }
    return str;
  };
  const header = columns.map(escapeCell).join(",");
  const body = rows
    .map((row) => columns.map((col) => escapeCell(row[col])).join(","))
    .join("\n");
  const blob = new Blob(["\ufeff" + header + "\n" + body], {
    type: "text/csv;charset=utf-8;",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
