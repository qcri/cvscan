"use client";

import {
  BriefcaseBusiness,
  CircleUserRound,
  Library,
  LogOut,
  MessagesSquare,
  ShieldCheck,
  Users,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, type CSSProperties, type ReactNode } from "react";
import { cn } from "cn";
import { IconButton } from "@/components/icon-button";
import { BANNER_HEIGHT, DemoBanner } from "@/components/demo";
import { Inbox } from "@/components/hiring/cases-page";
import { JobsIndicator } from "@/components/jobs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useAuthRequired, useDemo, useSession } from "@/lib/queries";

type Section = {
  href: string;
  label: string;
  icon: LucideIcon;
  match: (path: string) => boolean;
};

/** For staff and admins, when the install uses accounts: hiring cases, and (admins) templates. */
const CASES: Section = {
  href: "/cases",
  label: "Cases",
  icon: BriefcaseBusiness,
  match: (path: string) => path.startsWith("/cases") || path.startsWith("/templates"),
};

/** For staff and admins, when the install uses accounts. */
const PEOPLE: Section = {
  href: "/people",
  label: "People",
  icon: ShieldCheck,
  match: (path: string) => path.startsWith("/people"),
};

const SECTIONS: Section[] = [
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
function SectionNav({ pathname, sections }: { pathname: string; sections: Section[] }) {
  return (
    <nav aria-label="Main" className="flex items-center gap-0.5 text-sm sm:ml-2">
      {sections.map((section) => {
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
function CurrentSectionNav({ sections }: { sections: Section[] }) {
  return <SectionNav pathname={usePathname()} sections={sections} />;
}

/** Where a member may go: their account and the cases they are in. Anywhere else is their inbox
 * (the API refuses them the rest regardless). */
function CurrentPageForMember({ name, children }: { name: string; children: ReactNode }) {
  const pathname = usePathname();
  const theirs = pathname.startsWith("/account") || pathname.startsWith("/cases/");
  return theirs ? children : <Inbox name={name} />;
}

/** The slim bar every page shares: the sections, work running in the background, signing out. */
export function AppShell({ children }: { children: ReactNode }) {
  const auth = useAuthRequired();
  const session = useSession();
  const demo = useDemo();
  const user = session.data?.user ?? null;
  const member = user?.role === "member";
  // Cases and People: admins manage everyone; staff see who has an account and invite members. Only with
  // accounts, so `user` is set.
  const sections = member ? [] : user ? [...SECTIONS, CASES, PEOPLE] : SECTIONS;

  async function signOut() {
    await fetch("/api/session", { method: "DELETE" });
    // A full load drops every cached answer, so the next person in this browser starts empty;
    // replace, so Back cannot return to the signed-in page.
    window.location.replace("/signin");
  }

  return (
    // --banner: the demo banner's height, which a page sized to the window subtracts.
    <div
      className="flex min-h-full flex-1 flex-col"
      style={{ "--banner": demo ? BANNER_HEIGHT : "0px" } as CSSProperties}
    >
      <header className="sticky top-0 z-30 border-b bg-card/90 backdrop-blur">
        <div className="mx-auto flex h-12 max-w-[1440px] items-center gap-2 px-3 sm:gap-3 sm:px-6">
          {/* Below 400px the bar holds only the section icons, which keep their full tap size: the
              wordmark (a link to Candidates, the first icon) gives way rather than push the page
              wider than the screen. */}
          <Link href="/" className="text-[15px] font-semibold tracking-tight max-[400px]:hidden">
            cvscan
          </Link>
          <Suspense fallback={<SectionNav pathname="" sections={sections} />}>
            <CurrentSectionNav sections={sections} />
          </Suspense>
          <div className="ml-auto flex items-center gap-1">
            {!member && <JobsIndicator />}
            {user && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Link
                    href="/account"
                    aria-label={`Your account (${user.name})`}
                    className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-muted hover:text-foreground max-sm:size-9 max-sm:justify-center max-sm:px-0"
                  >
                    <CircleUserRound className="size-[18px]" aria-hidden />
                    <span className="max-w-[12rem] truncate max-sm:hidden">{user.name}</span>
                  </Link>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  {user.email} · {user.role}
                </TooltipContent>
              </Tooltip>
            )}
            {auth.data && (
              <IconButton label="Sign out" size="icon-sm" onClick={signOut} side="bottom">
                <LogOut />
              </IconButton>
            )}
          </div>
        </div>
        <DemoBanner />
      </header>
      {/* Until it is known who is signed in, nothing: a member's page would only ask for what
          they are refused. One small request, cached for the visit. */}
      {session.isPending ? null : member && user ? (
        <Suspense>
          <CurrentPageForMember name={user.name}>{children}</CurrentPageForMember>
        </Suspense>
      ) : (
        children
      )}
    </div>
  );
}
