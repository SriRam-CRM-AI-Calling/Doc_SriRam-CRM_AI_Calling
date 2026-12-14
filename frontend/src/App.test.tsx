import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import App from "./App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("shows healthy status from the API", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ status: "ok" }),
  }));

  render(<App />);

  expect(await screen.findByRole("status")).toHaveTextContent("Backend API is healthy");
});

test("shows unavailable status when the API cannot be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));

  render(<App />);

  expect(await screen.findByRole("status")).toHaveTextContent("Backend API is unavailable");
});
