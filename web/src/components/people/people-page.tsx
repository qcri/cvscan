"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, LoaderCircle, MoreHorizontal, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { UnitSelect } from "@/components/units/unit-select";
import { useUnitChoice } from "@/components/units/use-unit-choice";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession, useUnits } from "@/lib/queries";
import { REASON_LABEL } from "@/components/hiring/delete-case";

type Role = components["schemas"]["AccountRole"];
type User = components["schemas"]["User"];
type LinkedLogin = components["schemas"]["LinkedLogin"];
type AccountEvent = components["schemas"]["AccountEvent"];

const ROLES: { value: Role; label: string; hint: string }[] = [
  { value: "member", label: "Member", hint: "Sees only what they are assigned to evaluate." },
  {
    value: "staff",
    label: "Staff",
    hint: "The whole CV database: candidates, search, positions, chat. Can invite members.",
  },
  { value: "admin", label: "Admin", hint: "Everything, and manages people." },
];

const roleLabel = (role: string) => ROLES.find((one) => one.value === role)?.label ?? role;
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
const moment = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function RoleSelect({
  value,
  onChange,
  disabled,
  id,
  label,
}: {
  value: Role;
  onChange: (role: Role) => void;
  disabled?: boolean;
  id?: string;
  label?: string;
}) {
  return (
    <Select value={value} onValueChange={(next) => onChange(next as Role)} disabled={disabled}>
      <SelectTrigger id={id} aria-label={label} className="w-[9.5rem] max-sm:w-[7.5rem]">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {ROLES.map((role) => (
          <SelectItem key={role.value} value={role.value}>
            {role.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

type MadeLink = { kind: "invite" | "reset"; url: string; who: string };

/** A link just made, shown once: only its hash is kept. */
function NewLinkDialog({ link, onClose }: { link: MadeLink | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const reset = link?.kind === "reset";
  return (
    <Dialog
      open={link !== null}
      onOpenChange={(open) => {
        if (!open) {
          setCopied(false);
          onClose();
        }
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{reset ? "Password reset link" : "Invite link"}</DialogTitle>
          <DialogDescription>
            {reset
              ? `For ${link?.who}. They choose a new password with it, and every place they are signed in is signed out.`
              : `For ${link?.who}.`}{" "}
            Send it to them yourself. It works once, for 7 days, and is not shown again.
          </DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Input
            readOnly
            value={link?.url ?? ""}
            aria-label="The link"
            className="h-8 font-mono text-xs"
            onFocus={(e) => e.target.select()}
          />
          <Button
            size="sm"
            variant="outline"
            onClick={async () => {
              if (!link) return;
              await navigator.clipboard.writeText(link.url);
              setCopied(true);
            }}
          >
            {copied ? <Check data-icon="inline-start" /> : <Copy data-icon="inline-start" />}
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function InviteForm({ admin, onMade }: { admin: boolean; onMade: (link: MadeLink) => void }) {
  const client = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const units = useUnits();
  // Scoped staff invite into one of their units; with only one, it is that one.
  const unitChoice = useUnitChoice(units, units.units);
  const invite = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/invites", {
          body: { email: email.trim(), role, unit_id: unitChoice.unit || null },
        }),
      ),
    onSuccess: (created) => {
      const into = units.units.find((one) => one.id === created.unit_id)?.name;
      onMade({
        kind: "invite",
        url: `${window.location.origin}/invite/${created.token}`,
        who: `${created.email}, as ${roleLabel(created.role).toLowerCase()}${into ? `, joining ${into}` : ""}`,
      });
      setEmail("");
      void client.invalidateQueries({ queryKey: ["invites"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
    },
    onError: (error) => toast.error(error.message),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    invite.mutate();
  }

  return (
    <section aria-labelledby="invite-heading" className="space-y-3">
      <h2 id="invite-heading" className="text-sm font-semibold">
        Invite someone
      </h2>
      {/* Aligned by their tops: Radix Select adds a hidden native select below its trigger, so
          aligning by the bottom would lift the role field. */}
      <form onSubmit={submit} className="flex flex-wrap items-start gap-3">
        <div className="space-y-1.5">
          <Label htmlFor="invite-email">Email</Label>
          <Input
            id="invite-email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="h-8 w-[18rem] max-w-full"
          />
        </div>
        {admin && (
          <div className="space-y-1.5">
            <Label htmlFor="invite-role">Role</Label>
            <RoleSelect id="invite-role" value={role} onChange={setRole} />
          </div>
        )}
        {unitChoice.pick && (
          <div className="space-y-1.5">
            <Label htmlFor="invite-unit">Unit</Label>
            <UnitSelect
              id="invite-unit"
              units={units.units}
              value={unitChoice.value}
              onChange={unitChoice.choose}
              none={units.everything ? "No unit" : undefined}
            />
          </div>
        )}
        <div className="space-y-1.5">
          <Label aria-hidden className="invisible">
            Send
          </Label>
          <Button
            type="submit"
            disabled={invite.isPending || !email.trim() || unitChoice.unit === null}
          >
            {invite.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            Make invite link
          </Button>
        </div>
      </form>
      {unitChoice.none && (
        <p className="text-xs text-muted-foreground">
          You have no unit to invite people into yet. Ask an admin to grant you one.
        </p>
      )}
      {unitChoice.stale && (
        <p className="text-xs text-muted-foreground" role="status">
          That unit is no longer available: choose another.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        {admin
          ? ROLES.find((one) => one.value === role)?.hint
          : "They join as a member: they see only what they are assigned to evaluate. Ask an admin to invite staff or admins."}
      </p>
    </section>
  );
}

function PendingLinks({ admin }: { admin: boolean }) {
  const client = useQueryClient();
  const units = useUnits();
  const invites = useQuery({
    queryKey: ["invites"],
    queryFn: async () => unwrap(await api.GET("/invites")),
  });
  const withdraw = useMutation({
    mutationFn: async (id: string) =>
      unwrap(await api.DELETE("/invites/{invite_id}", { params: { path: { invite_id: id } } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["invites"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
    },
    onError: (error) => toast.error(error.message),
  });
  if (!invites.data?.length) return null;
  return (
    <section aria-labelledby="pending-heading" className="space-y-2">
      <h2 id="pending-heading" className="text-sm font-semibold">
        Links not yet used
      </h2>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Email</TableHead>
              <TableHead>For</TableHead>
              <TableHead>Expires</TableHead>
              <TableHead className="w-0" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {invites.data.map((one) => {
              const expired = new Date(one.expires_at).getTime() <= invites.dataUpdatedAt;
              const mine = admin || (one.kind === "invite" && one.role === "member");
              return (
                <TableRow key={one.id}>
                  <TableCell>{one.email}</TableCell>
                  <TableCell>
                    {one.kind === "reset"
                      ? "Password reset"
                      : `Joining as ${roleLabel(one.role).toLowerCase()}`}
                    {one.unit_id && (
                      <span className="text-muted-foreground">
                        {" "}
                        · {units.units.find((unit) => unit.id === one.unit_id)?.name ?? "a unit"}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="tabular-nums">
                    {expired ? <Badge variant="outline">Expired</Badge> : day(one.expires_at)}
                  </TableCell>
                  <TableCell>
                    {mine && (
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`Withdraw the link for ${one.email}`}
                        onClick={() => withdraw.mutate(one.id)}
                      >
                        <Trash2 />
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}

/** Correct someone's name or email. Their account, and everything tied to it, stays theirs. */
function EditDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [shown, setShown] = useState<string | null>(null);
  if (user && shown !== user.id) {
    setShown(user.id);
    setName(user.name);
    setEmail(user.email);
  }
  const save = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.PATCH("/users/{user_id}", {
          params: { path: { user_id: id } },
          body: { name: name.trim(), email: email.trim() },
        }),
      ),
    onSuccess: (saved) => {
      toast.success(`Saved: ${saved.name}, ${saved.email}.`);
      void client.invalidateQueries({ queryKey: ["users"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
      setShown(null);
      onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <Dialog
      open={user !== null}
      onOpenChange={(open) => {
        if (!open) {
          setShown(null);
          onClose();
        }
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Edit name and email</DialogTitle>
          <DialogDescription>
            For a new surname or a new address. It is the same account, so everything they did stays
            theirs. They sign in with the new email from now on.
          </DialogDescription>
        </DialogHeader>
        <form
          id="edit-user"
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (user) save.mutate(user.id);
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="edit-name">Name</Label>
            <Input id="edit-name" required value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="edit-email">Email</Label>
            <Input
              id="edit-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
        </form>
        <DialogFooter>
          <Button
            type="submit"
            form="edit-user"
            disabled={save.isPending || !name.trim() || !email.trim()}
          >
            {save.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Accounts({ admin, onMade }: { admin: boolean; onMade: (link: MadeLink) => void }) {
  const client = useQueryClient();
  const me = useSession().data?.user;
  const [editing, setEditing] = useState<User | null>(null);
  const users = useQuery({
    queryKey: ["users"],
    queryFn: async () => unwrap(await api.GET("/users")),
  });
  const change = useMutation({
    mutationFn: async (input: { id: string; role?: Role; active?: boolean }) =>
      unwrap(
        await api.PATCH("/users/{user_id}", {
          params: { path: { user_id: input.id } },
          body: { role: input.role ?? null, active: input.active ?? null },
        }),
      ),
    onSuccess: (user) => {
      toast.success(
        `${user.name}: ${user.active ? roleLabel(user.role).toLowerCase() : "switched off"}. Their sessions have ended.`,
      );
      void client.invalidateQueries({ queryKey: ["users"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
    },
    onError: (error) => toast.error(error.message),
  });
  const reset = useMutation({
    mutationFn: async (user: User) =>
      unwrap(await api.POST("/users/{user_id}/reset", { params: { path: { user_id: user.id } } })),
    onSuccess: (made, user) => {
      onMade({
        kind: "reset",
        url: `${window.location.origin}/invite/${made.token}`,
        who: user.name,
      });
      void client.invalidateQueries({ queryKey: ["invites"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
    },
    onError: (error) => toast.error(error.message),
  });
  // Who has a single sign-on login linked: an admin's to see (the provider's emails are personal).
  const logins = useQuery({
    queryKey: ["identities"],
    enabled: admin,
    queryFn: async () => unwrap(await api.GET("/identities")),
  });
  const loginOf = new Map((logins.data ?? []).map((login) => [login.user_id, login]));
  const [unlinking, setUnlinking] = useState<{ user: User; login: LinkedLogin } | null>(null);
  const unlink = useMutation({
    mutationFn: async (input: { user: User; login: LinkedLogin }) =>
      unwrap(
        await api.DELETE("/users/{user_id}/identities/{identity_id}", {
          params: { path: { user_id: input.user.id, identity_id: input.login.id } },
        }),
      ),
    onSuccess: (_, input) => {
      setUnlinking(null);
      toast.success(`${input.user.name}: single sign-on unlinked. Their sessions have ended.`);
      void client.invalidateQueries({ queryKey: ["identities"] });
      void client.invalidateQueries({ queryKey: ["me", "sso"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
    },
    onError: (error) => {
      setUnlinking(null);
      toast.error(error.message);
    },
  });
  const columns = admin ? 6 : 4;

  return (
    <section aria-labelledby="accounts-heading" className="space-y-2">
      <h2 id="accounts-heading" className="text-sm font-semibold">
        Accounts
      </h2>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead className="max-sm:hidden">Email</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Active</TableHead>
              {admin && <TableHead className="max-sm:hidden">Since</TableHead>}
              {admin && <TableHead className="w-0" />}
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.isPending && (
              <TableRow>
                <TableCell colSpan={columns} className="text-muted-foreground">
                  Loading…
                </TableCell>
              </TableRow>
            )}
            {users.data?.map((user) => (
              <TableRow key={user.id} className={user.active ? undefined : "text-muted-foreground"}>
                <TableCell className="font-medium max-sm:whitespace-normal">
                  {user.name}
                  {user.id === me?.id && (
                    <span className="ml-1.5 text-xs text-muted-foreground">(you)</span>
                  )}
                  {loginOf.has(user.id) && (
                    <Badge
                      variant="outline"
                      className="ml-1.5 align-middle text-[11px] font-normal"
                      title={
                        loginOf.get(user.id)?.email
                          ? `Single sign-on: ${loginOf.get(user.id)?.email}`
                          : "Single sign-on linked"
                      }
                    >
                      SSO
                    </Badge>
                  )}
                  {/* On a phone the email column is hidden, so the address goes under the name. */}
                  <span className="block text-xs font-normal break-all text-muted-foreground sm:hidden">
                    {user.email}
                  </span>
                </TableCell>
                <TableCell className="max-sm:hidden">{user.email}</TableCell>
                <TableCell>
                  {admin ? (
                    <RoleSelect
                      label={`Role of ${user.name}`}
                      value={user.role}
                      disabled={change.isPending}
                      onChange={(role) => change.mutate({ id: user.id, role })}
                    />
                  ) : (
                    roleLabel(user.role)
                  )}
                </TableCell>
                <TableCell>
                  {admin ? (
                    <Switch
                      checked={user.active}
                      aria-label={`${user.name} can sign in`}
                      disabled={change.isPending}
                      onCheckedChange={(active) => change.mutate({ id: user.id, active })}
                    />
                  ) : user.active ? (
                    "Yes"
                  ) : (
                    "Switched off"
                  )}
                </TableCell>
                {admin && (
                  <TableCell className="tabular-nums max-sm:hidden">
                    {day(user.created_at)}
                  </TableCell>
                )}
                {admin && (
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button size="icon-sm" variant="ghost" aria-label={`More for ${user.name}`}>
                          <MoreHorizontal />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onSelect={() => setEditing(user)}>
                          Edit name and email
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          disabled={!user.active || reset.isPending}
                          onSelect={() => reset.mutate(user)}
                        >
                          Make password reset link
                        </DropdownMenuItem>
                        {loginOf.has(user.id) && (
                          <DropdownMenuItem
                            onSelect={() => setUnlinking({ user, login: loginOf.get(user.id)! })}
                          >
                            Unlink single sign-on…
                          </DropdownMenuItem>
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {admin && (
        <p className="text-xs text-muted-foreground">
          Accounts are switched off, never deleted, so what someone did stays attributed to them.
          Changing a role or switching an account off signs that person out everywhere.
        </p>
      )}
      {admin && <EditDialog user={editing} onClose={() => setEditing(null)} />}
      <AlertDialog open={unlinking !== null} onOpenChange={(open) => !open && setUnlinking(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Unlink {unlinking?.user.name}&apos;s single sign-on?
            </AlertDialogTitle>
            <AlertDialogDescription>
              {unlinking?.login.email
                ? `The login ${unlinking.login.email} will no longer sign in to this account. `
                : "Their provider login will no longer sign in to this account. "}
              They are signed out everywhere. If they have no password, they will need a reset link
              to sign in again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              disabled={unlink.isPending}
              onClick={(event) => {
                event.preventDefault();
                if (unlinking) unlink.mutate(unlinking);
              }}
            >
              {unlink.isPending && (
                <LoaderCircle className="animate-spin" data-icon="inline-start" />
              )}
              Unlink and sign out
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

const ACTIONS: Record<string, string> = {
  "user.created": "Account made",
  "user.changed": "Account changed",
  "password.changed": "Changed their own password",
  "password.set": "Password set on the server",
  "invite.created": "Invite link made",
  "invite.withdrawn": "Invite link withdrawn",
  "reset.created": "Reset link made",
  "reset.used": "Password reset with a link",
  "reset.withdrawn": "Reset link withdrawn",
  "chats.adopted": "Took over the shared conversations",
  "identity.linked": "Single sign-on linked",
  "identity.unlinked": "Single sign-on unlinked",
  "case.deleted": "Hiring case deleted",
};

const LINKED_VIA: Record<string, string> = {
  account: "from their account page",
  invite: "on joining with an invite link",
  reset: "with a reset link",
};

function describe(event: AccountEvent): string {
  const detail = event.detail as Record<string, unknown>;
  const as = (role: unknown) => `as ${roleLabel(String(role)).toLowerCase()}`;
  switch (event.action) {
    case "user.changed":
      return Object.entries(detail)
        .map(([key, value]) => {
          const [from, to] = value as [unknown, unknown];
          if (key === "active") return to ? "switched on" : "switched off";
          if (key === "role") return `role ${roleLabel(String(from))} → ${roleLabel(String(to))}`;
          return `${key} ${String(from)} → ${String(to)}`;
        })
        .join(", ");
    case "user.created":
      return `${String(detail.email)}, ${as(detail.role)}${detail.invite ? ", by invite" : ""}`;
    case "invite.created":
      return `${String(detail.email)}, ${as(detail.role)}`;
    case "invite.withdrawn":
    case "reset.withdrawn":
      return String(detail.email ?? "");
    case "identity.linked":
      return LINKED_VIA[String(detail.via)] ?? "";
    case "reset.used":
      return detail.sso ? "by linking single sign-on; password unchanged" : "";
    case "chats.adopted": {
      const count = Number(detail.conversations);
      return `${count} ${count === 1 ? "conversation" : "conversations"} from before accounts, now private to them`;
    }
    case "case.deleted": {
      const state =
        detail.state === "open"
          ? "open"
          : `closed${detail.outcome ? `: ${String(detail.outcome)}` : ""}`;
      const why = REASON_LABEL[String(detail.reason)] ?? String(detail.reason);
      return `${String(detail.template)} v${String(detail.template_number)}, ${state} — ${why.toLowerCase()}`;
    }
    default:
      return "";
  }
}

const ACTOR_KINDS: Record<string, string> = {
  cli: "Server (cvscan admin)",
  service: "Script (API token)",
  upgrade: "Server (upgrade)",
};

function actorName(event: AccountEvent): string {
  return event.actor_name ?? ACTOR_KINDS[event.actor_kind] ?? event.actor_kind;
}

/** Admins: who changed which account, and when, so a committee's make-up can be explained later. */
function History() {
  const events = useQuery({
    queryKey: ["account-events"],
    queryFn: async () =>
      unwrap(await api.GET("/account-events", { params: { query: { limit: 50 } } })),
  });
  if (!events.data?.length) return null;
  return (
    <section aria-labelledby="history-heading" className="space-y-2">
      <h2 id="history-heading" className="text-sm font-semibold">
        History
      </h2>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>When</TableHead>
              <TableHead className="max-sm:hidden">By</TableHead>
              <TableHead>What</TableHead>
              <TableHead className="max-sm:hidden">Whom</TableHead>
              <TableHead className="max-sm:hidden">Details</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {events.data.map((event) => (
              <TableRow key={event.id}>
                <TableCell className="align-top tabular-nums max-sm:whitespace-normal sm:whitespace-nowrap">
                  {moment(event.at)}
                </TableCell>
                <TableCell className="align-top max-sm:hidden">{actorName(event)}</TableCell>
                <TableCell className="align-top max-sm:whitespace-normal">
                  {event.action === "reset.used" && (event.detail as Record<string, unknown>).sso
                    ? "Reset link used"
                    : (ACTIONS[event.action] ?? event.action)}
                  {/* On a phone the other columns are hidden, so who and whom go under it. */}
                  <span className="block text-xs text-muted-foreground sm:hidden">
                    By {actorName(event)}
                    {event.target_name ? ` · ${event.target_name}` : ""}
                  </span>
                </TableCell>
                <TableCell className="align-top max-sm:hidden">{event.target_name ?? ""}</TableCell>
                <TableCell className="align-top whitespace-normal text-muted-foreground max-sm:hidden">
                  {describe(event)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <p className="text-xs text-muted-foreground">
        The latest 50 changes. Every one of them: <code>cvscan admin history</code> on the server.
      </p>
    </section>
  );
}

/** To the Units page: always for admins (who turn units on there), for staff once units are on. */
function UnitsLink({ admin }: { admin: boolean }) {
  const units = useUnits();
  if (!admin && !units.on) return null;
  return (
    <Button variant="outline" asChild>
      <Link href="/people/units">Units</Link>
    </Button>
  );
}

/** Admins manage everyone; staff see who has an account and invite members. */
export function PeoplePage() {
  const session = useSession();
  const [link, setLink] = useState<MadeLink | null>(null);
  const role = session.data?.user?.role;
  if (session.data && role !== "admin" && role !== "staff") {
    return (
      <main className="mx-auto w-full max-w-xl flex-1 px-4 py-16 text-sm text-muted-foreground sm:px-6">
        {session.data.accounts
          ? "Only admins and staff see this page."
          : "This install has no accounts yet. Make the first admin on the server with `cvscan admin create`."}
      </main>
    );
  }
  const admin = role === "admin";
  return (
    <main className="mx-auto w-full max-w-[960px] flex-1 space-y-8 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">People</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {admin
              ? "Who can sign in, and what each role may see."
              : "Who has an account. You can invite members to evaluate."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {admin && (
            <Button variant="outline" asChild>
              <Link href="/people/records">Holds &amp; erasures</Link>
            </Button>
          )}
          {admin && (
            <Button variant="outline" asChild>
              <Link href="/people/retention">Data retention</Link>
            </Button>
          )}
          <UnitsLink admin={admin} />
        </div>
      </div>
      <InviteForm admin={admin} onMade={setLink} />
      <PendingLinks admin={admin} />
      <Accounts admin={admin} onMade={setLink} />
      {admin && <History />}
      <NewLinkDialog link={link} onClose={() => setLink(null)} />
    </main>
  );
}
