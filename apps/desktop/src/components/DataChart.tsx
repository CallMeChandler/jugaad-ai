import { useId } from "react";

import type { DataChart as Chart } from "../lib/dataChart";

const LEFT = 88;
const RIGHT = 12;
const TOP = 24;
const BOTTOM = 214;
const HEIGHT = 237;
const TICKS = 4;

export function DataChart({ chart }: { chart: Chart }) {
  const descriptionId = useId();
  const minimum = Math.min(0, ...chart.values);
  const maximum = Math.max(0, ...chart.values);
  const upper = minimum === maximum ? 1 : maximum;
  const range = upper - minimum;
  const numericLabels = chart.values.map(String);
  const column = Math.max(88, ...numericLabels.map((label) => label.length * 8 + 16));
  const plotWidth = column * chart.labels.length;
  const width = LEFT + plotWidth + RIGHT;
  const scale = (value: number) => BOTTOM - ((value - minimum) / range) * (BOTTOM - TOP);
  const zero = scale(0);
  const points = chart.values.map((value, index) => ({
    x: LEFT + column * (index + 0.5),
    y: scale(value),
    value,
    label: numericLabels[index],
    category: chart.labels[index],
  }));
  const ticks = Array.from({ length: TICKS + 1 }, (_, index) => ({
    y: TOP + (index / TICKS) * (BOTTOM - TOP),
    label: String(Number((upper - (index / TICKS) * range).toPrecision(3))),
  }));
  const description = `${chart.type === "bar" ? "Bar" : "Line"} chart. ${chart.labels
    .map((label, index) => `${label}, ${numericLabels[index]}`)
    .join(". ")}.`;

  return (
    <figure className="px-3 py-2">
      <figcaption className="text-sm font-semibold text-fg [overflow-wrap:anywhere]">
        {chart.title}
      </figcaption>
      <div
        role="region"
        aria-label="Chart plot"
        tabIndex={0}
        className="overflow-x-auto rounded-sm focus-visible:outline-2 focus-visible:outline-accent"
      >
        <div style={{ width }}>
          <svg
            role="img"
            aria-label={chart.title}
            aria-describedby={descriptionId}
            viewBox={`0 0 ${width} ${HEIGHT}`}
            width={width}
            height={HEIGHT}
            className="block"
          >
            <desc id={descriptionId}>{description}</desc>
            {ticks.map((tick) => (
              <g key={tick.y}>
                <line
                  x1={LEFT}
                  y1={tick.y}
                  x2={width - RIGHT}
                  y2={tick.y}
                  stroke="var(--color-line)"
                />
                <text
                  x={LEFT - 8}
                  y={tick.y}
                  textAnchor="end"
                  dominantBaseline="central"
                  fontSize={11}
                  fill="var(--color-fg)"
                >
                  {tick.label}
                </text>
              </g>
            ))}
            <path
              d={`M ${LEFT} ${TOP} V ${BOTTOM} M ${LEFT} ${zero} H ${width - RIGHT}`}
              fill="none"
              stroke="var(--color-muted)"
            />
            {chart.type === "line" ? (
              <polyline
                points={points.map(({ x, y }) => `${x},${y}`).join(" ")}
                fill="none"
                stroke="var(--color-accent)"
                strokeWidth={2}
              />
            ) : null}
            {points.map((point) => (
              <g key={point.x}>
                {chart.type === "bar" && point.value !== 0 ? (
                  <rect
                    x={point.x - 15}
                    y={Math.min(point.y, zero)}
                    width={30}
                    height={Math.abs(point.y - zero)}
                    rx={2}
                    fill="var(--color-accent)"
                  />
                ) : (
                  <circle cx={point.x} cy={point.y} r={3} fill="var(--color-accent)" />
                )}
                <text
                  x={point.x}
                  y={chart.type === "bar" && point.value < 0 ? point.y + 15 : point.y - 8}
                  textAnchor="middle"
                  fontSize={12}
                  fill="var(--color-fg)"
                >
                  {point.label}
                </text>
              </g>
            ))}
          </svg>
          <div
            aria-hidden="true"
            className="grid text-center text-xs text-fg"
            style={{
              marginLeft: LEFT,
              gridTemplateColumns: `repeat(${chart.labels.length}, ${column}px)`,
            }}
          >
            {points.map((point) => (
              <span key={point.x} className="px-1 [overflow-wrap:anywhere]">
                {point.category}
              </span>
            ))}
          </div>
        </div>
      </div>
    </figure>
  );
}
