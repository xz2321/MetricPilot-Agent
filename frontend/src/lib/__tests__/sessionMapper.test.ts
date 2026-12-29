import { describe, expect, it } from "vitest";
import { mapSessionDetailToMessages } from "../sessionMapper";
import type { SessionDetail } from "../../types/api";

describe("mapSessionDetailToMessages", () => {
  it("suppresses duplicate notice/error content and resolves clarification selection", () => {
    const detail: SessionDetail = {
      id: "s1",
      title: "测试会话",
      knowledge_base_id: "retail_demo",
      created_at: "2026-12-29T00:00:00Z",
      updated_at: "2026-12-29T00:01:00Z",
      messages: [
        {
          id: "m1",
          role: "assistant",
          content: "请问您想看哪个口径？",
          payload: {
            clarification: {
              question: "请问您想看哪个口径？",
              options: ["GMV", "净销售额"],
              session_id: "s1",
            },
          },
          created_at: "2026-12-29T00:00:01Z",
        },
        {
          id: "m2",
          role: "user",
          content: "GMV",
          payload: {},
          created_at: "2026-12-29T00:00:05Z",
        },
        {
          id: "m3",
          role: "assistant",
          content: "暂无数据",
          payload: {
            notice: "暂无数据",
            sqls: ["SELECT 1"],
            elapsed_ms: 1200,
          },
          created_at: "2026-12-29T00:00:10Z",
        },
      ],
    };

    const mapped = mapSessionDetailToMessages(detail, "s1");
    expect(mapped[0].content).toBe("");
    expect(mapped[0].clarification?.resolvedValue).toBe("GMV");
    expect(mapped[2].content).toBe("");
    expect(mapped[2].notice).toBe("暂无数据");
    expect(mapped[2].sqls).toEqual([{ sql: "SELECT 1" }]);
    expect(mapped[2].elapsedMs).toBe(1200);
  });
});
