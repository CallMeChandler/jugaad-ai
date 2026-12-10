import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { decodeFrame, encodeFrame, FrameError } from "./audioFrame";
import { ClientEvent, clientPayloads, parseServerEvent, ServerEvent } from "./events";
import * as api from "./api";
import * as platform from "./platform";
import { PracticeInterview, PracticeReview } from "./practice";

const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(fileURLToPath(new URL(`../fixtures/${name}`, import.meta.url)), "utf8"));

interface EventFixtures {
  client_valid: Record<string, unknown>[];
  client_invalid: Record<string, unknown>[];
  server_valid: Record<string, unknown>[];
  server_invalid: Record<string, unknown>[];
}
const events = fixture("events.v1.json") as EventFixtures;

const stripName = ({ name: _name, ...rest }: Record<string, unknown>) => rest;

describe("realtime envelopes agree with the Python contract fixtures", () => {
  it.each(events.client_valid.map((e) => [e.type, e]))("client valid %s", (_t, e) => {
    expect(ClientEvent.safeParse(e).success).toBe(true);
  });
  it.each(events.client_invalid.map((e) => [e.name, e]))("client invalid %s", (_n, e) => {
    expect(ClientEvent.safeParse(stripName(e)).success).toBe(false);
  });
  it.each(events.server_valid.map((e) => [e.type, e]))("server valid %s", (_t, e) => {
    expect(ServerEvent.safeParse(e).success).toBe(true);
  });
  it.each(events.server_invalid.map((e) => [e.name, e]))("server invalid %s", (_n, e) => {
    expect(parseServerEvent(stripName(e))).toBeNull();
  });
  it("covers every client event type", () => {
    expect(new Set(events.client_valid.map((e) => e.type))).toEqual(
      new Set(Object.keys(clientPayloads)),
    );
  });
});

interface Vectors {
  header_size: number;
  valid: {
    name: string;
    source: "mic" | "system";
    sequence: number;
    timestamp_us: number;
    flags: number;
    payload_hex: string;
    frame_hex: string;
  }[];
  invalid: { name: string; frame_hex: string }[];
}
const vectors = fixture("audio-frame-vectors.json") as Vectors;
const fromHex = (h: string) => Uint8Array.from(h.match(/../g) ?? [], (b) => parseInt(b, 16));
const toHex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");

describe("audio frame vectors", () => {
  it.each(vectors.valid.map((v) => [v.name, v]))("roundtrips %s", (_n, v) => {
    const frame = decodeFrame(fromHex(v.frame_hex));
    expect(frame.source).toBe(v.source);
    expect(frame.sequence).toBe(v.sequence);
    expect(frame.timestampUs).toBe(BigInt(v.timestamp_us));
    expect(frame.flags).toBe(v.flags);
    expect(toHex(frame.payload)).toBe(v.payload_hex);
    expect(toHex(encodeFrame(frame))).toBe(v.frame_hex);
  });
  it.each(vectors.invalid.map((v) => [v.name, v]))("rejects %s", (_n, v) => {
    expect(() => decodeFrame(fromHex(v.frame_hex))).toThrow(FrameError);
  });
});

describe("practice contracts agree with the Python engine output", () => {
  const practice = fixture("practice.v1.json") as { interview: unknown; review: unknown };
  it("parses a generated interview", () => {
    const iv = PracticeInterview.parse(practice.interview);
    expect(iv.status).toBe("finished");
    expect(iv.questions.length).toBeGreaterThan(0);
  });
  it("parses a generated review", () => {
    const review = PracticeReview.parse(practice.review);
    expect(review.generator).toBe("rules");
    expect(review.model_id).toBeNull();
  });
  it("rejects a review that claims a model generator", () => {
    const bad = { ...(practice.review as Record<string, unknown>), generator: "llm" };
    expect(PracticeReview.safeParse(bad).success).toBe(false);
  });
});

describe("REST contracts mirror the exported OpenAPI schemas", () => {
  const openapi = JSON.parse(
    readFileSync(fileURLToPath(new URL("../schema/openapi.v1.json", import.meta.url)), "utf8"),
  ) as { components: { schemas: Record<string, { properties: Record<string, unknown> }> } };
  const pairs: [string, { shape: Record<string, unknown> }][] = [
    ["RunOut", platform.RunOut],
    ["RunCapabilities", platform.RunCapabilities],
    ["GitHubStatus", platform.GitHubStatus],
    ["GitHubRepo", platform.GitHubRepo],
    ["ByokStatus", platform.ByokStatus],
    ["BillingOut", platform.BillingOut],
    ["PlanInfo", platform.PlanInfo],
    ["Me", api.Me],
    ["Features", api.Features],
    ["Quota", api.Quota],
    ["DocumentOut", api.DocumentOut],
    ["AccountDeleteRequest", api.AccountDeleteRequest],
    ["AccountDeleted", api.AccountDeleted],
    ["ConsentState", api.ConsentState],
  ];
  it.each(pairs)("%s has the same fields", (name, schema) => {
    const pyFields = Object.keys(openapi.components.schemas[name]?.properties ?? {}).sort();
    expect(Object.keys(schema.shape).sort()).toEqual(pyFields);
  });

  it("fails closed on Presenter approval when an older server omits it", () => {
    expect(
      api.ConsentState.parse({
        consent_version: "test",
        consented_at: "2026-12-09T12:00:00Z",
        sources: [],
        screen_snapshots: false,
      }).presenter_privacy,
    ).toBe(false);
  });

  it("rejects non-GitHub evidence links and unsafe external URLs", () => {
    expect(platform.isSafeExternalUrl("https://github.com/login/device")).toBe(true);
    expect(platform.isSafeExternalUrl("http://127.0.0.1:8000/v1/billing/mock/checkout")).toBe(true);
    expect(platform.isSafeExternalUrl("http://evil.example/")).toBe(false);
    expect(platform.isSafeExternalUrl("javascript:alert(1)")).toBe(false);
  });
});
