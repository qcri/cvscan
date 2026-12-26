import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { CasePage } from "@/components/hiring/case-page";

export const metadata = { title: "Case · cvscan" };

export default function CaseRoute() {
  return (
    <AppShell>
      {/* The case's id is read from the URL, which only exists per request. */}
      <Suspense>
        <CasePage />
      </Suspense>
    </AppShell>
  );
}
