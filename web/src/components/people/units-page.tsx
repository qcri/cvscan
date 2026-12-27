"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Building2,
  ChevronRight,
  LoaderCircle,
  MoreHorizontal,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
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
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession, useUnits } from "@/lib/queries";

type UnitView = components["schemas"]["UnitView"];

function useRefresh() {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: ["units"] });
    void client.invalidateQueries({ queryKey: ["users"] });
    void client.invalidateQueries({ queryKey: ["candidates"] });
    void client.invalidateQueries({ queryKey: ["facets"] });
  };
}

/** Admins, before units: what they are, and the one-way switch. */
function TurnOn() {
  const refresh = useRefresh();
  const [asking, setAsking] = useState(false);
  const turnOn = useMutation({
    mutationFn: async () => unwrap(await api.POST("/units/on")),
    onSuccess: () => {
      toast.success("Units are on. Make the first one below.");
      setAsking(false);
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <section className="space-y-4 rounded-lg border p-5">
      <div className="flex items-start gap-3">
        <Building2 className="mt-0.5 size-5 shrink-0 text-muted-foreground" aria-hidden />
        <div className="space-y-2 text-sm">
          <h2 className="font-semibold">Divide the CV database among departments, labs or teams</h2>
          <p className="text-muted-foreground">
            With units on, each candidate belongs to the units that have a record of them: the
            department that received the application, or one it was referred to. A unit&apos;s staff
            see only their unit&apos;s candidates, and its tags, saved positions, documents and
            cases stay its own. The CV and what cvscan read from it are shared, so nothing is
            extracted twice.
          </p>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            <li>Staff with accounts now keep the whole CV database until you narrow them.</li>
            <li>Staff added later see only the units you grant them.</li>
            <li>Admins always see every unit. Members still see only their own cases.</li>
          </ul>
        </div>
      </div>
      <Button onClick={() => setAsking(true)}>Turn units on…</Button>
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Turn units on for good?</AlertDialogTitle>
            <AlertDialogDescription>
              Units cannot be turned off again. Nothing changes for anyone at once: today&apos;s
              staff keep the whole CV database, and candidates stay where they are until you file
              them into units.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Not now</AlertDialogCancel>
            <AlertDialogAction
              disabled={turnOn.isPending}
              onClick={(event) => {
                event.preventDefault();
                turnOn.mutate();
              }}
            >
              {turnOn.isPending && (
                <LoaderCircle className="animate-spin" data-icon="inline-start" />
              )}
              Turn units on
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

function NewUnit() {
  const refresh = useRefresh();
  const [name, setName] = useState("");
  const make = useMutation({
    mutationFn: async () => unwrap(await api.POST("/units", { body: { name: name.trim() } })),
    onSuccess: (made) => {
      toast.success(`Made ${made.name}.`);
      setName("");
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    make.mutate();
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
      <div className="space-y-1.5">
        <Label htmlFor="unit-name">New unit</Label>
        <Input
          id="unit-name"
          placeholder="e.g. Physics"
          value={name}
          maxLength={80}
          onChange={(event) => setName(event.target.value)}
          className="h-8 w-[18rem] max-w-full"
        />
      </div>
      <Button type="submit" disabled={make.isPending || !name.trim()}>
        {make.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
        Make unit
      </Button>
    </form>
  );
}

/** Admins: the CV database from before units, which only they and install-wide staff see. */
function Unfiled({ units }: { units: UnitView[] }) {
  const refresh = useRefresh();
  const [target, setTarget] = useState("");
  const unfiled = useQuery({
    queryKey: ["units", "unfiled"],
    queryFn: async () => unwrap(await api.GET("/units/unfiled")),
  });
  const file = useMutation({
    mutationFn: async (unitId: string) =>
      unwrap(
        await api.POST("/units/{unit_id}/file-unfiled", { params: { path: { unit_id: unitId } } }),
      ),
    onSuccess: (filed) => {
      toast.success(`${filed.added} ${filed.added === 1 ? "candidate" : "candidates"} filed.`);
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  const count = unfiled.data?.unfiled ?? 0;
  // A unit archived since it was chosen is no choice any more.
  const into = units.some((one) => one.id === target) ? target : "";
  if (!count || units.length === 0) return null;
  return (
    <Alert>
      <AlertTitle>
        {count} {count === 1 ? "candidate is" : "candidates are"} in no unit
      </AlertTitle>
      <AlertDescription className="space-y-3">
        <p>
          Only admins and staff who see every unit find them. File them into a unit to give that
          unit&apos;s staff a record of each; you can refer or archive individual candidates later.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <UnitSelect label="File them into" units={units} value={into} onChange={setTarget} />
          <Button
            variant="outline"
            disabled={!into || file.isPending}
            onClick={() => file.mutate(into)}
          >
            {file.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            File {count === 1 ? "it" : `all ${count}`}
          </Button>
        </div>
      </AlertDescription>
    </Alert>
  );
}

function RenameDialog({ unit, onClose }: { unit: UnitView | null; onClose: () => void }) {
  const refresh = useRefresh();
  const [name, setName] = useState("");
  const [shown, setShown] = useState<string | null>(null);
  // Counts openings: an answer to an earlier opening, even for this unit, closes nothing.
  const [opening, setOpening] = useState(0);
  if (unit && shown !== unit.id) {
    setShown(unit.id);
    setName(unit.name);
    setOpening((n) => n + 1);
  }
  const save = useMutation({
    mutationFn: async (input: { id: string; name: string; opening: number }) =>
      unwrap(
        await api.PATCH("/units/{unit_id}", {
          params: { path: { unit_id: input.id } },
          body: { name: input.name },
        }),
      ),
    onSuccess: (_, input) => {
      refresh();
      // Closed only if it still shows that unit: a late answer leaves another unit's dialog be.
      if (unit?.id === input.id && opening === input.opening) {
        setShown(null);
        onClose();
      }
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <Dialog
      open={unit !== null}
      onOpenChange={(open) => {
        if (!open) {
          setShown(null);
          onClose();
        }
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Rename {unit?.name}</DialogTitle>
          <DialogDescription>Its records, people and cases stay as they are.</DialogDescription>
        </DialogHeader>
        <form
          id="rename-unit"
          onSubmit={(event) => {
            event.preventDefault();
            if (unit) save.mutate({ id: unit.id, name: name.trim(), opening });
          }}
        >
          <Label htmlFor="rename-unit-name" className="sr-only">
            Name
          </Label>
          <Input
            id="rename-unit-name"
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
          />
        </form>
        <DialogFooter>
          <Button type="submit" form="rename-unit" disabled={save.isPending || !name.trim()}>
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ArchiveDialog({ unit, onClose }: { unit: UnitView | null; onClose: () => void }) {
  const refresh = useRefresh();
  // As for renaming: only an answer to this opening closes the dialog.
  const [shown, setShown] = useState<string | null>(null);
  const [opening, setOpening] = useState(0);
  if ((unit?.id ?? null) !== shown) {
    setShown(unit?.id ?? null);
    if (unit) setOpening((n) => n + 1);
  }
  const archive = useMutation({
    mutationFn: async (input: { id: string; opening: number }) =>
      unwrap(
        await api.POST("/units/{unit_id}/archive", { params: { path: { unit_id: input.id } } }),
      ),
    onSuccess: (done, input) => {
      toast.success(`Archived ${done.name}.`);
      refresh();
      if (unit?.id === input.id && opening === input.opening) onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <AlertDialog open={unit !== null} onOpenChange={(open) => !open && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Archive {unit?.name}?</AlertDialogTitle>
          <AlertDialogDescription>
            It takes no new candidates, cases, templates or invites, and its staff lose its CV
            database. Its records and closed cases are kept.
            {unit &&
              unit.open_cases > 0 &&
              ` It has ${unit.open_cases} open ${unit.open_cases === 1 ? "case" : "cases"}: close them first.`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep it</AlertDialogCancel>
          <AlertDialogAction
            disabled={archive.isPending || (unit?.open_cases ?? 0) > 0}
            onClick={(event) => {
              event.preventDefault();
              if (unit) archive.mutate({ id: unit.id, opening });
            }}
          >
            Archive
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** One unit's people: staff who use its CV database (admins grant it) and the people listed in it. */
function UnitPeople({
  unit,
  admin,
  onClose,
}: {
  unit: UnitView | null;
  admin: boolean;
  onClose: () => void;
}) {
  const refresh = useRefresh();
  const [email, setEmail] = useState("");
  // The email being typed belongs to the unit it was typed for: another unit starts blank.
  const [draftFor, setDraftFor] = useState<string | null>(null);
  if (unit && draftFor !== unit.id) {
    setDraftFor(unit.id);
    setEmail("");
  }
  const archived = Boolean(unit?.archived_at);
  const people = useQuery({
    queryKey: ["units", "people", unit?.id],
    enabled: unit !== null,
    queryFn: async () =>
      unwrap(await api.GET("/units/{unit_id}/people", { params: { path: { unit_id: unit!.id } } })),
  });
  const staff = useQuery({
    queryKey: ["users"],
    enabled: unit !== null && admin,
    queryFn: async () => unwrap(await api.GET("/users")),
  });
  const done = () => {
    refresh();
    void people.refetch();
  };
  const grant = useMutation({
    mutationFn: async (input: { userId: string; on: boolean }) => {
      const params = { path: { unit_id: unit!.id, user_id: input.userId } };
      return input.on
        ? unwrap(await api.PUT("/units/{unit_id}/grants/{user_id}", { params }))
        : unwrap(await api.DELETE("/units/{unit_id}/grants/{user_id}", { params }));
    },
    onSuccess: done,
    onError: (error) => toast.error(error.message),
  });
  const add = useMutation({
    mutationFn: async (input: { unitId: string; unitName: string; email: string }) =>
      unwrap(
        await api.POST("/units/{unit_id}/members", {
          params: { path: { unit_id: input.unitId } },
          body: { email: input.email },
        }),
      ),
    onSuccess: (person, input) => {
      toast.success(`${person.name} is among ${input.unitName}'s people.`);
      // Only if the sheet still shows that unit: a late answer must not clear another's draft.
      setEmail((typed) => (draftFor === input.unitId && typed.trim() === input.email ? "" : typed));
      done();
    },
    onError: (error) => toast.error(error.message),
  });
  const remove = useMutation({
    mutationFn: async (userId: string) =>
      unwrap(
        await api.DELETE("/units/{unit_id}/members/{user_id}", {
          params: { path: { unit_id: unit!.id, user_id: userId } },
        }),
      ),
    onSuccess: done,
    onError: (error) => toast.error(error.message),
  });
  const granted = new Set(people.data?.filter((one) => one.granted).map((one) => one.id));
  const allStaff = (staff.data ?? []).filter((one) => one.role === "staff" && one.active);
  const listed = (people.data ?? []).filter((one) => one.member);

  return (
    <Sheet open={unit !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-md">
        <SheetHeader>
          <SheetTitle>{unit?.name}</SheetTitle>
          <SheetDescription>
            {unit?.records ?? 0} {unit?.records === 1 ? "candidate" : "candidates"} ·{" "}
            {unit?.open_cases ?? 0} open {unit?.open_cases === 1 ? "case" : "cases"}
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-6 px-4 pb-6">
          <section aria-labelledby="unit-staff" className="space-y-2">
            <h3 id="unit-staff" className="text-sm font-semibold">
              Staff who use its CV database
            </h3>
            {archived && (
              <p className="text-xs text-muted-foreground">
                Archived: kept as it was, for the record. Its grants no longer give access.
              </p>
            )}
            {admin && !archived && !people.isSuccess ? (
              people.isError ? (
                <p className="text-sm text-destructive" role="alert">
                  Could not load who uses it. {people.error.message}
                </p>
              ) : (
                <p className="text-sm text-muted-foreground">Loading…</p>
              )
            ) : admin && !archived ? (
              allStaff.length === 0 ? (
                <p className="text-sm text-muted-foreground">No staff accounts yet.</p>
              ) : (
                <ul className="divide-y rounded-lg border">
                  {allStaff.map((user) => (
                    <li key={user.id} className="flex items-center justify-between gap-3 px-3 py-2">
                      <span className="min-w-0 text-sm">
                        <span className="font-medium">{user.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {user.all_units ? "Sees every unit already" : user.email}
                        </span>
                      </span>
                      <Switch
                        aria-label={
                          user.all_units
                            ? `${user.name} has a grant to ${unit?.name} too, for if they stop seeing every unit`
                            : `${user.name} uses ${unit?.name}'s CV database`
                        }
                        checked={granted.has(user.id)}
                        disabled={grant.isPending}
                        onCheckedChange={(on) => grant.mutate({ userId: user.id, on })}
                      />
                    </li>
                  ))}
                </ul>
              )
            ) : (
              <ul className="text-sm">
                {(people.data ?? [])
                  .filter((one) => one.granted)
                  .map((one) => (
                    <li key={one.id}>{one.name}</li>
                  ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="unit-members" className="space-y-2">
            <h3 id="unit-members" className="text-sm font-semibold">
              People listed in it
            </h3>
            <p className="text-xs text-muted-foreground">
              The people you pick committees from. Listing someone gives them no access: a member
              sees only the cases they are assigned to.
            </p>
            {!archived && (
              <form
                className="flex gap-2"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (unit)
                    add.mutate({ unitId: unit.id, unitName: unit.name, email: email.trim() });
                }}
              >
                <Label htmlFor="unit-member-email" className="sr-only">
                  Email of an existing account
                </Label>
                <Input
                  id="unit-member-email"
                  type="email"
                  placeholder="Their exact email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  className="h-8"
                />
                <Button type="submit" size="sm" disabled={add.isPending || !email.trim()}>
                  Add
                </Button>
              </form>
            )}
            {listed.length > 0 && (
              <ul className="divide-y rounded-lg border">
                {listed.map((one) => (
                  <li key={one.id} className="flex items-center justify-between gap-3 px-3 py-2">
                    <span className="min-w-0 text-sm">
                      <span className="font-medium">{one.name}</span>{" "}
                      <Badge variant="outline" className="ml-1 capitalize">
                        {one.role}
                      </Badge>
                      <span className="block truncate text-xs text-muted-foreground">
                        {one.email}
                      </span>
                    </span>
                    {!archived && (
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`Take ${one.name} off ${unit?.name}`}
                        disabled={remove.isPending}
                        onClick={() => remove.mutate(one.id)}
                      >
                        <Trash2 />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {!archived && (
              <p className="text-xs text-muted-foreground">
                Someone without an account: invite them from People, choosing this unit.
              </p>
            )}
          </section>
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** Admins: staff who see every unit's CV database. */
function Everything() {
  const refresh = useRefresh();
  const users = useQuery({
    queryKey: ["users"],
    queryFn: async () => unwrap(await api.GET("/users")),
  });
  const set = useMutation({
    mutationFn: async (input: { userId: string; on: boolean }) =>
      unwrap(
        await api.PUT("/users/{user_id}/all-units", {
          params: { path: { user_id: input.userId } },
          body: { on: input.on },
        }),
      ),
    onSuccess: refresh,
    onError: (error) => toast.error(error.message),
  });
  const staff = (users.data ?? []).filter((one) => one.role === "staff" && one.active);
  if (staff.length === 0) return null;
  return (
    <section aria-labelledby="everything-heading" className="space-y-2">
      <h2 id="everything-heading" className="text-sm font-semibold">
        Staff who see every unit
      </h2>
      <ul className="divide-y rounded-lg border">
        {staff.map((user) => (
          <li key={user.id} className="flex items-center justify-between gap-3 px-3 py-2">
            <span className="min-w-0 text-sm">
              <span className="font-medium">{user.name}</span>
              <span className="block truncate text-xs text-muted-foreground">{user.email}</span>
            </span>
            <Switch
              aria-label={`${user.name} sees every unit`}
              checked={user.all_units ?? false}
              disabled={set.isPending}
              onCheckedChange={(on) => set.mutate({ userId: user.id, on })}
            />
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">
        They see every candidate, including those in no unit, and may use the assistant. Everyone
        else on staff sees only the units granted them.
      </p>
    </section>
  );
}

export function UnitsPage() {
  const session = useSession();
  const role = session.data?.user?.role;
  const admin = role === "admin";
  const { on, ready } = useUnits();
  const [showArchived, setShowArchived] = useState(false);
  // Ids, resolved against the latest list: a sheet or dialog always shows the unit as it is now
  // (an open case closed elsewhere, a rename), and closes if the unit leaves the list.
  const [openId, setOpen] = useState<string | null>(null);
  const [renamingId, setRenaming] = useState<string | null>(null);
  const [archivingId, setArchiving] = useState<string | null>(null);
  const units = useQuery({
    queryKey: ["units", "list", { archived: showArchived }],
    enabled: on,
    queryFn: async () =>
      unwrap(await api.GET("/units", { params: { query: { archived: showArchived } } })),
  });
  const live = (units.data ?? []).filter((one) => !one.archived_at);
  const current = (id: string | null) => units.data?.find((one) => one.id === id) ?? null;

  if (session.data && role !== "admin" && role !== "staff") {
    return (
      <main className="mx-auto w-full max-w-xl flex-1 px-4 py-16 text-sm text-muted-foreground sm:px-6">
        Only admins and staff see this page.
      </main>
    );
  }
  return (
    <main className="mx-auto w-full max-w-[960px] flex-1 space-y-6 px-4 py-6 sm:px-6">
      <div className="space-y-1">
        <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
          <Link href="/people">
            <ArrowLeft data-icon="inline-start" />
            People
          </Link>
        </Button>
        <h1 className="text-lg font-semibold tracking-tight">Units</h1>
        <p className="text-sm text-muted-foreground">
          {admin
            ? "Departments, labs or teams, each with its own part of the CV database."
            : "The units whose CV database you use, and their people."}
        </p>
      </div>

      {ready &&
        !on &&
        (admin ? (
          <TurnOn />
        ) : (
          <p className="text-sm text-muted-foreground">Units are off on this install.</p>
        ))}

      {on && (
        <>
          {admin && <NewUnit />}
          {admin && <Unfiled units={live} />}
          <section aria-labelledby="units-heading" className="space-y-2">
            <div className="flex items-center justify-between gap-3">
              <h2 id="units-heading" className="text-sm font-semibold">
                {admin ? "All units" : "Your units"}
              </h2>
              {admin && (
                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Switch size="sm" checked={showArchived} onCheckedChange={setShowArchived} />
                  Show archived
                </label>
              )}
            </div>
            {units.data?.length === 0 ? (
              <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
                {admin
                  ? "No units yet. Make the first one above."
                  : "You have no unit yet: an admin grants you one."}
              </p>
            ) : (
              <div className="overflow-x-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Unit</TableHead>
                      <TableHead className="text-right">Candidates</TableHead>
                      <TableHead className="text-right max-sm:hidden">Staff</TableHead>
                      <TableHead className="text-right max-sm:hidden">People</TableHead>
                      <TableHead className="text-right">
                        <span className="max-sm:hidden">Open cases</span>
                        <span className="sm:hidden">Open</span>
                      </TableHead>
                      {admin && <TableHead className="w-0" />}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {units.data?.map((unit) => (
                      <TableRow
                        key={unit.id}
                        className={unit.archived_at ? "text-muted-foreground" : undefined}
                      >
                        <TableCell className="font-medium">
                          <button
                            type="button"
                            className="inline-flex items-center gap-1 text-left underline-offset-4 hover:underline focus-visible:underline"
                            onClick={() => setOpen(unit.id)}
                          >
                            {unit.name}
                            <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />
                          </button>
                          {unit.archived_at && (
                            <Badge variant="outline" className="ml-2">
                              Archived
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{unit.records}</TableCell>
                        <TableCell className="text-right tabular-nums max-sm:hidden">
                          {unit.staff}
                        </TableCell>
                        <TableCell className="text-right tabular-nums max-sm:hidden">
                          {unit.members}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{unit.open_cases}</TableCell>
                        {admin && (
                          <TableCell>
                            {!unit.archived_at && (
                              <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                  <Button
                                    size="icon-sm"
                                    variant="ghost"
                                    aria-label={`More for ${unit.name}`}
                                  >
                                    <MoreHorizontal />
                                  </Button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent align="end">
                                  <DropdownMenuItem onSelect={() => setOpen(unit.id)}>
                                    People
                                  </DropdownMenuItem>
                                  <DropdownMenuItem onSelect={() => setRenaming(unit.id)}>
                                    Rename
                                  </DropdownMenuItem>
                                  <DropdownMenuItem
                                    variant="destructive"
                                    onSelect={() => setArchiving(unit.id)}
                                  >
                                    Archive…
                                  </DropdownMenuItem>
                                </DropdownMenuContent>
                              </DropdownMenu>
                            )}
                          </TableCell>
                        )}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </section>
          {admin && <Everything />}
        </>
      )}
      <UnitPeople unit={current(openId)} admin={admin} onClose={() => setOpen(null)} />
      <RenameDialog unit={current(renamingId)} onClose={() => setRenaming(null)} />
      <ArchiveDialog unit={current(archivingId)} onClose={() => setArchiving(null)} />
    </main>
  );
}
