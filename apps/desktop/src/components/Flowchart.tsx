/**
 * Renders a parsed safe-subset flowchart as plain SVG elements. Every label is
 * a React text node (escaped); there is no innerHTML, no foreignObject, no
 * links and no event handlers on diagram content.
 */
import { useId, useMemo } from "react";

import { layoutFlowchart, type Flowchart as Chart, type Placed } from "../lib/flowchart";

function NodeShape({ n }: { n: Placed }) {
  const common = {
    fill: "var(--color-raised)",
    stroke: "var(--color-accent)",
    strokeWidth: 1.25,
  };
  if (n.shape === "diamond") {
    const cx = n.x + n.w / 2;
    const cy = n.y + n.h / 2;
    return (
      <polygon
        points={`${cx},${n.y} ${n.x + n.w},${cy} ${cx},${n.y + n.h} ${n.x},${cy}`}
        {...common}
      />
    );
  }
  if (n.shape === "circle") {
    return <ellipse cx={n.x + n.w / 2} cy={n.y + n.h / 2} rx={n.w / 2} ry={n.h / 2} {...common} />;
  }
  if (n.shape === "db") {
    return (
      <g>
        <rect x={n.x} y={n.y + 5} width={n.w} height={n.h - 10} {...common} />
        <ellipse cx={n.x + n.w / 2} cy={n.y + 5} rx={n.w / 2} ry={5} {...common} />
        <ellipse cx={n.x + n.w / 2} cy={n.y + n.h - 5} rx={n.w / 2} ry={5} {...common} />
      </g>
    );
  }
  return (
    <rect x={n.x} y={n.y} width={n.w} height={n.h} rx={n.shape === "round" ? 18 : 6} {...common} />
  );
}

function fit(label: string, width: number): string {
  const max = Math.floor((width - 16) / 7);
  return label.length > max ? `${label.slice(0, Math.max(1, max - 1))}…` : label;
}

export function Flowchart({ chart }: { chart: Chart }) {
  const layout = useMemo(() => layoutFlowchart(chart), [chart]);
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const marker = `arrow-${id}`;
  const description = `flow-edges-${id}`;
  const summary = `Diagram with ${chart.nodes.length} steps: ${chart.nodes.map((n) => n.label).join(", ")}`;
  const labels = new Map(chart.nodes.map((node) => [node.id, node.label]));
  return (
    <svg
      role="img"
      aria-label={summary}
      aria-describedby={chart.edges.length ? description : undefined}
      viewBox={`0 0 ${layout.width} ${layout.height}`}
      width={layout.width}
      height={layout.height}
      className="block max-w-none"
    >
      {chart.edges.length ? (
        <desc id={description}>
          {chart.edges
            .map(({ from, to, label, arrow }) => {
              const connection = `${labels.get(from)} ${arrow ? "to" : "linked with"} ${labels.get(to)}`;
              return label ? `${connection} (${label})` : connection;
            })
            .join(". ")}
        </desc>
      ) : null}
      <defs>
        <marker
          id={marker}
          viewBox="0 0 10 10"
          refX="9"
          refY="5"
          markerWidth="7"
          markerHeight="7"
          orient="auto-start-reverse"
        >
          <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--color-muted)" />
        </marker>
      </defs>
      {layout.edges.map((e, i) => (
        <g key={`e${i}`}>
          <line
            x1={e.x1}
            y1={e.y1}
            x2={e.x2}
            y2={e.y2}
            stroke="var(--color-muted)"
            strokeWidth={1.25}
            strokeDasharray={e.dashed ? "4 3" : undefined}
            markerEnd={e.arrow ? `url(#${marker})` : undefined}
          />
          {e.label ? (
            <text
              x={(e.x1 + e.x2) / 2}
              y={(e.y1 + e.y2) / 2 - 4}
              textAnchor="middle"
              fontSize={11}
              fill="var(--color-muted)"
            >
              {e.label}
            </text>
          ) : null}
        </g>
      ))}
      {layout.nodes.map((n) => (
        <g key={n.id}>
          <NodeShape n={n} />
          <text
            x={n.x + n.w / 2}
            y={n.y + n.h / 2}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={12}
            fill="var(--color-fg)"
          >
            <title>{n.label}</title>
            {fit(n.label, n.w)}
          </text>
        </g>
      ))}
    </svg>
  );
}
