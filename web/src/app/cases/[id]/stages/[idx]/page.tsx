import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { StagePage } from "@/components/hiring/stage-page";

export const metadata = { title: "Stage · cvscan" };

export default function StageRoute() {
  return (
    <AppShell>
      {/* The case and stage are read from the URL, which only exists per request. */}
      <Suspense>
        <StagePage />
      </Suspense>
    </AppShell>
  );
}
