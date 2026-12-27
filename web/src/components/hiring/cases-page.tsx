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
import { api, unwrap } from "@/lib/api/client";
import { useSession } from "@/lib/queries";
import type { components } from "@/lib/api/schema";
import { day, ROLE_LABEL } from "./words";

type MyAssignment = components["schemas"]["MyAssignment"];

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
            Open a case from a candidate&apos;s page: More actions, then Start a hiring case.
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
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {one.template_name} v{one.template_number}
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
  const templates = useQuery({
    queryKey: ["templates"],
    queryFn: async () => unwrap(await api.GET("/templates")),
    enabled: open,
  });
  const published = (templates.data ?? []).filter((one) => one.latest);
  const [templateId, setTemplateId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [declared, setDeclared] = useState(false);
  const versions = published.find((one) => one.id === templateId)?.versions ?? [];
  const [title, setTitle] = useState("");
  const [position, setPosition] = useState("");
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
            disabled={!versionId || !declared || start.isPending}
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

/** What a row of the inbox asks of the person now, most pressing first. */
function nextStep(parts: MyAssignment[]): {
  label: string;
  tone: "act" | "wait" | "done";
  href?: string;
} {
  const first = parts[0];
  const caseHref = `/cases/${first.case_id}`;
  if (first.must_declare) return { label: "Conflict question first", tone: "act", href: caseHref };
  const evaluating = parts.find(
    (one) => one.role === "evaluator" && (one.mine === "to_do" || one.mine === "draft"),
  );
  if (evaluating && evaluating.stage_state === "evaluating")
    return {
      label: evaluating.mine === "draft" ? "Draft saved — finish it" : "Evaluate",
      tone: "act",
      href: `${caseHref}/stages/${evaluating.stage_idx}`,
    };
  const late = parts.find(
    (one) =>
      one.role === "evaluator" &&
      (one.mine === "to_do" || one.mine === "draft") &&
      one.stage_state === "revealed",
  );
  if (late)
    return {
      label: "Revealed — submit yours to read the others",
      tone: "act",
      href: `${caseHref}/stages/${late.stage_idx}`,
    };
  const revealed = parts.find((one) => one.stage_state === "revealed");
  if (revealed)
    return {
      label: "Revealed — read and discuss",
      tone: "act",
      href: `${caseHref}/stages/${revealed.stage_idx}`,
    };
  if (parts.some((one) => one.stage_state === "waiting" && one.role === "evaluator"))
    return { label: "Waiting for the stage to open", tone: "wait", href: caseHref };
  if (parts.some((one) => one.mine === "submitted" && one.stage_state === "evaluating"))
    return { label: "Submitted — waiting for the others", tone: "done", href: caseHref };
  return { label: "Nothing to do now", tone: "done", href: caseHref };
}

/** A member's home: the cases they are in, one row each, with any declaration still owed. */
export function Inbox({ name }: { name: string }) {
  const mine = useQuery({
    queryKey: ["assignments-mine"],
    queryFn: async () => unwrap(await api.GET("/assignments/mine")),
  });
  const byCase = new Map<string, NonNullable<typeof mine.data>>();
  for (const one of mine.data ?? []) {
    if (one.case_state !== "open") continue;
    byCase.set(one.case_id, [...(byCase.get(one.case_id) ?? []), one]);
  }
  const cases = [...byCase.values()];
  return (
    <main className="mx-auto w-full max-w-2xl flex-1 space-y-5 px-4 py-10 sm:px-6">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-balance">Welcome, {name}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {mine.isPending
            ? "Loading your assignments…"
            : cases.length === 0
              ? "Nothing is assigned to you yet. When you are asked to evaluate a candidate, it will appear here."
              : "The candidates you are asked to evaluate."}
        </p>
      </div>
      {cases.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {cases.map((parts) => {
            const first = parts[0];
            const step = nextStep(parts);
            const due = parts
              .map((one) => one.deadline)
              .filter((one): one is string => Boolean(one))
              .sort()[0];
            return (
              <li key={first.case_id}>
                <Link
                  href={step.href ?? `/cases/${first.case_id}`}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 hover:bg-muted/50"
                >
                  <span className="font-medium">{first.candidate_name}</span>
                  <span className="text-sm text-muted-foreground">
                    {parts
                      .map(
                        (one) =>
                          `${ROLE_LABEL[one.role]}${one.stage_name ? ` · ${one.stage_name}` : ""}`,
                      )
                      .join("; ")}
                    {due ? ` · first due ${day(due)}` : ""}
                  </span>
                  <Badge
                    variant={step.tone === "act" ? "default" : "outline"}
                    className={
                      first.must_declare
                        ? "ml-auto border-amber-400 bg-transparent text-amber-800 dark:text-amber-300"
                        : step.tone === "act"
                          ? "ml-auto"
                          : "ml-auto font-normal text-muted-foreground"
                    }
                  >
                    {step.label}
                  </Badge>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </main>
  );
}
