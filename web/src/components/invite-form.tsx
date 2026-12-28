"use client";

import { LoaderCircle } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { OrDivider, SsoButton } from "@/components/sso-button";
import { ssoMessage } from "@/lib/sso";

const ROLE_WORDS: Record<string, string> = {
  admin: "an admin: you will manage people and use every part of cvscan",
  staff: "staff: you will see candidates, search and shortlist",
  member: "a member: you will see what you are assigned to evaluate",
};

/** The shortest password the API accepts; checked there too. */
const MIN_PASSWORD = 12;

type Link = { kind: "invite" | "reset"; email: string; role: string; name?: string | null };

/** Use a link. An invite: a name and a password of one's own; the email comes with it. A reset
 * link: a new password for the account it was made for. */
export function InviteForm({ token, sso = null }: { token: string; sso?: string | null }) {
  const params = useSearchParams();
  const ssoProblem = ssoMessage(params.get("sso"));
  const [invite, setInvite] = useState<Link | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch(`/api/invite/${encodeURIComponent(token)}`)
      .then(async (response) => {
        const body = (await response.json().catch(() => ({}))) as Partial<Link> & {
          detail?: string;
        };
        if (response.ok && body.email && body.role)
          setInvite({
            kind: body.kind === "reset" ? "reset" : "invite",
            email: body.email,
            role: body.role,
            name: body.name,
          });
        else setProblem(body.detail ?? "This link cannot be used.");
      })
      .catch(() => setProblem("The server could not be reached."));
  }, [token]);

  const reset = invite?.kind === "reset";
  const mismatch = again.length > 0 && again !== password;
  const short = password.length > 0 && password.length < MIN_PASSWORD;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (mismatch || short) return;
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`/api/invite/${encodeURIComponent(token)}`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(reset ? { password } : { name, password }),
      });
      if (response.ok) {
        // A full load: the shell learns who is signed in from scratch.
        window.location.replace("/");
        return;
      }
      const body = (await response.json().catch(() => ({}))) as { detail?: string };
      setError(
        body.detail ?? (reset ? "Setting the password failed." : "Setting up the account failed."),
      );
    } catch {
      setError("The server could not be reached.");
    }
    setBusy(false);
  }

  if (problem) {
    return (
      <div className="rounded-xl border bg-card p-5 text-sm" role="alert">
        <p className="font-medium">This link cannot be used</p>
        <p className="mt-1 text-muted-foreground">{problem} Ask whoever sent it for a new link.</p>
      </div>
    );
  }
  if (!invite) {
    return (
      <div className="flex justify-center p-8 text-muted-foreground" role="status">
        <LoaderCircle className="animate-spin" aria-label="Checking the link" />
      </div>
    );
  }
  return (
    <form
      onSubmit={submit}
      className="space-y-4 rounded-xl border bg-card p-5 shadow-[0_1px_2px_rgb(15_30_60/0.04)]"
    >
      {reset ? (
        <p className="text-[13px] text-muted-foreground">
          {sso ? "This link is for" : "Choose a new password for"}{" "}
          <span className="font-medium text-foreground">{invite.name ?? invite.email}</span> (
          {invite.email}).
          {sso ? "" : " Every place you are signed in will be signed out."}
        </p>
      ) : (
        <p className="text-[13px] text-muted-foreground">
          You are joining as {ROLE_WORDS[invite.role] ?? invite.role}. You will sign in as{" "}
          <span className="font-medium text-foreground">{invite.email}</span>.
        </p>
      )}
      {ssoProblem && !error && (
        <p
          role="alert"
          className="rounded-md bg-destructive/10 px-3 py-2 text-[13px] text-destructive"
        >
          {ssoProblem}
        </p>
      )}
      {sso && (
        <>
          <SsoButton
            label={sso}
            purpose="invite"
            token={token}
            variant="default"
            text={reset ? `Link ${sso} and sign in` : `Join with ${sso}`}
          />
          <p className="text-xs text-muted-foreground">
            {reset
              ? `Sign in with ${sso} from now on. Your password stays as it is.`
              : `Sign in with ${sso} instead of a password. Your name comes from there.`}
          </p>
          <OrDivider text={reset ? "or choose a new password" : "or choose a password"} />
        </>
      )}
      {!reset && (
        <div className="space-y-1.5">
          <Label htmlFor="name">Your name</Label>
          <Input
            id="name"
            autoComplete="name"
            autoFocus={!sso}
            required
            maxLength={200}
            value={name}
            onChange={(event) => setName(event.target.value)}
            className="h-9"
          />
        </div>
      )}
      <div className="space-y-1.5">
        <Label htmlFor="new-password">{reset ? "New password" : "Password"}</Label>
        <Input
          id="new-password"
          type="password"
          autoComplete="new-password"
          autoFocus={reset && !sso}
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={short ? true : undefined}
          aria-describedby="password-hint"
          className="h-9"
        />
        <p
          id="password-hint"
          className={short ? "text-[13px] text-destructive" : "text-xs text-muted-foreground"}
        >
          At least {MIN_PASSWORD} characters. A short sentence works well.
          {reset && sso ? " Every place you are signed in will be signed out." : ""}
        </p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="again">Password again</Label>
        <Input
          id="again"
          type="password"
          autoComplete="new-password"
          required
          value={again}
          onChange={(event) => setAgain(event.target.value)}
          aria-invalid={mismatch ? true : undefined}
          className="h-9"
        />
        {mismatch && <p className="text-[13px] text-destructive">The two passwords differ.</p>}
      </div>
      {error && (
        <p role="alert" className="text-[13px] text-destructive">
          {error}
        </p>
      )}
      <Button
        type="submit"
        className="h-9 w-full"
        disabled={busy || (!reset && !name.trim()) || !password || mismatch || short}
      >
        {busy ? <LoaderCircle className="animate-spin" data-icon="inline-start" /> : null}
        {reset ? "Set password and sign in" : "Create account and sign in"}
      </Button>
    </form>
  );
}
