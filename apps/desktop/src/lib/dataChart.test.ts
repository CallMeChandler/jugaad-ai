import { describe, expect, it } from "vitest";

import { parseDataChart } from "./dataChart";

const valid = {
  type: "bar",
  title: "Queue depth",
  labels: ["Monday", "Tuesday"],
  values: [5, -2.5],
};

describe("parseDataChart", () => {
  it("accepts matching labels and signed numeric values for both chart types", () => {
    expect(parseDataChart(JSON.stringify(valid))).toEqual(valid);
    const line = { ...valid, type: "line", title: "  Queue depth  ", labels: ["月曜日", "火曜日"] };
    expect(parseDataChart(JSON.stringify(line))).toEqual({ ...line, title: valid.title });
  });

  it.each([
    ["additional properties", { ...valid, url: "https://example.com" }],
    ["unsupported type", { ...valid, type: "pie" }],
    ["mismatched lists", { ...valid, values: [1] }],
    ["empty chart", { ...valid, labels: [], values: [] }],
    ["numeric strings", { ...valid, values: [5, "-2.5"] }],
    ["out-of-range numbers", { ...valid, values: [5, -1_000_000_001] }],
    ["overlong title", { ...valid, title: "A".repeat(81) }],
    ["overlong labels", { ...valid, labels: ["A".repeat(49), "Tuesday"] }],
    ["overlarge dataset", { ...valid, labels: Array(25).fill("point"), values: Array(25).fill(1) }],
    ["empty label", { ...valid, labels: ["  ", "Tuesday"] }],
    ["HTML", { ...valid, labels: ["<img src=x>", "Tuesday"] }],
    ["HTML entities", { ...valid, title: "&lt;script&gt;" }],
    ["URLs", { ...valid, title: "https://example.com" }],
    ["control characters", { ...valid, title: "First\nline" }],
  ])("rejects %s", (_, invalid) => {
    expect(parseDataChart(JSON.stringify(invalid))).toBeNull();
  });

  it("rejects malformed, non-finite and oversized source", () => {
    expect(parseDataChart('{"type":')).toBeNull();
    expect(
      parseDataChart('{"type":"bar","title":"Queue depth","labels":["Monday"],"values":[1e999]}'),
    ).toBeNull();
    expect(parseDataChart(JSON.stringify(valid) + " ".repeat(8192))).toBeNull();
  });
});
