"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
import { useSession, useUnits } from "@/lib/queries";
import { StageStrip } from "./process-tab";
import { inboxRows } from "./inbox";
import { day, moment, ROLE_LABEL } from "./words";

/** Every case the signed-in person can see: all of them for staff and admins. */
export function CasesPage() {
  const cases = useQuery({
    queryKey: ["cases"],
    queryFn: async () => unwrap(await api.GET("/cases")),
  });
  const admin = useSession().data?.user?.role === "admin";
  return (
    <main className="mx-auto w-full max-w-[1200px] flex-1 space-y-5 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">Hiring cases</h1>
          <p className="text-sm text-muted-foreground">
            Open a case from a candidate&apos;s page, on its Process tab.
          </p>
        </div>
        {admin && (
          <Button variant="outline" asChild>
            <Link href="/templates">Templates</Link>
          </Button>
        )}
      </div>
      {cases.data?.length === 0 && (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          No cases yet.
        </p>
      )}
      {cases.data && cases.data.length > 0 && (
        <div className="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Case</TableHead>
                <TableHead>Template</TableHead>
                <TableHead>Stages</TableHead>
                <TableHead>Your part</TableHead>
                <TableHead>Opened</TableHead>
                <TableHead>State</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {cases.data.map((one) => (
                <TableRow key={one.id}>
                  <TableCell>
                    <Link className="font-medium hover:underline" href={`/cases/${one.id}`}>
                      {one.title}
                    </Link>
                    {one.position_ref && (
                      <span className="block text-xs text-muted-foreground">
                        {one.position_ref}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {one.template_name} v{one.template_number}
                  </TableCell>
                  <TableCell>
                    <StageStrip stages={one.stages ?? []} />
                  </TableCell>
                  <TableCell>
                    {one.must_declare ? (
                      <Badge variant="outline">Declaration owed</Badge>
                    ) : (
                      one.my_roles.map((role) => ROLE_LABEL[role]).join(", ") || "—"
                    )}
                  </TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">
                    {day(one.opened_at)}
                  </TableCell>
                  <TableCell>
                    {one.state === "open" ? (
                      <Badge variant="secondary">Open</Badge>
                    ) : (
                      <Badge variant="outline">Closed{one.outcome ? `: ${one.outcome}` : ""}</Badge>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </main>
  );
}

/** From a candidate's page: pick a published template and open a case, coordinated by you. */
export function StartCaseDialog({
  candidateId,
  candidateName,
  open,
  onClose,
}: {
  candidateId: string;
  candidateName: string;
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const units = useUnits();
  const templates = useQuery({
    queryKey: ["templates"],
    queryFn: async () => unwrap(await api.GET("/templates")),
    enabled: open,
  });
  // With units on, the case is for one of the units holding the candidate, fixed once it opens.
  const held = useQuery({
    queryKey: ["units", "candidate", candidateId],
    enabled: open && units.on,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/units", {
          params: { path: { candidate_id: candidateId } },
        }),
      ),
  });
  const holding = (held.data?.records ?? [])
    .filter((one) => one.yours && !one.archived_at)
    .map((one) => ({ id: one.unit_id, name: one.unit_name }));
  const unitChoice = useUnitChoice(units, holding, { known: !units.on || held.isSuccess });
  const unit = unitChoice.unit;
  // A unit's own templates only for that unit's cases; shared ones for every case.
  const published = (templates.data ?? []).filter(
    (one) => one.latest && (!one.unit_id || one.unit_id === unit),
  );
  const [chosenTemplate, setTemplateId] = useState("");
  const [chosenVersion, setVersionId] = useState("");
  const [declared, setDeclared] = useState(false);
  const [title, setTitle] = useState("");
  const [position, setPosition] = useState("");
  // Each opening starts afresh, for this candidate: nothing chosen for someone else carries over.
  const openedFor = open ? candidateId : null;
  const [shownFor, setShownFor] = useState<string | null>(null);
  if (openedFor !== shownFor) {
    setShownFor(openedFor);
    if (openedFor !== null) {
      unitChoice.choose("");
      setTemplateId("");
      setVersionId("");
      setDeclared(false);
      setTitle("");
      setPosition("");
    }
  }
  // Only what still fits the unit as it is now: a template of a unit no longer chosen, or a
  // version gone from the list, is no choice.
  const templateId = published.some((one) => one.id === chosenTemplate) ? chosenTemplate : "";
  const versions = published.find((one) => one.id === templateId)?.versions ?? [];
  const versionId = versions.some((one) => one.id === chosenVersion) ? chosenVersion : "";
  const needsUnit = unit === null;
  const start = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases", {
          body: {
            candidate_id: candidateId,
            template_version_id: versionId,
            no_conflict: true as const,
            title: title.trim() || null,
            position_ref: position.trim() || null,
            unit_id: unit || null,
          },
        }),
      ),
    onSuccess: (made) => router.push(`/cases/${made.id}`),
    onError: (error) => toast.error(error.message),
  });
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Start a hiring case</DialogTitle>
          <DialogDescription>
            For {candidateName}. You coordinate it: you assign the evaluators and close it.
          </DialogDescription>
        </DialogHeader>
        {templates.data && published.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No template is published yet. An admin publishes one on the Templates page.
          </p>
        ) : (
          <div className="space-y-3">
            {unitChoice.pick && (
              <div className="space-y-1.5">
                <Label htmlFor="case-unit">Unit</Label>
                <UnitSelect
                  id="case-unit"
                  units={holding}
                  value={unitChoice.value}
                  onChange={(next) => {
                    unitChoice.choose(next);
                    setTemplateId("");
                    setVersionId("");
                  }}
                  none={units.everything ? "No unit" : undefined}
                  className="w-full"
                />
                <p className="text-xs text-muted-foreground">
                  The unit&apos;s staff see the case on their Cases page. It cannot be changed
                  later.
                </p>
              </div>
            )}
            {unitChoice.only && (
              <p className="text-sm text-muted-foreground">
                For <span className="font-medium text-foreground">{unitChoice.only.name}</span>.
              </p>
            )}
            {unitChoice.none && (
              <p className="text-sm text-muted-foreground" role="status">
                None of your units has a record of {candidateName}, so you cannot open a case for
                them. Add them to one of your units first.
              </p>
            )}
            {unitChoice.stale && (
              <p className="text-sm text-muted-foreground" role="status">
                That unit no longer has a record of {candidateName}: choose another.
              </p>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="case-template">Template</Label>
              <Select
                value={templateId}
                onValueChange={(value) => {
                  setTemplateId(value);
                  // The newest version, unless a round already under way uses an earlier one.
                  setVersionId(published.find((one) => one.id === value)?.versions?.[0]?.id ?? "");
                }}
              >
                <SelectTrigger id="case-template" className="w-full">
                  <SelectValue placeholder="Choose a template" />
                </SelectTrigger>
                <SelectContent>
                  {published.map((one) => (
                    <SelectItem key={one.id} value={one.id}>
                      {one.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {versions.length > 1 && (
              <div className="space-y-1.5">
                <Label htmlFor="case-version">Version</Label>
                <Select value={versionId} onValueChange={setVersionId}>
                  <SelectTrigger id="case-version" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {versions.map((one, index) => (
                      <SelectItem key={one.id} value={one.id}>
                        Version {one.number}
                        {index === 0 ? " (newest)" : ""} · {day(one.published_at)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  Candidates for the same position should follow the same version.
                </p>
              </div>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="case-position">Position (optional)</Label>
              <Input
                id="case-position"
                value={position}
                maxLength={200}
                placeholder="e.g. Assistant Professor, NLP, 2027"
                onChange={(event) => setPosition(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="case-title">Title (optional)</Label>
              <Input
                id="case-title"
                value={title}
                maxLength={200}
                placeholder={`${candidateName} — template name`}
                onChange={(event) => setTitle(event.target.value)}
              />
            </div>
            <Label className="flex items-start gap-2 font-normal">
              <Checkbox
                checked={declared}
                onCheckedChange={(value) => setDeclared(value === true)}
                className="mt-0.5"
              />
              <span>
                I have no conflict of interest with {candidateName}.{" "}
                <span className="text-muted-foreground">
                  As coordinator you choose the evaluators, so you declare first.
                </span>
              </span>
            </Label>
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!versionId || !declared || needsUnit || start.isPending}
            onClick={() => start.mutate()}
          >
            {start.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            Start case
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Which case a row is, beside the candidate's name: its position, or else its title without the
 * name it starts with by default ("Chen Wei — Faculty search" reads "Faculty search"). */
function caseLabel(one: {
  position_ref?: string | null;
  case_title: string;
  candidate_name: string;
}) {
  if (one.position_ref) return one.position_ref;
  const prefix = `${one.candidate_name} — `;
  return one.case_title.startsWith(prefix) ? one.case_title.slice(prefix.length) : one.case_title;
}

/** A member's home: the cases they are in, one row each, with any declaration still owed. */
export function Inbox({ name }: { name: string }) {
  const mine = useQuery({
    queryKey: ["assignments-mine"],
    queryFn: async () => unwrap(await api.GET("/assignments/mine")),
  });
  // Read once, when the page opens: what is overdue does not change under the reader's eyes.
  const [now] = useState(() => Date.now());
  const rows = inboxRows(mine.data ?? [], now);
  const pressing = rows.filter((row) => row.step.tone === "act").length;
  return (
    <main className="mx-auto w-full max-w-2xl flex-1 space-y-5 px-4 py-10 sm:px-6">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-balance">Welcome, {name}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {mine.isPending
            ? "Loading your assignments…"
            : rows.length === 0
              ? "Nothing is assigned to you yet. When you are asked to evaluate a candidate, it will appear here."
              : pressing === 0
                ? "Nothing needs you right now. Your cases are below."
                : `${pressing} ${pressing === 1 ? "case needs" : "cases need"} you, most pressing first.`}
        </p>
      </div>
      {rows.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {rows.map(({ parts, step, due }) => {
            const first = parts[0];
            const declare = parts.some((one) => one.must_declare);
            return (
              <li key={first.case_id}>
                <Link
                  href={step.href}
                  className="flex flex-col gap-1.5 px-4 py-3 hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-none sm:flex-row sm:items-center sm:gap-3"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">{first.candidate_name}</span>
                    <span className="block text-sm text-muted-foreground">{caseLabel(first)}</span>
                    <span className="block text-sm text-muted-foreground">
                      {parts
                        .map(
                          (one) =>
                            `${ROLE_LABEL[one.role]}${one.stage_name ? ` · ${one.stage_name}` : ""}`,
                        )
                        .join("; ")}
                    </span>
                  </span>
                  <span className="flex flex-wrap items-center gap-2 sm:justify-end">
                    {due && (
                      <span
                        className={
                          due.overdue
                            ? "text-sm font-medium text-red-700 dark:text-red-400"
                            : "text-sm text-muted-foreground"
                        }
                      >
                        {(due.overdue ? "Overdue since " : "Due ") +
                          (due.text.length === 10 ? day(due.text) : moment(due.text))}
                      </span>
                    )}
                    <Badge
                      variant={step.tone === "act" ? "default" : "outline"}
                      className={
                        declare
                          ? "border-amber-400 bg-transparent text-amber-800 dark:text-amber-300"
                          : step.tone === "act"
                            ? ""
                            : "font-normal text-muted-foreground"
                      }
                    >
                      {step.label}
                    </Badge>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </main>
  );
}
