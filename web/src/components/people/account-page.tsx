"use client";

import { useMutation } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { Suspense, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, unwrap } from "@/lib/api/client";
import { useSession } from "@/lib/queries";
import { SsoPanel, useMySso } from "./sso-panel";

const MIN_PASSWORD = 12;

/** One's own account: who they are signed in as, and changing their password. */
export function AccountPage() {
  const user = useSession().data?.user;
  const sso = useMySso();
  const passwordless = user != null && sso.data?.has_password === false;
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const change = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/me/password", { body: { current, new: next } })),
    onSuccess: () => {
      toast.success("Password changed. Your other sessions have ended.");
      setCurrent("");
      setNext("");
    },
    onError: (error) => toast.error(error.message),
  });
  const short = next.length > 0 && next.length < MIN_PASSWORD;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!short) change.mutate();
  }

  if (!user) {
    return (
      <main className="mx-auto w-full max-w-xl flex-1 px-4 py-16 text-sm text-muted-foreground sm:px-6">
        This install signs in with a shared password, so there is no personal account.
      </main>
    );
  }
  return (
    <main className="mx-auto w-full max-w-xl flex-1 space-y-8 px-4 py-6 sm:px-6">
      <div>
        <h1 className="text-lg font-semibold tracking-tight">{user.name}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {user.email} · <span className="capitalize">{user.role}</span>
        </p>
      </div>
      <Suspense>
        <SsoPanel />
      </Suspense>
      {sso.isPending ? null : passwordless ? (
        <section className="space-y-2" aria-labelledby="password-heading">
          <h2 id="password-heading" className="text-sm font-semibold">
            Password
          </h2>
          <p className="text-sm text-muted-foreground">
            You sign in with {sso.data?.label ?? "single sign-on"} and have no password. An admin
            can send you a reset link if you want one.
          </p>
        </section>
      ) : (
        <form onSubmit={submit} className="space-y-4" aria-labelledby="password-heading">
          <h2 id="password-heading" className="text-sm font-semibold">
            Change password
          </h2>
          <div className="space-y-1.5">
            <Label htmlFor="current">Current password</Label>
            <Input
              id="current"
              type="password"
              autoComplete="current-password"
              required
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
              className="h-9 max-w-sm"
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="next">New password</Label>
            <Input
              id="next"
              type="password"
              autoComplete="new-password"
              required
              value={next}
              onChange={(event) => setNext(event.target.value)}
              aria-invalid={short ? true : undefined}
              className="h-9 max-w-sm"
            />
            <p className={short ? "text-[13px] text-destructive" : "text-xs text-muted-foreground"}>
              At least {MIN_PASSWORD} characters.
            </p>
          </div>
          <Button type="submit" size="sm" disabled={change.isPending || !current || !next || short}>
            {change.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            Change password
          </Button>
        </form>
      )}
    </main>
  );
}
