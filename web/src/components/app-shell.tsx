"use client";

import { Library, LogOut, MessagesSquare, Users, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, type CSSProperties, type ReactNode } from "react";
import { cn } from "cn";
import { IconButton } from "@/components/icon-button";
import { BANNER_HEIGHT, DemoBanner } from "@/components/demo";
import { JobsIndicator } from "@/components/jobs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useAuthRequired, useDemo } from "@/lib/queries";

const SECTIONS: {
  href: string;
  label: string;
  icon: LucideIcon;
  match: (path: string) => boolean;
}[] = [
  {
    href: "/",
    label: "Candidates",
    icon: Users,
    match: (path: string) => path === "/" || path.startsWith("/candidates"),
  },
  {
    href: "/library",
    label: "Library",
    icon: Library,
    match: (path: string) => path.startsWith("/library"),
  },
  {
    href: "/conversations",
    label: "Conversations",
    icon: MessagesSquare,
    match: (path: string) => path.startsWith("/conversations"),
  },
];

/**
 * The sections. Words from `sm` up; on a phone, icons with the words as their names and tooltips,
 * so the bar fits 360px with the jobs indicator and sign-out still in reach.
 */
function SectionNav({ pathname }: { pathname: string }) {
  return (
    <nav aria-label="Main" className="flex items-center gap-0.5 text-sm sm:ml-2">
      {SECTIONS.map((section) => {
        const here = section.match(pathname);
        const Icon = section.icon;
        return (
          <Tooltip key={section.href}>
            <TooltipTrigger asChild>
              <Link
                href={section.href}
                aria-current={here ? "page" : undefined}
                aria-label={section.label}
                className={cn(
                  "flex items-center rounded-md transition-colors",
                  "max-sm:size-11 max-sm:justify-center sm:px-2.5 sm:py-1.5 sm:pointer-coarse:py-2.5",
                  here
                    ? "font-medium text-foreground max-sm:bg-muted"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <Icon className="size-[18px] sm:hidden" aria-hidden />
                <span className="max-sm:hidden">{section.label}</span>
              </Link>
            </TooltipTrigger>
            <TooltipContent side="bottom" className="sm:hidden">
              {section.label}
            </TooltipContent>
          </Tooltip>
        );
      })}
    </nav>
  );
}

/** The sections, with the current one marked. In Suspense: the path is only known per request. */
function CurrentSectionNav() {
  return <SectionNav pathname={usePathname()} />;
}

/** The slim bar every page shares: the sections, work running in the background, signing out. */
export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const auth = useAuthRequired();
  const demo = useDemo();

  async function signOut() {
    await fetch("/api/session", { method: "DELETE" });
    router.replace("/signin");
    router.refresh();
  }

  return (
    // --banner: the demo banner's height, which a page sized to the window subtracts.
    <div
      className="flex min-h-full flex-1 flex-col"
      style={{ "--banner": demo ? BANNER_HEIGHT : "0px" } as CSSProperties}
    >
      <header className="sticky top-0 z-30 border-b bg-card/90 backdrop-blur">
        <div className="mx-auto flex h-12 max-w-[1440px] items-center gap-2 px-3 sm:gap-3 sm:px-6">
          <Link href="/" className="text-[15px] font-semibold tracking-tight">
            cvscan
          </Link>
          <Suspense fallback={<SectionNav pathname="" />}>
            <CurrentSectionNav />
          </Suspense>
          <div className="ml-auto flex items-center gap-1">
            <JobsIndicator />
            {auth.data && (
              <IconButton label="Sign out" size="icon-sm" onClick={signOut} side="bottom">
                <LogOut />
              </IconButton>
            )}
          </div>
        </div>
        <DemoBanner />
      </header>
      {children}
    </div>
  );
}
