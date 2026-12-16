import { Suspense } from "react";
import { SignInForm } from "@/components/signin-form";

export const metadata = { title: "Sign in · cvscan" };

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
          <SignInForm />
        </Suspense>
      </div>
    </main>
  );
}
