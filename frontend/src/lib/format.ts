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

function escapeHtml(value: unknown): string {
  const str = value === null || value === undefined ? "" : String(value);
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function buildExcelTableHtml(
  columns: string[],
  rows: Array<Record<string, unknown>>,
  headerLabels?: Record<string, string>
): string {
  const thead = columns
    .map(
      (col) =>
        `<th style="background:#f1f5f9;font-weight:600;border:1px solid #cbd5e1;padding:6px 10px;">${escapeHtml(
          headerLabels?.[col] || col
        )}</th>`
    )
    .join("");
  const tbody = rows
    .map((row) => {
      const cells = columns
        .map((col) => {
          const raw = row[col];
          const isNum = isNumericValue(raw);
          const style = isNum
            ? "border:1px solid #e2e8f0;padding:5px 10px;text-align:right;mso-number-format:'General';"
            : "border:1px solid #e2e8f0;padding:5px 10px;mso-number-format:'\\@';";
          return `<td style="${style}">${escapeHtml(raw)}</td>`;
        })
        .join("");
      return `<tr>${cells}</tr>`;
    })
    .join("");
  return (
    '<!DOCTYPE html><html><head><meta charset="utf-8" /></head><body>' +
    `<table border="1" cellspacing="0" cellpadding="0"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table>` +
    "</body></html>"
  );
}

export function exportRowsToExcel(
  columns: string[],
  rows: Array<Record<string, unknown>>,
  filename = "metricpilot-export.xls",
  headerLabels?: Record<string, string>
): void {
  const html = buildExcelTableHtml(columns, rows, headerLabels);
  const blob = new Blob(["\ufeff" + html], {
    type: "application/vnd.ms-excel;charset=utf-8;",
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
