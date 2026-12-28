import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarkdownView } from "../MarkdownView";

describe("MarkdownView", () => {
  it("preserves single-tilde ranges without strikethrough", () => {
    const text =
      "重点对比 2025-07~08 与前后月份（物料品类维度为 05~06 与 09~10 均值，占比 5%~10%）。";
    const html = renderToStaticMarkup(createElement(MarkdownView, { content: text }));

    expect(html).not.toContain("<del>");
    expect(html).toContain("2025-07~08");
    expect(html).toContain("05~06");
    expect(html).toContain("09~10");
    expect(html).toContain("5%~10%");
  });

  it("still renders double-tilde GFM strikethrough", () => {
    const html = renderToStaticMarkup(
      createElement(MarkdownView, { content: "旧口径 ~~已废弃~~ 新口径" }),
    );

    expect(html).toContain("<del>已废弃</del>");
  });
});
