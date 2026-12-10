import type { TranscriptSegment } from "@jugaad/contracts";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const sys: TranscriptSegment = {
  segment_id: "0b6c1f2e-3d4a-4b5c-8d6e-7f8091a2b3c4",
  source: "system",
  speaker_label: "unknown",
  start_ms: 9100,
  end_ms: 11200,
  revision: 1,
  text: "Walk me through your Redis project.",
  edited: false,
  echo_of: null,
};
const echo: TranscriptSegment = {
  ...sys,
  segment_id: "1c7d2f3e-4e5b-4c6d-9e7f-8091a2b3c4d5",
  source: "mic",
  speaker_label: "candidate",
  revision: 2,
  echo_of: sys.segment_id,
};
const reply: TranscriptSegment = {
  ...sys,
  segment_id: "2d8e3f4a-5f6c-4d7e-af80-91a2b3c4d5e6",
  source: "mic",
  speaker_label: "candidate",
  text: "I built it in C++20 with epoll.",
};
const view = {
  segmentOrder: [sys.segment_id, echo.segment_id, reply.segment_id],
  segments: { [sys.segment_id]: sys, [echo.segment_id]: echo, [reply.segment_id]: reply },
  partials: {},
};

vi.mock("../../store/session", () => ({
  useSession: (sel: (s: unknown) => unknown) => sel({ view, editSegment: vi.fn() }),
}));
vi.mock("../../store/prefs", () => ({
  usePrefs: (sel: (s: unknown) => unknown) => sel({ toggleTranscript: vi.fn() }),
}));

import { TranscriptPanel } from "./TranscriptPanel";

afterEach(cleanup);

describe("TranscriptPanel", () => {
  it("hides microphone echoes of the call and says why", () => {
    render(<TranscriptPanel />);
    expect(screen.getAllByText("Walk me through your Redis project.")).toHaveLength(1);
    expect(screen.getByText("I built it in C++20 with epoll.")).toBeInTheDocument();
    expect(screen.getByText(/1 microphone line hidden/)).toBeInTheDocument();
  });
});
