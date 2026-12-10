"use client";

import { useState, type ReactNode } from "react";

/** Two-step destructive button: first click arms, second confirms. Esc or blur disarms. */
export function ConfirmButton({
  onConfirm,
  children,
  confirmLabel,
  disabled,
}: {
  onConfirm: () => void;
  children: ReactNode;
  confirmLabel: string;
  disabled?: boolean;
}) {
  const [armed, setArmed] = useState(false);
  return (
    <button
      type="button"
      disabled={disabled}
      onBlur={() => setArmed(false)}
      onKeyDown={(e) => {
        if (e.key === "Escape") setArmed(false);
      }}
      onClick={() => {
        if (armed) {
          setArmed(false);
          onConfirm();
        } else setArmed(true);
      }}
      className={`rounded-lg border px-3 py-1.5 text-sm disabled:opacity-50 ${
        armed ? "border-danger bg-danger/15 font-medium text-danger" : "border-line hover:bg-raised"
      }`}
    >
      {armed ? confirmLabel : children}
    </button>
  );
}
