"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Page } from "@/components/Site";
import { api, API_URL, describeError } from "@/lib/api";

export default function SignIn() {
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  return (
    <Page title="Sign in">
      <div className="rounded-2xl border border-line bg-surface p-6">
        {me.isLoading ? (
          <p className="text-muted">Checking the API at {API_URL}…</p>
        ) : me.data?.auth === "mock" ? (
          <>
            <h2 className="font-semibold">Local development sign-in</h2>
            <p className="mt-2 text-sm text-muted">
              The API at {API_URL} is running in local mock-auth mode, which is only possible on
              this machine. You will act as{" "}
              <strong className="text-fg">{me.data.display_name}</strong>, a synthetic demo account.
            </p>
            <Link
              href="/app"
              className="mt-5 inline-block rounded-lg bg-accent px-4 py-2 font-semibold text-accent-fg hover:opacity-90"
            >
              Continue to dashboard
            </Link>
          </>
        ) : (
          <>
            <h2 className="font-semibold">Hosted sign-in is not available yet</h2>
            <p className="mt-2 text-sm text-muted">
              This build has no identity provider configured, so there is no way to sign in to a
              hosted account.
              {me.isError ? ` (${describeError(me.error)})` : null}
            </p>
          </>
        )}
      </div>
    </Page>
  );
}
