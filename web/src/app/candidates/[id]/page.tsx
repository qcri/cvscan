import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { CandidatePage } from "@/components/candidates/candidate-page";

/** A candidate as a page of its own: direct links, a reload, and "Open as a full page". */
export default function CandidateRoute() {
  return (
    <AppShell>
      <Suspense>
        <CandidatePage />
      </Suspense>
    </AppShell>
  );
}
