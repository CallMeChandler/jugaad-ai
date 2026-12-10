/**
 * Realtime client: ticket auth as the first message (never in the URL), validated
 * inbound events, heartbeat, periodic ack, and reconnect with jittered backoff that
 * resumes from the last acknowledged server sequence.
 */
import {
  makeClientEvent,
  parseServerEvent,
  type ClientEventType,
  type ClientPayload,
  type ServerEvent,
} from "@jugaad/contracts";

import { api, ApiError, NetworkError } from "./api";
import { wsUrl } from "./env";

export type ConnStatus =
  "idle" | "connecting" | "open" | "reconnecting" | "offline" | "refused" | "closed";

export interface RealtimeHandlers {
  onEvent: (e: ServerEvent) => void;
  onStatus: (status: ConnStatus, detail?: string) => void;
  getLastSeq: () => number;
}

const PING_MS = 15_000;
const ACK_MS = 5_000;
const MAX_BACKOFF_MS = 10_000;
const REFUSE_CODES: Record<number, string> = {
  4403: "This app origin is not allowed by the server.",
  4409: "This session cannot be connected (ended or preparation-only).",
  4429: "Too many messages — the connection was rate limited.",
};

export class NotConnectedError extends Error {
  constructor() {
    super("Not connected to the session.");
  }
}

export class RealtimeClient {
  private ws: WebSocket | null = null;
  private seq = 0;
  private attempts = 0;
  private closedByUser = false;
  private timers: ReturnType<typeof setInterval>[] = [];
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private status: ConnStatus = "idle";

  constructor(
    private readonly sessionId: string,
    private readonly handlers: RealtimeHandlers,
  ) {}

  get connected(): boolean {
    return this.status === "open";
  }

  private setStatus(status: ConnStatus, detail?: string): void {
    this.status = status;
    this.handlers.onStatus(status, detail);
  }

  async connect(): Promise<void> {
    this.closedByUser = false;
    this.setStatus(this.attempts === 0 ? "connecting" : "reconnecting");
    let ticket: string;
    let path: string;
    try {
      const t = await api.connect(this.sessionId);
      ticket = t.ticket;
      path = t.ws_path;
    } catch (err) {
      if (err instanceof NetworkError || (err instanceof ApiError && err.retryable)) {
        this.setStatus("offline", "Backend unreachable — retrying.");
        this.scheduleReconnect();
      } else {
        this.setStatus("refused", err instanceof ApiError ? err.message : "Connection refused.");
      }
      return;
    }
    if (this.closedByUser) return;
    const ws = new WebSocket(wsUrl(path));
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => {
      const last = this.handlers.getLastSeq();
      this.sendRaw("session.auth", last > 0 ? { ticket, last_server_seq: last } : { ticket });
    };
    ws.onmessage = (msg) => {
      if (typeof msg.data !== "string") return;
      let json: unknown;
      try {
        json = JSON.parse(msg.data);
      } catch {
        return;
      }
      const event = parseServerEvent(json);
      if (event === null) {
        console.warn("Dropped an invalid server event (contract mismatch).");
        return;
      }
      if (this.status !== "open") {
        this.attempts = 0;
        this.setStatus("open");
        this.startTimers();
      }
      this.handlers.onEvent(event);
    };
    ws.onclose = (e) => {
      this.stopTimers();
      this.ws = null;
      if (this.closedByUser) {
        this.setStatus("closed");
        return;
      }
      const refused = REFUSE_CODES[e.code];
      if (refused) {
        this.setStatus("refused", refused);
        return;
      }
      this.setStatus("reconnecting", "Connection lost — reconnecting…");
      this.scheduleReconnect();
    };
  }

  private scheduleReconnect(): void {
    if (this.closedByUser || this.reconnectTimer) return;
    this.attempts += 1;
    const base = Math.min(MAX_BACKOFF_MS, 500 * 2 ** Math.min(this.attempts - 1, 5));
    const delay = base / 2 + Math.random() * (base / 2);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delay);
  }

  private startTimers(): void {
    this.stopTimers();
    this.timers.push(setInterval(() => this.trySend("ping", {}), PING_MS));
    this.timers.push(
      setInterval(() => {
        const last = this.handlers.getLastSeq();
        if (last > 0) this.trySend("session.ack", { last_server_seq: last });
      }, ACK_MS),
    );
  }

  private stopTimers(): void {
    for (const t of this.timers) clearInterval(t);
    this.timers = [];
  }

  private sendRaw<T extends ClientEventType>(type: T, payload: ClientPayload<T>): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) throw new NotConnectedError();
    this.seq += 1;
    this.ws.send(JSON.stringify(makeClientEvent(type, this.sessionId, this.seq, payload)));
  }

  /** Send a validated command; throws NotConnectedError while offline (never queued silently). */
  send<T extends ClientEventType>(type: T, payload: ClientPayload<T>): void {
    if (this.status !== "open") throw new NotConnectedError();
    this.sendRaw(type, payload);
  }

  private trySend<T extends ClientEventType>(type: T, payload: ClientPayload<T>): void {
    try {
      this.sendRaw(type, payload);
    } catch {
      /* heartbeat while closing — ignore */
    }
  }

  close(): void {
    this.closedByUser = true;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.stopTimers();
    this.ws?.close(1000);
    this.ws = null;
    this.setStatus("closed");
  }
}
