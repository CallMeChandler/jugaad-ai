import { z } from "zod";

const MAX_SOURCE_LENGTH = 8192;
const MAX_POINTS = 24;
const MAX_VALUE = 1_000_000_000;
const MARKUP_OR_URL =
  /[<>]|&(?:#|lt;|gt;)|\b[a-z][a-z\d+.-]*:\/\/|(?:^|\s)\/\/\S|\b(?:(?:https?|ftp|javascript|vbscript|data|file|blob|mailto|tel):\S|www\.)/iu;
const CONTROL_CHARACTER = /[\p{Cc}\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u;

function plainText(maxLength: number) {
  return z
    .string()
    .trim()
    .min(1)
    .max(maxLength)
    .refine((text) => !MARKUP_OR_URL.test(text) && !CONTROL_CHARACTER.test(text));
}

const chartSchema = z
  .strictObject({
    type: z.enum(["bar", "line"]),
    title: plainText(80),
    labels: z.array(plainText(48)).min(1).max(MAX_POINTS),
    values: z.array(z.number().min(-MAX_VALUE).max(MAX_VALUE)).min(1).max(MAX_POINTS),
  })
  .refine((chart) => chart.labels.length === chart.values.length);

export type DataChart = z.infer<typeof chartSchema>;

export function parseDataChart(source: string): DataChart | null {
  if (source.length > MAX_SOURCE_LENGTH) return null;
  try {
    const input: unknown = JSON.parse(source);
    const result = chartSchema.safeParse(input);
    return result.success ? result.data : null;
  } catch {
    return null;
  }
}
