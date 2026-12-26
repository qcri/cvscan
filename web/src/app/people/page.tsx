import { AppShell } from "@/components/app-shell";
import { PeoplePage } from "@/components/people/people-page";

export const metadata = { title: "People · cvscan" };

export default function People() {
  return (
    <AppShell>
      <PeoplePage />
    </AppShell>
  );
}
