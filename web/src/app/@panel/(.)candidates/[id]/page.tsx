import { Suspense } from "react";
import { CandidatePanel } from "@/components/candidates/candidate-panel";

/** A candidate opened from the list, intercepted to show over it. */
export default function CandidatePanelRoute() {
  return (
    <Suspense>
      <CandidatePanel />
    </Suspense>
  );
}
