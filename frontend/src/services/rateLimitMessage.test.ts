import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, it } from "vitest";
import { rateLimitMessage } from "./api";

// api.test.ts mocks axios wholesale, which leaves no `isAxiosError`; this
// helper needs the real one, so it is tested here against real AxiosErrors.
function httpError(
  status: number,
  data: unknown,
  headers: Record<string, string> = {},
): AxiosError {
  const config = { headers: new AxiosHeaders() };
  return new AxiosError("Request failed", "ERR_BAD_REQUEST", config, null, {
    status,
    statusText: "",
    data,
    headers,
    config,
  });
}

describe("rateLimitMessage", () => {
  it("shows the server's message on a 429 that carries one", () => {
    const error = httpError(
      429,
      { detail: "Too many requests; try again in 30 seconds." },
      { "retry-after": "30" },
    );

    expect(rateLimitMessage(error)).toBe(
      "Too many requests; try again in 30 seconds.",
    );
  });

  it("builds the wait from Retry-After when the 429 has no message", () => {
    const error = httpError(429, {}, { "retry-after": "30" });

    expect(rateLimitMessage(error)).toBe(
      "Too many requests. Try again in 30 seconds.",
    );
  });

  it("says second, not seconds, for a one-second wait", () => {
    const error = httpError(429, {}, { "retry-after": "1" });

    expect(rateLimitMessage(error)).toBe(
      "Too many requests. Try again in 1 second.",
    );
  });

  it("falls back to a plain retry hint with no Retry-After", () => {
    expect(rateLimitMessage(httpError(429, {}))).toBe(
      "Too many requests. Try again in a moment.",
    );
  });

  it("ignores a Retry-After that is not whole seconds", () => {
    const error = httpError(
      429,
      {},
      { "retry-after": "Wed, 21 Oct 2026 07:28:00 GMT" },
    );

    expect(rateLimitMessage(error)).toBe(
      "Too many requests. Try again in a moment.",
    );
  });

  it("returns null for an error that is not a 429", () => {
    expect(rateLimitMessage(httpError(500, { detail: "boom" }))).toBeNull();
    expect(rateLimitMessage(new Error("network"))).toBeNull();
  });
});
