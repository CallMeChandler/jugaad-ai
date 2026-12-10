// HTTP front-end for the limiter (synthetic fixture code).
import { createServer } from "node:http";

type Check = (key: string) => Promise<boolean>;

export function startServer(check: Check, port = 8080) {
  return createServer(async (req, res) => {
    const key = req.headers["x-client-id"];
    if (typeof key !== "string" || key.length === 0) {
      res.writeHead(400).end("missing x-client-id");
      return;
    }
    const allowed = await check(key);
    res.writeHead(allowed ? 200 : 429).end(allowed ? "ok" : "slow down");
  }).listen(port);
}
