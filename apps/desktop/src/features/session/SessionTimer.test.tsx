import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { SessionTimer } from "./SessionTimer";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("tracks wall time through pauses, then holds the server's final duration", () => {
  vi.useFakeTimers();
  const startedAt = "2026-01-01T10:00:00Z";
  vi.setSystemTime(Date.parse(startedAt) + 60_000);
  const { rerender } = render(
    <SessionTimer startedAt={startedAt} endedAt={null} status="running" />,
  );
  const timer = screen.getByRole("timer", { name: "Elapsed time" });
  expect(timer).toHaveTextContent("01:00");
  rerender(<SessionTimer startedAt={startedAt} endedAt={null} status="paused" />);
  act(() => vi.advanceTimersByTime(3000));
  expect(timer).toHaveTextContent("01:03");

  rerender(<SessionTimer startedAt={startedAt} endedAt="2026-01-01T10:01:02Z" status="ended" />);
  act(() => vi.advanceTimersByTime(10_000));
  expect(timer).toHaveTextContent("01:02");
});

it("shows zero before start and an unavailable reading for missing server timestamps", () => {
  const { rerender } = render(<SessionTimer startedAt={null} endedAt={null} status="ready" />);
  const timer = screen.getByRole("timer", { name: "Elapsed time" });
  expect(timer).toHaveTextContent("00:00");
  rerender(<SessionTimer startedAt={null} endedAt={null} status="reconnecting" />);
  expect(timer).toHaveTextContent("—");
});
