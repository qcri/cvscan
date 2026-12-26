import { AppShell } from "@/components/app-shell";
import { AccountPage } from "@/components/people/account-page";

export const metadata = { title: "Your account · cvscan" };

export default function Account() {
  return (
    <AppShell>
      <AccountPage />
    </AppShell>
  );
}
