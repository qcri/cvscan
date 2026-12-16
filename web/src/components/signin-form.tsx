"use client";

import { ArrowRight, LoaderCircle } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/**
 * Only a place on this site, so a crafted link cannot send someone elsewhere after signing in.
 * Parsed the way the browser will parse it, against this origin; anything with control characters
 * or a backslash (which URL parsing drops or turns into "/") is refused outright.
 */
export function safeNext(next: string | null, origin: string): string {
  if (!next || !next.startsWith("/") || /[\u0000-\u001f\u007f\\]/.test(next)) return "/";
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return "/";
  }
  if (url.origin !== new URL(origin).origin) return "/";
  // Dot segments can collapse into "//host" ("/a/..//evil.example"), which the router would
  // read as another site: what is returned must itself be a plain path.
  if (url.pathname.startsWith("//") || url.pathname.startsWith("/\\")) return "/";
  return url.pathname + url.search + url.hash;
}

export function SignInForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/session", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (response.ok) {
        router.replace(safeNext(params.get("next"), window.location.origin));
        router.refresh();
        return;
      }
      const body = (await response.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail ?? "Signing in failed.");
    } catch {
      setError("The server could not be reached.");
    }
    setBusy(false);
  }

  return (
    <form
      onSubmit={submit}
      className="space-y-4 rounded-xl border bg-card p-5 shadow-[0_1px_2px_rgb(15_30_60/0.04)]"
    >
      {params.get("expired") === "1" && !error && (
        <p
          className="rounded-md bg-muted px-3 py-2 text-[13px] text-muted-foreground"
          role="status"
        >
          Your session ended. Sign in again to carry on where you were.
        </p>
      )}
      <div className="space-y-1.5">
        <Label htmlFor="password">Password</Label>
        <Input
          id="password"
          type="password"
          autoComplete="current-password"
          autoFocus
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "signin-error" : undefined}
          className="h-9"
        />
        {error && (
          <p id="signin-error" role="alert" className="text-[13px] text-destructive">
            {error}
          </p>
        )}
      </div>
      <Button type="submit" className="h-9 w-full" disabled={busy || !password}>
        {busy ? <LoaderCircle className="animate-spin" data-icon="inline-start" /> : null}
        Sign in
        {!busy && <ArrowRight data-icon="inline-end" />}
      </Button>
      <p className="text-center text-xs text-muted-foreground">
        One shared password for this deployment.
      </p>
    </form>
  );
}
