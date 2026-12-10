import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Markdown } from "./Markdown";

afterEach(cleanup);

describe("Markdown mermaid blocks", () => {
  it("draws a safe flowchart as SVG text, with the source available", () => {
    const { container } = render(
      <Markdown
        text={"## Components\n```mermaid\nflowchart LR\n  api[API] --> db[(Store)]\n```\n"}
      />,
    );
    const svg = screen.getByRole("img", { name: /Diagram with 2 steps: API, Store/ });
    expect(svg.tagName.toLowerCase()).toBe("svg");
    expect(container.querySelector("foreignObject")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText("Diagram source")).toBeInTheDocument();
  });

  it("falls back to inert source for anything outside the subset", () => {
    const evil =
      '```mermaid\nflowchart LR\n  a[<img src=x onerror="alert(1)">] --> b\n  click a "https://evil.example"\n```';
    const { container } = render(<Markdown text={evil} />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("svg[role=img]")).toBeNull(); // only the copy icon remains
    expect(screen.getByText(/Diagram shown as source/)).toBeInTheDocument();
    expect(container.textContent).toContain('onerror="alert(1)"');
  });
});
