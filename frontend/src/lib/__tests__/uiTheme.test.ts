import { describe, expect, it } from "vitest";
import { loadUiTheme } from "../uiTheme";

describe("uiTheme", () => {
  it("falls back cleanly to light theme when window/localStorage is unavailable", () => {
    expect(loadUiTheme()).toBe("light");
  });
});
