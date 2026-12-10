import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { formatTokens, PLANS, PRICE_STATUS } from "./plans";

describe("plans", () => {
  it("mirror the backend quota table exactly", () => {
    const usagePy = readFileSync(
      fileURLToPath(new URL("../../../../services/api/app/usage.py", import.meta.url)),
      "utf8",
    );
    for (const p of PLANS) {
      // e.g. "free": Plan("free", 30 * 60, 400_000)
      const re = new RegExp(
        `"${p.id}"[^\\n]*?${p.minutesPerMonth}\\s*\\*\\s*60[^\\n]*?${p.tokensPerMonth.toLocaleString("en-US").replaceAll(",", "_")}`,
      );
      expect(usagePy, `plan ${p.id}`).toMatch(re);
    }
  });

  it("never shows a price", () => {
    expect(PRICE_STATUS).toBe("Not priced yet");
    for (const p of PLANS) expect(JSON.stringify(p)).not.toMatch(/[$₹€£]|price/i);
  });

  it("formats token counts", () => {
    expect(formatTokens(400_000)).toBe("400k");
    expect(formatTokens(4_000_000)).toBe("4M");
    expect(formatTokens(12_000_000)).toBe("12M");
  });
});
