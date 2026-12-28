import { Suspense } from "react";
import { connection } from "next/server";
import { InviteForm } from "@/components/invite-form";
import { ssoLabel } from "@/lib/server/accounts";

export const metadata = { title: "Your account · cvscan" };

/** The token is only known per request, so it is read inside Suspense; the frame prerenders. */
async function Form({ params }: { params: PageProps<"/invite/[token]">["params"] }) {
  const { token } = await params;
  await connection();
  return <InviteForm token={token} sso={await ssoLabel()} />;
}

export default function InvitePage({ params }: PageProps<"/invite/[token]">) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-16">
      <div className="w-full max-w-[24rem]">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">cvscan</h1>
          <p className="mt-1 text-sm text-muted-foreground">Your account.</p>
        </div>
        <Suspense>
          <Form params={params} />
        </Suspense>
      </div>
    </main>
  );
}
