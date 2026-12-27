import { AppShell } from "@/components/app-shell";
import { UnitsPage } from "@/components/people/units-page";

export const metadata = { title: "Units · cvscan" };

export default function Units() {
  return (
    <AppShell>
      <UnitsPage />
    </AppShell>
  );
}
