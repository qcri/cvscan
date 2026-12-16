"use client";

import { useParams } from "next/navigation";
import { CandidateView } from "./candidate-view";

export function CandidatePage() {
  const { id } = useParams<{ id: string }>();
  return (
    <main className="mx-auto w-full max-w-[1000px] flex-1 bg-popover md:my-4 md:rounded-lg md:border">
      <CandidateView id={decodeURIComponent(id)} mode="page" />
    </main>
  );
}
