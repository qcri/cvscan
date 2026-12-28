import { AppShell } from "@/components/app-shell";
import { RecordsPage } from "@/components/people/records-page";

export const metadata = { title: "Holds & erasures · cvscan" };

export default function Records() {
  return (
    <AppShell>
      <RecordsPage />
    </AppShell>
  );
}
