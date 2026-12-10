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

describe("Markdown chart blocks", () => {
  it.each([
    ["bar", "rect", "Bar"],
    ["line", "polyline", "Line"],
  ])("renders %s charts with visible category and signed value labels", (type, shape, kind) => {
    const model = { type, title: "Queue depth", labels: ["Monday", "Tuesday"], values: [5, -2.5] };
    const text = `\`\`\`chart\n${JSON.stringify(model)}\n\`\`\``;
    const { container } = render(<Markdown text={text} />);
    const chart = screen.getByRole("img", { name: "Queue depth" });
    expect(chart.querySelector(shape)).not.toBeNull();
    expect(chart).toHaveAccessibleDescription(`${kind} chart. Monday, 5. Tuesday, -2.5.`);
    expect(screen.getByText("Monday")).toBeVisible();
    expect(screen.getByText("Tuesday")).toBeVisible();
    expect(chart.querySelectorAll("text").length).toBeGreaterThan(2);
    expect(screen.getByText("Chart source")).toBeVisible();
    expect(container.querySelector("foreignObject, a, img, iframe")).toBeNull();
  });

  it("displays unsafe chart input as inert source", () => {
    const model = {
      type: "bar",
      title: "Queue depth",
      labels: ['<img src=x onerror="alert(1)">'],
      values: [1],
    };
    const text = `\`\`\`chart\n${JSON.stringify(model)}\n\`\`\``;
    const { container } = render(<Markdown text={text} />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector("foreignObject, a, img, iframe")).toBeNull();
    expect(screen.getByText(/Chart shown as source/)).toBeVisible();
    expect(screen.getByText(JSON.stringify(model))).toBeVisible();
  });
});
