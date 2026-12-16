import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { LibraryPage } from "@/components/library/library-page";

export default function Library() {
  return (
    <AppShell>
      <Suspense>
        <LibraryPage />
      </Suspense>
    </AppShell>
  );
}
