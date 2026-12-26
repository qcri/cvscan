import { AppShell } from "@/components/app-shell";
import { CasesPage } from "@/components/hiring/cases-page";

export const metadata = { title: "Cases · cvscan" };

export default function Cases() {
  return (
    <AppShell>
      <CasesPage />
    </AppShell>
  );
}
