"use client";

import { ArrowRight, LoaderCircle } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { OrDivider, SsoButton } from "@/components/sso-button";
import { safeNext, ssoMessage } from "@/lib/sso";

export { safeNext };

/**
 * `accounts`: sign in with an email and a password of one's own, not the deployment's shared one.
 * `sso`: with accounts, the single sign-on provider's name, offered first.
 */
export function SignInForm({
  accounts = false,
  sso = null,
}: {
  accounts?: boolean;
  sso?: string | null;
}) {
  const params = useSearchParams();
  const ssoProblem = accounts ? ssoMessage(params.get("sso")) : null;
  const [email, setEmail] = useState("");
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
        body: JSON.stringify(accounts ? { email, password } : { password }),
      });
      if (response.ok) {
        // A full load, not a client navigation: the page's cache may hold what the last person in
        // this browser saw, and who is signed in is learned afresh.
        window.location.replace(safeNext(params.get("next"), window.location.origin));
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
      {ssoProblem && !error && (
        <p
          role="alert"
          className="rounded-md bg-destructive/10 px-3 py-2 text-[13px] text-destructive"
        >
          {ssoProblem}
        </p>
      )}
      {accounts && sso && (
        <>
          <SsoButton label={sso} purpose="signin" next={params.get("next")} variant="default" />
          <OrDivider text="or with your email" />
        </>
      )}
      {params.get("expired") === "1" && !error && !ssoProblem && (
        <p
          className="rounded-md bg-muted px-3 py-2 text-[13px] text-muted-foreground"
          role="status"
        >
          Your session ended. Sign in again to carry on where you were.
        </p>
      )}
      {accounts && (
        <div className="space-y-1.5">
          <Label htmlFor="email">Email</Label>
          <Input
            id="email"
            type="email"
            autoComplete="username"
            autoFocus={!sso}
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="h-9"
          />
        </div>
      )}
      <div className="space-y-1.5">
        <Label htmlFor="password">Password</Label>
        <Input
          id="password"
          type="password"
          autoComplete="current-password"
          autoFocus={!accounts}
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
      <Button
        type="submit"
        variant={accounts && sso ? "outline" : "default"}
        className="h-9 w-full"
        disabled={busy || !password || (accounts && !email)}
      >
        {busy ? <LoaderCircle className="animate-spin" data-icon="inline-start" /> : null}
        Sign in
        {!busy && <ArrowRight data-icon="inline-end" />}
      </Button>
      <p className="text-center text-xs text-muted-foreground">
        {accounts
          ? "No account yet? Ask an admin for an invite link."
          : "One shared password for this deployment."}
      </p>
    </form>
  );
}
