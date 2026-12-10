import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { LIMITS, layoutFlowchart, parseFlowchart } from "./flowchart";

const canned = JSON.parse(
  readFileSync(resolve(__dirname, "../../../../fixtures/answers/canned.json"), "utf8"),
) as { answers: Record<string, string> };

function mermaidOf(md: string): string {
  const m = /```mermaid\n([\s\S]*?)```/.exec(md);
  if (!m?.[1]) throw new Error("no mermaid block");
  return m[1];
}

describe("parseFlowchart", () => {
  it("accepts the fixture system-design diagrams", () => {
    for (const key of ["sd-cache", "sd-url-shortener"]) {
      const chart = parseFlowchart(mermaidOf(canned.answers[key] ?? ""));
      expect(chart, key).not.toBeNull();
      expect(chart?.direction).toBe("LR");
      expect(chart?.nodes.length).toBeGreaterThanOrEqual(4);
    }
    const cache = parseFlowchart(mermaidOf(canned.answers["sd-cache"] ?? ""));
    expect(cache?.nodes.find((n) => n.id === "db")).toMatchObject({
      label: "Config DB",
      shape: "db",
    });
    expect(cache?.edges).toContainEqual(
      expect.objectContaining({ from: "cache", to: "config", label: "miss", arrow: true }),
    );
  });

  it("supports shapes, chains, dashed and undirected links", () => {
    const chart = parseFlowchart(
      "graph TB\n%% comment\na((Start)) --> b{Valid?} -.-> c(Done)\nb --- d\n",
    );
    expect(chart?.direction).toBe("TD");
    expect(chart?.nodes.map((n) => n.shape)).toEqual(["circle", "diamond", "round", "rect"]);
    expect(chart?.edges.map((e) => [e.from, e.to, e.dashed, e.arrow])).toEqual([
      ["a", "b", false, true],
      ["b", "c", true, true],
      ["b", "d", false, false],
    ]);
  });

  it.each([
    ["click handler", "flowchart LR\na --> b\nclick a callback"],
    ["link", 'flowchart LR\na --> b\nclick a "https://evil.example"'],
    ["html label", "flowchart LR\na[<img src=x onerror=alert(1)>] --> b"],
    ["init directive", "%%{init: {'securityLevel': 'loose'}}%%\nflowchart LR\na --> b"],
    ["style", "flowchart LR\na --> b\nstyle a fill:#f00"],
    ["classDef", "flowchart LR\nclassDef x fill:#f00\na --> b"],
    ["class shorthand", "flowchart LR\na:::x --> b"],
    ["subgraph", "flowchart LR\nsubgraph s\na --> b\nend"],
    ["javascript url", "flowchart LR\na[javascript:alert(1)] --> b"],
    ["entity", "flowchart LR\na[&#60;script&#62;] --> b"],
    ["other diagram type", "sequenceDiagram\nA->>B: hi"],
    ["garbage", "flowchart LR\nthis is not a statement"],
    ["empty", ""],
    ["overlong label", `flowchart LR\na[${"x".repeat(LIMITS.label + 1)}] --> b`],
  ])("rejects %s", (_name, src) => {
    expect(parseFlowchart(src)).toBeNull();
  });

  it("bounds diagram size", () => {
    const many = Array.from({ length: LIMITS.nodes + 1 }, (_, i) => `n${i} --> n${i + 1}`);
    expect(parseFlowchart(`flowchart LR\n${many.join("\n")}`)).toBeNull();
  });
});

describe("layoutFlowchart", () => {
  it("ranks left to right without overlapping boxes, and survives cycles", () => {
    const chart = parseFlowchart("flowchart LR\na --> b --> c\nb --> d\nc --> a");
    if (!chart) throw new Error("parse failed");
    const layout = layoutFlowchart(chart);
    const pos = Object.fromEntries(layout.nodes.map((n) => [n.id, n]));
    expect(pos.a?.x).toBeLessThan(pos.b?.x ?? 0);
    expect(pos.b?.x).toBeLessThan(pos.c?.x ?? 0);
    for (const p of layout.nodes)
      for (const q of layout.nodes) {
        if (p === q) continue;
        const overlap = p.x < q.x + q.w && q.x < p.x + p.w && p.y < q.y + q.h && q.y < p.y + p.h;
        expect(overlap, `${p.id}/${q.id}`).toBe(false);
      }
    for (const n of layout.nodes) {
      expect(n.x + n.w).toBeLessThanOrEqual(layout.width);
      expect(n.y + n.h).toBeLessThanOrEqual(layout.height);
    }
    expect(layout.edges).toHaveLength(4);
  });
});
