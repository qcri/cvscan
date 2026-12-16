import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { ConversationsPage } from "@/components/conversations/conversations-page";

export default function Conversations() {
  return (
    <AppShell>
      <Suspense>
        <ConversationsPage />
      </Suspense>
    </AppShell>
  );
}
