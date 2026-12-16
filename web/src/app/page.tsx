import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { CandidatesPage } from "@/components/candidates/candidates-page";
import { CardSkeletons } from "@/components/candidates/states";

export default function Home() {
  return (
    <AppShell>
      {/* The page reads its state from the URL, which only exists in the browser. */}
      <Suspense
        fallback={
          <div className="mx-auto w-full max-w-[1440px] px-4 py-6 sm:px-6">
            <CardSkeletons />
          </div>
        }
      >
        <CandidatesPage />
      </Suspense>
    </AppShell>
  );
}
