import { describe, expect, it } from "vitest";

import { withRequestId } from "./api";

describe("withRequestId", () => {
  it("adds the request ID to server errors only", () => {
    expect(withRequestId("Boom.", 503, "abc123")).toBe("Boom. (request ID abc123)");
    expect(withRequestId("Not found.", 404, "abc123")).toBe("Not found.");
    expect(withRequestId("Boom.", 500, null)).toBe("Boom.");
  });
});
