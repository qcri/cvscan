"use client";

import {
  ArrowLeft,
  ArrowUp,
  ChevronDown,
  EyeOff,
  LockKeyhole,
  MessagesSquare,
  MoreHorizontal,
  Pencil,
  Plus,
  Trash2,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { cn } from "cn";
import { DemoNote } from "@/components/demo";
import { IconButton } from "@/components/icon-button";
import { Markdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Notice } from "@/components/candidates/states";
import { HiddenHere, hiddenFrom } from "@/components/hiring/hidden-here";
import { api, unwrap, type ApiError } from "@/lib/api/client";
import type { AnswerStep, ChatMessage, ChatSession } from "@/lib/api/types";
import {
  askStreaming,
  handOver,
  clearHandover,
  MANY_CANDIDATES,
  SCOPE_CEILING,
  takeHandover,
  type AskScope,
} from "@/lib/chat";
import {
  useCandidateNames,
  useCapabilities,
  useChat,
  useChatGroups,
  useChats,
  useDemo,
  useSession,
} from "@/lib/queries";

const plural = (count: number, one: string) =>
  `${count.toLocaleString()} ${one}${count === 1 ? "" : "s"}`;

function when(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date();
  return date.toDateString() === today.toDateString()
    ? date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    : date.toLocaleDateString([], { month: "short", day: "numeric" });
}

/** The address of a conversation, or of a new one. */
const hrefOf = (id: string | null) =>
  id ? `/conversations?c=${encodeURIComponent(id)}` : "/conversations";

/**
 * Conversations about candidates. Each one is about a fixed set of people -- one candidate, a
 * selection or a whole list -- taken when it started, so what it says stays about the same people
 * however the list changes later. Kept apart from the virtual interview, which is a simulation of
 * one candidate rather than questions put to the records.
 */
export function ConversationsPage() {
  const params = useSearchParams();
  const router = useRouter();
  const current = params.get("c");
  const fresh = params.get("new") === "1";
  const [scope, setScope] = useState<AskScope | null>(null);
  const [readHandover, setReadHandover] = useState(false);
  useEffect(() => {
    // sessionStorage is only there in the browser, so the scope is read after the first render.
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reads browser storage once
    setScope(takeHandover());
    setReadHandover(true);
  }, [fresh]);
  const open = Boolean(current) || fresh;
  // Off while someone's part in a hiring case hides a candidate from them: the assistant reads
  // every record and cannot leave one out. Said here, before they type a question it would refuse.
  const accounts = useSession().data?.accounts;
  const narrowing = useQuery({
    queryKey: ["me-narrowing"],
    queryFn: async () => unwrap(await api.GET("/me/narrowing")),
    enabled: Boolean(accounts),
  });
  const off = narrowing.data?.assistant === false;
  const pick = (picked: AskScope) => {
    // Handed over like a scope from the Candidates page, so the read that follows the move to
    // ?new=1 finds this one, not nothing (or an older hand-over).
    handOver(picked);
    setScope(picked);
    setReadHandover(true);
    if (!fresh) router.push("/conversations?new=1");
  };

  return (
    <div className="mx-auto flex h-[calc(100dvh-49px-var(--banner,0px))] w-full max-w-6xl">
      <aside
        className={cn(
          "flex w-full flex-col border-r bg-card/40 md:w-72 md:shrink-0",
          open && "max-md:hidden",
        )}
        aria-label="Conversations"
      >
        <ChatList current={current} off={off} />
      </aside>
      <section className={cn("flex min-w-0 flex-1 flex-col", !open && "max-md:hidden")}>
        {current ? (
          <Thread key={current} id={current} />
        ) : off ? (
          <div className="m-auto w-full max-w-xl p-6">
            <AssistantOff />
          </div>
        ) : fresh && readHandover && scope ? (
          <NewThread
            scope={scope}
            onStarted={(id) => {
              clearHandover();
              router.replace(hrefOf(id));
            }}
          />
        ) : fresh && readHandover ? (
          <HowToStart onPick={pick} />
        ) : fresh ? null : (
          <div className="max-md:hidden">
            <HowToStart onPick={pick} />
          </div>
        )}
      </section>
    </div>
  );
}

function AssistantOff() {
  return (
    <Notice
      icon={<EyeOff />}
      title="The assistant is off for you for now"
      action={
        <Button variant="outline" asChild>
          <Link href="/cases">Go to your cases</Link>
        </Button>
      }
    >
      You evaluate a candidate blind, owe a conflict-of-interest declaration, or have a declared
      conflict. The assistant reads every record in cvscan and cannot leave one candidate out, so it
      comes back once your cases no longer hide anyone from you. Your conversations stay listed.
    </Notice>
  );
}

function ChatList({ current, off }: { current: string | null; off: boolean }) {
  const chats = useChats();
  const demo = useDemo();
  // With accounts, a conversation is its starter's alone; said once, where the list begins, so
  // nobody holds back a question for fear a colleague will read it.
  const accounts = useSession().data?.accounts;
  return (
    <>
      <div className="flex h-12 items-center justify-between border-b px-4">
        <h1 className="text-sm font-medium">Conversations</h1>
        {!demo && !off && (
          <IconButton label="New conversation" size="icon-sm" asChild>
            <Link href="/conversations?new=1">
              <Plus />
            </Link>
          </IconButton>
        )}
      </div>
      {accounts && (
        <p className="flex items-center gap-1.5 border-b px-4 py-2 text-xs text-muted-foreground">
          <LockKeyhole className="size-3.5 shrink-0" aria-hidden />
          Only you can see your conversations.
        </p>
      )}
      <div className="flex-1 overflow-y-auto p-2">
        {chats.isPending ? (
          <div className="space-y-2 p-2" aria-label="Loading conversations">
            {[0, 1, 2].map((key) => (
              <Skeleton key={key} className="h-12" />
            ))}
          </div>
        ) : chats.isError ? (
          <p className="p-3 text-sm text-muted-foreground">
            The conversations could not be loaded: {chats.error.message}
          </p>
        ) : !chats.data.length ? (
          <p className="p-3 text-[13px] leading-relaxed text-muted-foreground">
            No conversations yet. Start one from Candidates: select people and choose{" "}
            <em>Ask about these</em>, or use <em>Ask about this list</em> in the list&apos;s menu.
          </p>
        ) : (
          <ul className="space-y-0.5" data-testid="chat-list">
            {chats.data.map((chat) => (
              <li key={chat.id}>
                <Link
                  href={hrefOf(chat.id)}
                  aria-current={chat.id === current ? "page" : undefined}
                  className={cn(
                    "block rounded-md px-3 py-2 hover:bg-muted pointer-coarse:py-3",
                    chat.id === current && "bg-muted",
                  )}
                >
                  <span className="block truncate text-sm">{chat.title || "New conversation"}</span>
                  <span className="block text-xs text-muted-foreground">
                    {plural(chat.candidate_ids.length, "candidate")} · {when(chat.updated_at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}

/** How a group reads in "Ask anything about …". */
function groupLabel(name: string): string {
  if (name === "Everyone") return "everyone in the library";
  if (name === "Featured") return "the Featured candidates";
  if (name === "No open position") return "the candidates with no open position";
  return `the ${name} candidates`;
}

/** Everyone, each position, Featured, no open position: a conversation about a whole group. */
function Groups({ onPick }: { onPick: (scope: AskScope) => void }) {
  const groups = useChatGroups();
  if (!groups.data?.length) return null;
  return (
    <div className="mt-6 text-left">
      <h3 className="text-xs font-medium text-muted-foreground">Or ask about a group</h3>
      <ul className="mt-2 flex flex-wrap gap-1.5" data-testid="chat-groups">
        {groups.data.map((group) => (
          <li key={group.name}>
            <Button
              variant="outline"
              size="sm"
              className="h-7 bg-card font-normal pointer-coarse:h-11"
              onClick={() =>
                onPick({
                  ids: group.ids.slice(0, SCOPE_CEILING),
                  label: groupLabel(group.name),
                  matched: group.ids.length,
                  group: true,
                })
              }
            >
              {group.name === "Everyone" ? "Everyone" : group.name}
              <span className="tabular text-muted-foreground">
                {group.ids.length.toLocaleString()}
              </span>
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function HowToStart({ onPick }: { onPick: (scope: AskScope) => void }) {
  const demo = useDemo();
  if (demo) {
    return (
      <div className="m-auto max-w-md p-8 text-center" data-testid="how-to-start">
        <MessagesSquare className="mx-auto size-6 text-muted-foreground" />
        <h2 className="mt-3 text-sm font-medium">Conversations prepared for the demo</h2>
        <p className="mt-1 text-[13px] leading-relaxed text-muted-foreground">
          Open one to read how the chat agent answers questions about a set of candidates from their
          records. A conversation about one person also shows on their profile.
        </p>
        <DemoNote className="mt-3">asking a new question calls a model, so it is off</DemoNote>
      </div>
    );
  }
  return (
    <div className="m-auto max-w-md p-8 text-center" data-testid="how-to-start">
      <MessagesSquare className="mx-auto size-6 text-muted-foreground" />
      <h2 className="mt-3 text-sm font-medium">Ask about candidates</h2>
      <p className="mt-1 text-[13px] leading-relaxed text-muted-foreground">
        A conversation is about a fixed set of people. Start one from{" "}
        <Link href="/" className="text-primary underline-offset-4 hover:underline">
          Candidates
        </Link>
        : select some and choose <em>Ask about these</em>, use <em>Ask about this list</em> in the
        list&apos;s menu, or <em>Ask about this candidate</em> from a candidate&apos;s page.
      </p>
      <Groups onPick={onPick} />
    </div>
  );
}

/** Who a conversation is about: a count, with the names a click away. */
function ScopeChip({ ids, label }: { ids: string[]; label?: string }) {
  const SHOWN = 30;
  const names = useCandidateNames(ids.slice(0, SHOWN));
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="h-7 min-w-0 shrink gap-1.5 bg-card font-normal"
          data-testid="chat-scope"
        >
          <Users className="text-muted-foreground" />
          <span className="truncate">
            {label ? `${label} · ` : "About "}
            {plural(ids.length, "candidate")}
          </span>
          <ChevronDown className="text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 text-sm">
        <p className="text-xs text-muted-foreground">
          Fixed when the conversation started: later changes to the list or the tags do not change
          who it is about.
        </p>
        <ul className="mt-2 max-h-72 space-y-1 overflow-y-auto">
          {ids.slice(0, SHOWN).map((id, index) => (
            <li key={id}>
              <Link
                href={`/candidates/${id}`}
                className="text-primary underline-offset-4 hover:underline"
              >
                {names[index]?.data?.display_name ?? (names[index]?.isError ? "Removed CV" : "…")}
              </Link>
            </li>
          ))}
        </ul>
        {ids.length > SHOWN && (
          <p className="mt-2 text-xs text-muted-foreground">and {ids.length - SHOWN} more</p>
        )}
      </PopoverContent>
    </Popover>
  );
}

function useChatReady() {
  const capabilities = useCapabilities();
  const chat = capabilities.data?.chat;
  return { ready: chat?.ready ?? false, why: chat?.ready ? null : (chat?.detail ?? null) };
}

/** A turn in progress: the question, then what the agent is doing and writing. */
interface Live {
  question: string;
  text: string;
  steps: AnswerStep[];
  error: string | null;
}

function useAsk(id: string | null) {
  const client = useQueryClient();
  const [live, setLive] = useState<Live | null>(null);
  const ask = async (question: string, session = id) => {
    if (!session) return;
    setLive({ question, text: "", steps: [], error: null });
    try {
      await askStreaming(session, question, (event) =>
        setLive((now) => {
          if (!now) return now;
          if (event.kind === "text") return { ...now, text: now.text + event.text };
          if (event.kind === "step") return { ...now, steps: [...now.steps, event.step] };
          if (event.kind === "error") return { ...now, error: event.detail };
          // The answer as the agent finished it, which is what the thread will show once stored.
          if (event.kind === "answer") return { ...now, text: event.answer.text || now.text };
          return now;
        }),
      );
    } catch (error) {
      setLive((now) => (now ? { ...now, error: (error as Error).message } : now));
      return;
    }
    await client.invalidateQueries({ queryKey: ["chat", session] });
    await client.invalidateQueries({ queryKey: ["chats"] });
    setLive((now) => (now?.error ? now : null));
  };
  return { live, ask, clear: () => setLive(null) };
}

function NewThread({ scope, onStarted }: { scope: AskScope; onStarted: (id: string) => void }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const start = async (question: string) => {
    setBusy(true);
    try {
      const made = unwrap(await api.POST("/chats", { body: { candidate_ids: scope.ids } }));
      await client.invalidateQueries({ queryKey: ["chats"] });
      // Asked after the page has moved to the conversation, which then shows the turn.
      sessionStorage.setItem(`cvscan:first:${made.id}`, question);
      onStarted(made.id);
    } catch (error) {
      toast.error("The conversation could not be started", {
        description: (error as Error).message,
      });
      setBusy(false);
    }
  };
  return (
    <>
      <ThreadHeader>
        <span className="shrink-0 text-sm font-medium max-sm:hidden">New conversation</span>
        <ScopeChip ids={scope.ids} label={capitalise(scope.label)} />
      </ThreadHeader>
      <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
        {scope.matched !== undefined && scope.matched > scope.ids.length && (
          <p className="max-w-md text-[13px] text-muted-foreground">
            {scope.group
              ? `This group has ${scope.matched.toLocaleString()} candidates`
              : `Your filters match ${scope.matched.toLocaleString()} CVs`}
            , past the {SCOPE_CEILING.toLocaleString()} a conversation reads at once, so this one is
            about the first {scope.ids.length.toLocaleString()}
            {scope.group ? "" : " in the list\u2019s order"}.
            {scope.group ? "" : " Narrow the filters to ask about all of them."}
          </p>
        )}
        {scope.ids.length > MANY_CANDIDATES && (
          <p className="max-w-md text-[13px] text-muted-foreground">
            {scope.ids.length.toLocaleString()} candidates is a lot to hold in one answer: expect
            counting and ranking rather than a close comparison, and a slower, pricier turn.
          </p>
        )}
        <p className="max-w-md text-[13px] leading-relaxed text-muted-foreground">
          Ask anything about{" "}
          {scope.label === "the list" ? "the candidates in the list" : scope.label}. The answers
          come from their records, with the web when a question needs it; a turn can take a minute.
        </p>
      </div>
      <Composer onSend={start} busy={busy} />
    </>
  );
}

const capitalise = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

function ThreadHeader({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-12 min-w-0 shrink-0 items-center gap-2 border-b px-3 sm:px-4">
      <IconButton label="All conversations" size="icon-sm" className="md:hidden" asChild>
        <Link href="/conversations">
          <ArrowLeft />
        </Link>
      </IconButton>
      {children}
    </div>
  );
}

function Thread({ id }: { id: string }) {
  const chat = useChat(id);
  const demo = useDemo();
  const { live, ask, clear } = useAsk(id);
  const bottom = useRef<HTMLDivElement>(null);
  const asked = useRef(false);
  useEffect(() => {
    // The first question of a conversation just started on the "new" screen.
    if (asked.current) return;
    const key = `cvscan:first:${id}`;
    const first = sessionStorage.getItem(key);
    if (first) {
      asked.current = true;
      sessionStorage.removeItem(key);
      void ask(first, id);
    }
  });
  const count = chat.data?.messages?.length ?? 0;
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [count, live?.text.length, live?.steps.length]);

  if (chat.isPending) {
    return (
      <div className="space-y-3 p-6" aria-label="Loading the conversation">
        <Skeleton className="h-6 w-60" />
        <Skeleton className="h-24" />
      </div>
    );
  }
  if (chat.isError && hiddenFrom(chat.error)) {
    return (
      <div className="m-auto w-full max-w-xl p-6">
        <HiddenHere error={chat.error as ApiError} />
      </div>
    );
  }
  if (chat.isError) {
    return (
      <div className="m-auto p-8 text-center text-sm text-muted-foreground">
        {chat.error.message}.{" "}
        <Link href="/conversations" className="text-primary hover:underline">
          All conversations
        </Link>
      </div>
    );
  }
  const session = chat.data;
  return (
    <>
      <ThreadHeader>
        <Title session={session} />
        <ScopeChip ids={session.candidate_ids} />
        {!demo && <ThreadMenu session={session} />}
      </ThreadHeader>
      <div className="flex-1 overflow-y-auto" data-testid="transcript">
        <div className="mx-auto max-w-3xl space-y-6 px-4 py-6 sm:px-6">
          {(session.messages ?? []).map((message, index) => (
            <Message key={index} message={message} />
          ))}
          {live && (
            <>
              <Message message={{ role: "user", text: live.question, created_at: "", steps: [] }} />
              <LiveAnswer live={live} onDismiss={clear} />
            </>
          )}
          {!session.messages?.length && !live && (
            <p className="py-8 text-center text-[13px] text-muted-foreground">Nothing asked yet.</p>
          )}
          <div ref={bottom} />
        </div>
      </div>
      <Composer onSend={(question) => ask(question)} busy={Boolean(live && !live.error)} />
    </>
  );
}

function Title({ session }: { session: ChatSession }) {
  const client = useQueryClient();
  const demo = useDemo();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(session.title);
  const save = async () => {
    setEditing(false);
    const title = draft.trim();
    if (!title || title === session.title) return;
    try {
      unwrap(
        await api.PATCH("/chats/{session_id}", {
          params: { path: { session_id: session.id } },
          body: { title },
        }),
      );
      await client.invalidateQueries({ queryKey: ["chat", session.id] });
      await client.invalidateQueries({ queryKey: ["chats"] });
    } catch (error) {
      toast.error("The conversation could not be renamed", {
        description: (error as Error).message,
      });
    }
  };
  if (editing) {
    return (
      <Input
        autoFocus
        aria-label="Conversation name"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === "Enter") void save();
          if (event.key === "Escape") setEditing(false);
        }}
        className="h-8 max-w-sm"
      />
    );
  }
  return (
    <div className="flex min-w-0 items-center gap-1">
      <h2 className="truncate text-sm font-medium">{session.title || "New conversation"}</h2>
      {!demo && (
        <IconButton
          label="Rename"
          size="icon-xs"
          className="text-muted-foreground"
          onClick={() => {
            setDraft(session.title);
            setEditing(true);
          }}
        >
          <Pencil />
        </IconButton>
      )}
    </div>
  );
}

function ThreadMenu({ session }: { session: ChatSession }) {
  const client = useQueryClient();
  const router = useRouter();
  const [confirming, setConfirming] = useState(false);
  const remove = async () => {
    try {
      unwrap(
        await api.DELETE("/chats/{session_id}", {
          params: { path: { session_id: session.id } },
        }),
      );
      await client.invalidateQueries({ queryKey: ["chats"] });
      router.replace("/conversations");
      toast.success("Conversation deleted");
    } catch (error) {
      toast.error("The conversation could not be deleted", {
        description: (error as Error).message,
      });
    }
  };
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton label="More" size="icon-sm" className="ml-auto">
            <MoreHorizontal />
          </IconButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem variant="destructive" onSelect={() => setConfirming(true)}>
            <Trash2 />
            Delete conversation
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete “{session.title || "New conversation"}”?</AlertDialogTitle>
            <AlertDialogDescription>
              Its questions, answers and working files go. The candidates are not touched.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={remove}>
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

function Steps({ steps, open = false }: { steps: string[]; open?: boolean }) {
  if (!steps.length) return null;
  return (
    <Collapsible defaultOpen={open}>
      <CollapsibleTrigger className="group flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <ChevronDown className="size-3.5 transition-transform group-data-[state=closed]:-rotate-90" />
        {plural(steps.length, "step")}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ol className="mt-1.5 space-y-0.5 border-l pl-3 text-xs text-muted-foreground">
          {steps.map((step, index) => (
            <li key={index} className="break-words">
              {step}
            </li>
          ))}
        </ol>
      </CollapsibleContent>
    </Collapsible>
  );
}

/** Whoever an answer named, as a way into their record: an answer about six people is six claims. */
function Mentions({ ids }: { ids: string[] }) {
  const names = useCandidateNames(ids);
  if (!ids.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="Named in this answer">
      <span className="text-xs text-muted-foreground">Open:</span>
      {ids.map((id, index) => (
        <Link
          key={id}
          href={`/candidates/${id}`}
          className="inline-flex h-6 items-center rounded-md border bg-card px-2 text-xs hover:bg-muted"
        >
          {names[index]?.data?.display_name ?? "…"}
        </Link>
      ))}
    </div>
  );
}

function Message({ message }: { message: ChatMessage }) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-xl bg-muted px-3.5 py-2 text-sm whitespace-pre-wrap">
          {message.text}
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-2" data-testid="answer">
      <Steps steps={message.steps ?? []} />
      <Markdown text={message.text} />
      <Mentions ids={message.mentions ?? []} />
    </div>
  );
}

function LiveAnswer({ live, onDismiss }: { live: Live; onDismiss: () => void }) {
  const steps = live.steps.map((step) => `${step.tool}: ${step.detail}`);
  return (
    <div className="space-y-2" aria-live="polite" data-testid="live-answer">
      {!live.error && (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className="size-1.5 animate-pulse rounded-full bg-primary" aria-hidden />
          {steps.length ? `Working · ${steps.at(-1)}` : "Reading the records…"}
        </p>
      )}
      <Steps steps={steps} />
      {live.text && <Markdown text={live.text} />}
      {live.error && (
        <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm">
          <p>The question could not be answered: {live.error}</p>
          <button
            type="button"
            onClick={onDismiss}
            className="mt-1 text-xs text-muted-foreground underline-offset-4 hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}
    </div>
  );
}

function Composer({ onSend, busy }: { onSend: (question: string) => void; busy: boolean }) {
  const { ready, why } = useChatReady();
  const demo = useDemo();
  const [draft, setDraft] = useState("");
  const send = () => {
    const question = draft.trim();
    if (!question || busy || !ready) return;
    setDraft("");
    onSend(question);
  };
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  };
  if (demo) {
    return (
      <div className="shrink-0 border-t bg-background px-3 py-3 sm:px-4">
        <DemoNote className="mx-auto max-w-3xl px-1">
          asking a new question calls a model, so it is off
        </DemoNote>
      </div>
    );
  }
  return (
    <div className="shrink-0 border-t bg-background px-3 py-3 sm:px-4">
      <div className="mx-auto max-w-3xl">
        <div className="flex items-end gap-2 rounded-xl border bg-card p-1.5 focus-within:ring-2 focus-within:ring-ring/30">
          <Textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onKey}
            rows={1}
            disabled={!ready}
            aria-label="Your question"
            placeholder={ready ? "Ask about these candidates" : "Asking is not set up here"}
            className="max-h-40 min-h-9 resize-none border-0 bg-transparent shadow-none focus-visible:ring-0"
          />
          <IconButton
            label={busy ? "Wait for the answer" : "Send"}
            size="icon-sm"
            variant="default"
            onClick={send}
            disabled={!ready || busy || !draft.trim()}
          >
            <ArrowUp />
          </IconButton>
        </div>
        <p className="mt-1.5 px-1 text-xs text-muted-foreground">
          {ready
            ? "Enter sends, Shift+Enter starts a new line. Answers come from the records and can be wrong; check what matters."
            : `${why ?? "No chat model is configured."} Everything else works without it.`}
        </p>
      </div>
    </div>
  );
}
