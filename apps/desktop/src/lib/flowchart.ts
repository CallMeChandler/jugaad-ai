/**
 * Parser + layout for a deliberately small, safe subset of Mermaid flowcharts.
 *
 * Model output is untrusted, so instead of running the full Mermaid library
 * (HTML labels, click handlers, links, styling, directives) we accept only:
 *
 *   flowchart LR|RL|TD|TB|BT   (or `graph …`)
 *   id  id[Label]  id(Label)  id[(Label)]  id{Label}  id((Label))
 *   A --> B   A --- B   A -.-> B   A ==> B   A -->|label| B   A --> B --> C
 *   %% comments
 *
 * Anything else (click, style, classDef, linkStyle, subgraph, `:::`, `%%{…}%%`
 * directives, HTML-looking text, URLs) makes the whole diagram fall back to
 * showing its source. Labels are rendered as SVG text by React (escaped).
 */

export type Direction = "LR" | "RL" | "TD" | "BT";
export type Shape = "rect" | "round" | "db" | "diamond" | "circle";

export interface FlowNode {
  id: string;
  label: string;
  shape: Shape;
}

export interface FlowEdge {
  from: string;
  to: string;
  label: string | null;
  dashed: boolean;
  arrow: boolean;
}

export interface Flowchart {
  direction: Direction;
  nodes: FlowNode[];
  edges: FlowEdge[];
}

export const LIMITS = { nodes: 40, edges: 80, label: 60, lines: 120 } as const;

const ID = "[A-Za-z_][A-Za-z0-9_-]{0,39}";
const NODE_RE = new RegExp(
  `^(${ID})\\s*(?:\\(\\((.*?)\\)\\)|\\[\\((.*?)\\)\\]|\\[(.*?)\\]|\\((.*?)\\)|\\{(.*?)\\})?$`,
);
const EDGE_RE = /\s*(-->|---|-\.->|==>)\s*(?:\|([^|]*)\|\s*)?/g;
const FORBIDDEN = /[<>`\\]|:::|javascript:|https?:|&#|\bclick\b|\bhref\b/i;

function cleanLabel(raw: string | undefined, fallback: string): string | null {
  if (raw === undefined) return fallback;
  let label = raw.trim();
  if (label.startsWith('"') && label.endsWith('"') && label.length >= 2)
    label = label.slice(1, -1).trim();
  if (!label || label.length > LIMITS.label || /["[\]{}()|]/.test(label)) return null;
  return label;
}

function parseNode(token: string): FlowNode | null {
  const m = NODE_RE.exec(token.trim());
  if (!m) return null;
  const [, id, circle, db, rect, round, diamond] = m;
  if (!id) return null;
  const pick: [string | undefined, Shape][] = [
    [circle, "circle"],
    [db, "db"],
    [rect, "rect"],
    [round, "round"],
    [diamond, "diamond"],
  ];
  const found = pick.find(([v]) => v !== undefined);
  const label = cleanLabel(found?.[0], id);
  if (label === null) return null;
  return { id, label, shape: found?.[1] ?? "rect" };
}

/** Returns null when the source is outside the safe subset. */
export function parseFlowchart(source: string): Flowchart | null {
  if (source.includes("%%{")) return null; // init/config directives
  const body = source
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith("%%"));
  if (body.length === 0 || body.length > LIMITS.lines) return null;
  const header = /^(?:flowchart|graph)\s+(LR|RL|TD|TB|BT)\s*;?$/.exec(body[0] ?? "");
  if (!header?.[1]) return null;
  const direction = (header[1] === "TB" ? "TD" : header[1]) as Direction;

  const nodes = new Map<string, FlowNode>();
  const edges: FlowEdge[] = [];
  const addNode = (n: FlowNode): boolean => {
    const prev = nodes.get(n.id);
    if (!prev) nodes.set(n.id, n);
    else if (n.label !== n.id || n.shape !== "rect") nodes.set(n.id, n); // later definition wins
    return nodes.size <= LIMITS.nodes;
  };

  for (const raw of body.slice(1)) {
    const line = raw.replace(/;$/, "");
    // Check node text and labels, not the arrow operators themselves (`-->` has a `>`).
    if (
      FORBIDDEN.test(
        line.replace(EDGE_RE, " ").concat(" ", line.match(/\|[^|]*\|/g)?.join(" ") ?? ""),
      )
    )
      return null;
    if (/^(style|classDef|class|linkStyle|subgraph|end|direction)\b/.test(line)) return null;
    const parts: string[] = [];
    const ops: { op: string; label: string | undefined }[] = [];
    let last = 0;
    for (const m of line.matchAll(EDGE_RE)) {
      parts.push(line.slice(last, m.index));
      ops.push({ op: m[1] ?? "-->", label: m[2] });
      last = (m.index ?? 0) + m[0].length;
    }
    parts.push(line.slice(last));
    const parsed = parts.map(parseNode);
    if (parsed.some((n) => n === null)) return null;
    const ns = parsed as FlowNode[];
    for (const n of ns) if (!addNode(n)) return null;
    for (let i = 0; i < ops.length; i++) {
      const from = ns[i];
      const to = ns[i + 1];
      const op = ops[i];
      if (!from || !to || !op) return null;
      let label: string | null = null;
      if (op.label !== undefined) {
        label = cleanLabel(op.label, "");
        if (label === null) return null;
      }
      edges.push({
        from: from.id,
        to: to.id,
        label: label || null,
        dashed: op.op === "-.->",
        arrow: op.op !== "---",
      });
      if (edges.length > LIMITS.edges) return null;
    }
  }
  if (nodes.size === 0) return null;
  return { direction, nodes: [...nodes.values()], edges };
}

export interface Placed extends FlowNode {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Layout {
  width: number;
  height: number;
  nodes: Placed[];
  edges: (FlowEdge & { x1: number; y1: number; x2: number; y2: number })[];
}

const NODE_H = 44;
const GAP_MAIN = 64;
const GAP_CROSS = 24;
const PAD = 16;

/** Layered layout: rank = longest path from a source (back edges ignored). */
export function layoutFlowchart(chart: Flowchart): Layout {
  const order = chart.nodes.map((n) => n.id);
  const out = new Map<string, string[]>(order.map((id) => [id, []]));
  for (const e of chart.edges) out.get(e.from)?.push(e.to);

  // Drop back edges found by DFS so cycles cannot loop the ranking.
  const state = new Map<string, 0 | 1 | 2>();
  const forward = new Map<string, string[]>(order.map((id) => [id, []]));
  const visit = (id: string) => {
    state.set(id, 1);
    for (const to of out.get(id) ?? []) {
      const s = state.get(to) ?? 0;
      if (s === 1) continue; // back edge
      forward.get(id)?.push(to);
      if (s === 0) visit(to);
    }
    state.set(id, 2);
  };
  for (const id of order) if (!state.get(id)) visit(id);

  const rank = new Map<string, number>(order.map((id) => [id, 0]));
  for (let pass = 0; pass < order.length; pass++) {
    let changed = false;
    for (const id of order) {
      for (const to of forward.get(id) ?? []) {
        const r = (rank.get(id) ?? 0) + 1;
        if (r > (rank.get(to) ?? 0)) {
          rank.set(to, r);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }

  const width = (label: string) => Math.min(220, Math.max(88, label.length * 7.2 + 28));
  const ranks: string[][] = [];
  for (const id of order) (ranks[rank.get(id) ?? 0] ??= []).push(id);
  const byId = new Map(chart.nodes.map((n) => [n.id, n]));
  const horizontal = chart.direction === "LR" || chart.direction === "RL";
  const rankSize = ranks.map((ids) =>
    Math.max(...ids.map((id) => (horizontal ? width(byId.get(id)?.label ?? id) : NODE_H))),
  );
  const crossSize = (id: string) => (horizontal ? NODE_H : width(byId.get(id)?.label ?? id));
  const crossTotals = ranks.map(
    (ids) => ids.reduce((s, id) => s + crossSize(id), 0) + GAP_CROSS * (ids.length - 1),
  );
  const maxCross = Math.max(...crossTotals);

  const placed = new Map<string, Placed>();
  let main = PAD;
  ranks.forEach((ids, r) => {
    let cross = PAD + (maxCross - (crossTotals[r] ?? 0)) / 2;
    for (const id of ids) {
      const node = byId.get(id);
      if (!node) continue;
      const w = width(node.label);
      const size = crossSize(id);
      const along = rankSize[r] ?? 0;
      const p: Placed = horizontal
        ? { ...node, w, h: NODE_H, x: main + (along - w) / 2, y: cross }
        : { ...node, w, h: NODE_H, x: cross, y: main };
      placed.set(id, p);
      cross += size + GAP_CROSS;
    }
    main += (rankSize[r] ?? 0) + GAP_MAIN;
  });

  let w = (horizontal ? main - GAP_MAIN : maxCross + PAD) + PAD;
  let h = (horizontal ? maxCross + PAD : main - GAP_MAIN) + PAD;
  // Reverse directions mirror the layout.
  if (chart.direction === "RL" || chart.direction === "BT") {
    for (const p of placed.values()) {
      if (chart.direction === "RL") p.x = w - p.x - p.w;
      else p.y = h - p.y - p.h;
    }
  }
  w = Math.ceil(w);
  h = Math.ceil(h);

  const anchor = (a: Placed, b: Placed): [number, number] => {
    const cx = a.x + a.w / 2;
    const cy = a.y + a.h / 2;
    const dx = b.x + b.w / 2 - cx;
    const dy = b.y + b.h / 2 - cy;
    if (dx === 0 && dy === 0) return [cx, cy];
    const sx = dx === 0 ? Infinity : a.w / 2 / Math.abs(dx);
    const sy = dy === 0 ? Infinity : a.h / 2 / Math.abs(dy);
    const s = Math.min(sx, sy);
    return [cx + dx * s, cy + dy * s];
  };
  const edges = chart.edges.flatMap((e) => {
    const a = placed.get(e.from);
    const b = placed.get(e.to);
    if (!a || !b || a === b) return [];
    const [x1, y1] = anchor(a, b);
    const [x2, y2] = anchor(b, a);
    return [{ ...e, x1, y1, x2, y2 }];
  });
  return { width: w, height: h, nodes: [...placed.values()], edges };
}
