import { AppShell } from "@/components/app-shell";
import { RetentionPage } from "@/components/people/retention-page";

export const metadata = { title: "Data retention · cvscan" };

export default function Retention() {
  return (
    <AppShell>
      <RetentionPage />
    </AppShell>
  );
}
