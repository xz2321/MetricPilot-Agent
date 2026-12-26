import { describe, expect, it } from "vitest";
import { getTokenRefreshDelayMs, parseJwtPayload } from "../auth";

function encodeBase64Url(str: string): string {
  const bytes = new TextEncoder().encode(str);
  let binary = "";
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function makeFakeJwt(payload: Record<string, unknown>): string {
  const header = encodeBase64Url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = encodeBase64Url(JSON.stringify(payload));
  return `${header}.${body}.signature`;
}

describe("auth JWT helpers", () => {
  it("parses valid JWT payload including UTF-8 Chinese display_name", () => {
    const token = makeFakeJwt({
      sub: "u_1",
      username: "admin",
      display_name: "数据分析师-张三",
      iat: 1_700_000_000,
      exp: 1_700_604_800,
    });
    const payload = parseJwtPayload(token);
    expect(payload).toEqual({
      sub: "u_1",
      username: "admin",
      display_name: "数据分析师-张三",
      iat: 1_700_000_000,
      exp: 1_700_604_800,
    });
  });

  it("returns null for malformed tokens or invalid base64", () => {
    expect(parseJwtPayload("")).toBeNull();
    expect(parseJwtPayload("not-a-jwt")).toBeNull();
    expect(parseJwtPayload("a.!!!invalid!!!.c")).toBeNull();
  });

  it("returns positive delay when far from expiry", () => {
    const nowSec = 1_700_000_000;
    const sevenDays = 7 * 24 * 3600;
    const token = makeFakeJwt({ iat: nowSec, exp: nowSec + sevenDays });
    const delayMs = getTokenRefreshDelayMs(token, nowSec * 1000);
    // 7d TTL -> 20% = 33.6h, capped at 24h -> refresh 6 days from now
    expect(delayMs).toBe(6 * 24 * 3600 * 1000);
  });

  it("returns 0 when inside the refresh window", () => {
    const nowSec = 1_700_000_000;
    const sevenDays = 7 * 24 * 3600;
    const token = makeFakeJwt({ iat: nowSec - (sevenDays - 12 * 3600), exp: nowSec + 12 * 3600 });
    expect(getTokenRefreshDelayMs(token, nowSec * 1000)).toBe(0);
  });

  it("returns null when already expired or missing exp", () => {
    const nowSec = 1_700_000_000;
    expect(getTokenRefreshDelayMs(null, nowSec * 1000)).toBeNull();
    expect(getTokenRefreshDelayMs(makeFakeJwt({ sub: "u_1" }), nowSec * 1000)).toBeNull();
    expect(
      getTokenRefreshDelayMs(makeFakeJwt({ iat: nowSec - 100, exp: nowSec - 1 }), nowSec * 1000)
    ).toBeNull();
  });

  it("caps lead window at 50% for short-lived tokens", () => {
    const nowSec = 1_700_000_000;
    const token = makeFakeJwt({ iat: nowSec, exp: nowSec + 60 });
    expect(getTokenRefreshDelayMs(token, nowSec * 1000)).toBe(30 * 1000);
  });
});
