"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LoaderCircle } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { SsoButton } from "@/components/sso-button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import { ssoMessage } from "@/lib/sso";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

/** Your single sign-on logins and whether you have a password: shared with the password form. */
export function useMySso() {
  return useQuery({
    queryKey: ["me", "sso"],
    queryFn: async () => unwrap(await api.GET("/me/sso")),
  });
}

/**
 * The "Single sign-on" panel of Your account: the linked login with Unlink, or a Link button. Says
 * how a link attempt ended when the provider sends the browser back here.
 */
export function SsoPanel() {
  const mine = useMySso();
  const queryClient = useQueryClient();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [asking, setAsking] = useState(false);
  // How a link attempt ended, when the provider sent the browser back here: read once, said once,
  // then dropped from the address so a reload does not say it again.
  const [arrived] = useState(() => params.get("sso"));
  const [linkedId] = useState(() => params.get("login"));
  const told = useRef(false);
  // This attempt's login among this account's: another tab may have switched accounts meanwhile.
  const linkedHere = Boolean(linkedId && mine.data?.logins.some((login) => login.id === linkedId));
  const problem =
    arrived === "linked"
      ? mine.isFetched && !linkedHere
        ? ssoMessage("linked_other")
        : null
      : ssoMessage(arrived);
  const linkedNow = linkedHere;
  useEffect(() => {
    if (!arrived || told.current) return;
    // "Linked" is said only once the account's logins confirm it.
    if (arrived === "linked" && !mine.isFetched) return;
    told.current = true;
    if (arrived === "linked" && linkedNow)
      toast.success("Linked. You can sign in with it from now on.");
    router.replace(pathname, { scroll: false });
  }, [arrived, linkedNow, mine.isFetched, pathname, router]);

  const unlink = useMutation({
    mutationFn: async (id: string) =>
      unwrap(await api.DELETE("/me/sso/{identity_id}", { params: { path: { identity_id: id } } })),
    onSuccess: () => {
      setAsking(false);
      toast.success("Unlinked. Your other sessions have ended.");
      void queryClient.invalidateQueries({ queryKey: ["me", "sso"] });
    },
    onError: (error) => {
      setAsking(false);
      toast.error(error.message);
    },
  });

  const data = mine.data;
  if (!data || (!data.label && data.logins.length === 0)) return null;
  const login = data.logins[0];
  const label = data.label ?? "single sign-on";

  return (
    <section className="space-y-3" aria-labelledby="sso-heading">
      <h2 id="sso-heading" className="text-sm font-semibold">
        Single sign-on
      </h2>
      {problem && (
        <p
          role="alert"
          className="rounded-md bg-destructive/10 px-3 py-2 text-[13px] text-destructive"
        >
          {problem}
        </p>
      )}
      {login ? (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-card px-4 py-3">
          <KeyRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div className="min-w-0 flex-1 text-sm">
            <p className="font-medium">
              {label}
              {login.email && (
                <span className="font-normal text-muted-foreground"> · {login.email}</span>
              )}
            </p>
            <p className="text-xs text-muted-foreground">
              Linked {day(login.linked_at)}
              {login.last_used_at ? ` · last used ${day(login.last_used_at)}` : " · not used yet"}
            </p>
          </div>
          <Button
            variant="outline"
            size="sm"
            disabled={!data.has_password}
            onClick={() => setAsking(true)}
          >
            Unlink
          </Button>
          {!data.has_password && (
            <p className="w-full text-xs text-muted-foreground">
              Your only way to sign in, so it stays linked until you have a password.
            </p>
          )}
        </div>
      ) : data.label ? (
        <div className="space-y-3 rounded-lg border bg-card px-4 py-3">
          <p className="text-sm text-muted-foreground">
            Sign in with your {data.label} login instead of typing your password. Your password
            keeps working too.
          </p>
          <SsoButton
            label={data.label}
            purpose="link"
            next="/account"
            text={`Link ${data.label}`}
            className="h-8"
          />
        </div>
      ) : null}
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Unlink {label}?</AlertDialogTitle>
            <AlertDialogDescription>
              You will sign in with your email and password. Every other place you are signed in
              will be signed out; this browser stays signed in.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              disabled={unlink.isPending}
              onClick={(event) => {
                event.preventDefault();
                if (login) unlink.mutate(login.id);
              }}
            >
              {unlink.isPending && (
                <LoaderCircle className="animate-spin" data-icon="inline-start" />
              )}
              Unlink
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
