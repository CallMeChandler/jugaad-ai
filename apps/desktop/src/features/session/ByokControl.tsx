/**
 * Attach the user's own key (saved in the OS keyring) to this session only.
 * Shown only when the server accepts personal keys and one is saved. The key is
 * read from the keyring at the moment of the click and sent once; the server
 * keeps it in this session's memory and drops it when the session ends.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import { Badge } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import { describeNativeError, isTauri, native, type KeyProvider } from "../../lib/native";

const LABEL: Record<KeyProvider, string> = { openai: "OpenAI", anthropic: "Anthropic" };

export function ByokControl({ sessionId }: { sessionId: string }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const accepted = (me.data?.features.byok ?? []) as KeyProvider[];
  const keys = useQuery({
    queryKey: ["byok-keys"],
    queryFn: native.byokKeyStatus,
    enabled: isTauri() && accepted.length > 0,
    retry: false,
  });
  const status = useQuery({
    queryKey: ["byok", sessionId],
    queryFn: () => api.byokStatus(sessionId),
    enabled: accepted.length > 0,
    retry: false,
  });
  const attach = useMutation({
    mutationFn: async (provider: KeyProvider) => {
      let key: string;
      try {
        key = await native.byokKeyRead(provider);
      } catch (e) {
        throw new Error(describeNativeError(e), { cause: e });
      }
      return api.byokAttach(sessionId, provider, key);
    },
    onSuccess: (d) => {
      setError(null);
      qc.setQueryData(["byok", sessionId], d);
    },
    onError: (e) => setError(e instanceof Error ? e.message : describeError(e)),
  });
  const detach = useMutation({
    mutationFn: () => api.byokDetach(sessionId),
    onSuccess: (d) => qc.setQueryData(["byok", sessionId], d),
    onError: (e) => setError(describeError(e)),
  });

  const usable = (keys.data?.saved ?? []).filter((p) => accepted.includes(p));
  const inUse = status.data?.provider ?? null;
  if (!inUse && usable.length === 0) return null;
  return (
    <div className="flex items-center gap-2">
      {inUse ? (
        <>
          <Badge tone="info" title="Answers in this session use your own API key">
            <KeyRound className="h-3 w-3" aria-hidden /> Your {LABEL[inUse]} key
          </Badge>
          <Button
            size="sm"
            variant="ghost"
            disabled={detach.isPending}
            onClick={() => detach.mutate()}
          >
            Stop using
          </Button>
        </>
      ) : (
        usable.map((p) => (
          <Button
            key={p}
            size="sm"
            variant="ghost"
            disabled={attach.isPending}
            onClick={() => attach.mutate(p)}
            title="Send your saved key to the server for this session only"
          >
            <KeyRound className="h-4 w-4" aria-hidden /> Use my {LABEL[p]} key
          </Button>
        ))
      )}
      {error ? (
        <span role="alert" className="text-xs text-danger">
          {error}
        </span>
      ) : null}
    </div>
  );
}
