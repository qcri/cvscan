import { AppShell } from "@/components/app-shell";
import { TemplatesPage } from "@/components/hiring/templates-page";

export const metadata = { title: "Hiring templates · cvscan" };

export default function Templates() {
  return (
    <AppShell>
      <TemplatesPage />
    </AppShell>
  );
}
