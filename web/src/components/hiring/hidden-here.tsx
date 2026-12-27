"use client";

import { ArrowRight, EyeOff, ShieldAlert, ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { Notice } from "@/components/candidates/states";
import { Button } from "@/components/ui/button";
import { ApiError, type Hidden } from "@/lib/api/client";

const TITLES: Record<Hidden["why"], string> = {
  evaluating: "Hidden while you evaluate this candidate",
  declare: "Declare a conflict of interest first",
  conflict: "Not shown: conflict of interest",
  chat: "The assistant is off for you for now",
};

/** The refusal behind `error`, when it is one of these; otherwise null. */
export function hiddenFrom(error: unknown): Hidden | null {
  return error instanceof ApiError ? error.hidden : null;
}

/**
 * Why cvscan keeps a candidate's record -- or the assistant -- from this person: their part in a
 * hiring case. Says why in the API's own words, and where to go instead when there is somewhere.
 */
export function HiddenHere({ error }: { error: ApiError }) {
  const hidden = error.hidden;
  if (!hidden) return null;
  const icon =
    hidden.why === "conflict" ? (
      <ShieldAlert />
    ) : hidden.why === "declare" ? (
      <ShieldQuestion />
    ) : (
      <EyeOff />
    );
  const action = hidden.caseId ? (
    <Button variant="outline" asChild>
      <Link href={`/cases/${hidden.caseId}`}>
        {hidden.why === "declare" ? "Declare in the case" : "Open the case"}
        <ArrowRight data-icon="inline-end" />
      </Link>
    </Button>
  ) : hidden.why === "chat" ? (
    <Button variant="outline" asChild>
      <Link href="/cases">Go to your cases</Link>
    </Button>
  ) : undefined;
  return (
    <Notice icon={icon} title={TITLES[hidden.why]} action={action}>
      {error.message}
    </Notice>
  );
}
