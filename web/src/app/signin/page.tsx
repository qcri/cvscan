import { connection } from "next/server";
import { Suspense } from "react";
import { SignInForm } from "@/components/signin-form";
import { accountsOn, ssoLabel } from "@/lib/server/accounts";

export const metadata = { title: "Sign in · cvscan" };

/** Which form: asked of the API per request, since creating the first admin switches it. */
async function Form() {
  await connection();
  const accounts = await accountsOn();
  return <SignInForm accounts={accounts} sso={accounts ? await ssoLabel() : null} />;
}

export default function SignInPage() {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-16">
      <div className="w-full max-w-[22rem]">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">cvscan</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Rank and search candidates on what their CVs actually say.
          </p>
        </div>
        <Suspense>
          <Form />
        </Suspense>
      </div>
    </main>
  );
}
