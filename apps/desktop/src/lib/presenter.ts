import { Channel, invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export interface PresenterFrame {
  question: string | null;
  answer: {
    markdown: string;
    status: "streaming" | "completed" | "cancelled" | "failed";
    model_label: string;
    is_mock: boolean;
    /** Short failure reason when status is "failed". */
    error: string | null;
  } | null;
}

export interface PresenterSnapshot {
  revision: number;
  frame: PresenterFrame;
  privacy_preview?: boolean;
}

export interface PresenterPrivacyCapability {
  support: "native" | "manual" | "unsupported";
  reason: string;
}

interface PresenterClosed {
  session_id: string;
}

export const presenterSnapshot = () => invoke<PresenterSnapshot | null>("presenter_snapshot");

export async function onPresenterUpdate(
  receive: (snapshot: PresenterSnapshot) => void,
  onError?: (error: unknown) => void,
) {
  let active = true;
  let pulling = false;
  let newestRevision = 0;
  let processedRevision = 0;

  async function pull() {
    if (!active || pulling || processedRevision >= newestRevision) return;
    pulling = true;
    const requested = newestRevision;
    try {
      const snapshot = await presenterSnapshot();
      if (active) {
        if (snapshot) {
          processedRevision = Math.max(processedRevision, snapshot.revision);
          receive(snapshot);
        } else {
          receive({ revision: requested, frame: { question: null, answer: null } });
        }
      }
    } catch (error) {
      if (active) onError?.(error);
    } finally {
      processedRevision = Math.max(processedRevision, requested);
      pulling = false;
      void pull();
    }
  }

  const onFrame = new Channel<{ revision: number }>(({ revision }) => {
    newestRevision = Math.max(newestRevision, revision);
    void pull();
  });
  const unsubscribe = () => {
    active = false;
    onFrame.onmessage = () => undefined;
  };
  try {
    await invoke<null>("presenter_subscribe", { onFrame });
    return unsubscribe;
  } catch (error) {
    unsubscribe();
    throw error;
  }
}

export const presenterOpen = (sessionId: string, frame: PresenterFrame) =>
  invoke<null>("presenter_open", { sessionId, frame });

export const presenterPrivacyCapability = () =>
  invoke<PresenterPrivacyCapability>("presenter_privacy_capability");

export const presenterOpenPrivate = (sessionId: string) =>
  invoke<PresenterPrivacyCapability>("presenter_open_private", {
    sessionId,
    organizerApproved: true,
  });

export const presenterVerifyPrivacy = (sessionId: string) =>
  invoke<null>("presenter_verify_privacy", { sessionId });

export const presenterRedact = (sessionId: string) =>
  invoke<null>("presenter_redact", { sessionId });

export const presenterUpdate = (sessionId: string, frame: PresenterFrame) =>
  invoke<boolean>("presenter_update", { sessionId, frame });

export const presenterClose = (sessionId: string) => invoke<null>("presenter_close", { sessionId });

export const onPresenterClosed = (receive: (event: PresenterClosed) => void) =>
  listen<PresenterClosed>("presenter://closed", ({ payload }) => receive(payload));
