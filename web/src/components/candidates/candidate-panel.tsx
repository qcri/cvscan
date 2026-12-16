"use client";

import { usePathname, useRouter } from "next/navigation";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { CandidateView } from "./candidate-view";

/**
 * A candidate opened from the list: the candidate's own route, drawn as a panel over the list so
 * the list keeps its scroll, filters and selection. Closing goes back, which returns focus to the
 * name that opened it. On a phone it fills the screen, like the page.
 */
export function CandidatePanel() {
  // From the address rather than the route's params, which do not follow Previous / Next: they
  // change the address in place (see CandidateView).
  const id = usePathname().split("/").pop() ?? "";
  const router = useRouter();
  return (
    <Sheet open onOpenChange={(open) => !open && router.back()}>
      <SheetContent
        side="right"
        showCloseButton={false}
        className="w-full gap-0 overflow-y-auto p-0 outline-none data-[side=right]:w-full data-[side=right]:md:max-w-[920px]"
        aria-labelledby="candidate-name"
        aria-describedby={undefined}
        data-testid="candidate-panel"
        tabIndex={-1}
        data-shortcuts
        // The panel itself takes focus, not its first button, whose tooltip would open on it.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement | null)?.focus();
        }}
      >
        <SheetTitle className="sr-only">Candidate</SheetTitle>
        <CandidateView id={decodeURIComponent(id)} mode="panel" onClose={() => router.back()} />
      </SheetContent>
    </Sheet>
  );
}
