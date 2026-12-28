"use client";

import { KeyRound, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { startSso, type SsoPurpose } from "@/lib/sso";

/**
 * "Continue with <provider>". Stays busy while the browser leaves for the provider; says why if it
 * could not start.
 */
export function SsoButton({
  label,
  purpose,
  next,
  token,
  text,
  variant = "outline",
  className = "h-9 w-full",
  onError,
}: {
  label: string;
  purpose: SsoPurpose;
  next?: string | null;
  token?: string;
  /** Instead of "Continue with <label>". */
  text?: string;
  variant?: "outline" | "default" | "secondary";
  className?: string;
  /** Where the reason goes when it could not start; shown under the button if not given. */
  onError?: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Back from the provider without finishing: a page restored from the back-forward cache keeps
  // its state, so the button would stay busy for good.
  useEffect(() => {
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) setBusy(false);
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);

  async function go() {
    setBusy(true);
    setError(null);
    const problem = await startSso(purpose, { next, token });
    if (problem) {
      setBusy(false);
      if (onError) onError(problem);
      else setError(problem);
    }
  }

  return (
    <div className="space-y-1.5">
      <Button type="button" variant={variant} className={className} disabled={busy} onClick={go}>
        {busy ? (
          <LoaderCircle className="animate-spin" data-icon="inline-start" />
        ) : (
          <KeyRound data-icon="inline-start" />
        )}
        {text ?? `Continue with ${label}`}
      </Button>
      {error && (
        <p role="alert" className="text-[13px] text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

/** The rule between single sign-on and the form below it. */
export function OrDivider({ text = "or" }: { text?: string }) {
  return (
    <div className="flex items-center gap-3 text-xs text-muted-foreground" aria-hidden="true">
      <span className="h-px flex-1 bg-border" />
      {text}
      <span className="h-px flex-1 bg-border" />
    </div>
  );
}
