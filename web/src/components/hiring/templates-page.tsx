"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleAlert, LoaderCircle, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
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
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useUnits } from "@/lib/queries";
import { UnitSelect } from "@/components/units/unit-select";
import { useUnitChoice } from "@/components/units/use-unit-choice";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { cn } from "cn";
import { TemplateForm } from "./template-form";
import { day, describeRules } from "./words";

type Checked = components["schemas"]["Checked"];
type TemplateDetail = components["schemas"]["TemplateDetail"];
type TemplateSummary = components["schemas"]["TemplateSummary"];

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What deleting does to this template, said before it is done. */
function deletingSays(template: TemplateDetail): string {
  if (template.cases > 0) {
    const open = template.open_cases > 0 ? `, ${template.open_cases} still open` : "";
    return (
      `${plural(template.cases, "case follows", "cases follow")} this template${open}. ` +
      "They keep the version they started with and carry on as before. The template leaves " +
      "this list, no new case can use it, and it can no longer be edited."
    );
  }
  const versions = template.versions.length;
  return versions > 0
    ? `No case has used it. Its draft and ${plural(versions, "published version", "published versions")} are deleted.`
    : "It was never published. Its draft is deleted.";
}

function DeleteTemplate({
  template,
  onDeleted,
}: {
  template: TemplateDetail;
  onDeleted: () => void;
}) {
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/templates/{template_id}", {
          params: { path: { template_id: template.id } },
        }),
      ),
    onSuccess: (done) => {
      toast.success(
        done.removed
          ? `Deleted ${template.name}.`
          : `Deleted ${template.name}. Its ${plural(done.cases, "case keeps", "cases keep")} their version.`,
      );
      setAsking(false);
      // Out of the list at once, so the editor does not reload a template that is gone.
      client.setQueryData<TemplateSummary[]>(["templates"], (old) =>
        old?.filter((one) => one.id !== template.id),
      );
      onDeleted();
      client.removeQueries({ queryKey: ["template", template.id] });
      void client.invalidateQueries({ queryKey: ["templates"] });
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <>
      <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setAsking(true)}>
        <Trash2 data-icon="inline-start" />
        Delete
      </Button>
      <AlertDialog
        open={asking}
        // Once the delete is sent, only its answer closes the dialog: cancelling could not stop it.
        onOpenChange={(open) => (open || !remove.isPending) && setAsking(open)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {template.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              {deletingSays(template)} This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>Keep it</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={remove.isPending}
              onClick={(event) => {
                event.preventDefault();
                remove.mutate();
              }}
            >
              {remove.isPending && (
                <LoaderCircle className="animate-spin" data-icon="inline-start" />
              )}
              Delete template
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

const BLANK = `name: New template
stages:
  - name: Review
    form:
      - id: overall
        type: scale
        label: Overall
        scale: 5
`;

/** Validates as the admin types, a moment after they stop. */
function useChecked(source: string) {
  const [checked, setChecked] = useState<Checked | null>(null);
  useEffect(() => {
    const timer = setTimeout(async () => {
      const result = await api.POST("/templates/validate", { body: { source } });
      if (result.data) setChecked(result.data);
    }, 400);
    return () => clearTimeout(timer);
  }, [source]);
  return checked;
}

function Editor({ id, onDeleted }: { id: string; onDeleted: () => void }) {
  const client = useQueryClient();
  const template = useQuery({
    queryKey: ["template", id],
    queryFn: async () =>
      unwrap(await api.GET("/templates/{template_id}", { params: { path: { template_id: id } } })),
  });
  const [source, setSource] = useState<string | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  if (template.data && loadedFor !== id) {
    setLoadedFor(id);
    setSource(template.data.draft);
  }
  const text = source ?? "";
  const checked = useChecked(text);
  const latest = template.data?.versions[0];
  const unchanged = latest?.source === text;

  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["templates"] });
    void client.invalidateQueries({ queryKey: ["template", id] });
  };
  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/templates/{template_id}", {
          params: { path: { template_id: id } },
          body: { source: text },
        }),
      ),
    onSuccess: () => {
      toast.success("Draft saved.");
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  const publish = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/templates/{template_id}/publish", {
          params: { path: { template_id: id } },
          body: { source: text },
        }),
      ),
    onSuccess: (made) => {
      toast.success(
        `Published as version ${made.number}. New cases use it; open cases keep theirs.`,
      );
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });

  if (!template.data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const ok = checked?.ok === true;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">{template.data.name}</h2>
          {latest ? (
            <Badge variant="secondary">Version {latest.number}</Badge>
          ) : (
            <Badge variant="outline">Not published</Badge>
          )}
          {latest && !unchanged && <Badge variant="outline">Draft differs</Badge>}
          <DeleteTemplate template={template.data} onDeleted={onDeleted} />
        </div>
        <Tabs defaultValue="form" className="gap-3">
          <TabsList>
            <TabsTrigger value="form">Form</TabsTrigger>
            <TabsTrigger value="yaml">YAML</TabsTrigger>
          </TabsList>
          <TabsContent value="form">
            <TemplateForm source={text} onChange={setSource} />
          </TabsContent>
          <TabsContent value="yaml" className="space-y-1.5">
            <Textarea
              aria-label="Template, in YAML"
              spellCheck={false}
              wrap="off"
              value={text}
              onChange={(event) => setSource(event.target.value)}
              className="min-h-[28rem] overflow-x-auto font-mono text-xs leading-relaxed whitespace-pre"
            />
            <p className="text-xs text-muted-foreground">
              The form and the YAML are the same template: edits on either show on the other, and
              comments here are kept.
            </p>
          </TabsContent>
        </Tabs>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" disabled={save.isPending} onClick={() => save.mutate()}>
            Save draft
          </Button>
          <Button disabled={!ok || unchanged || publish.isPending} onClick={() => publish.mutate()}>
            {publish.isPending && (
              <LoaderCircle className="animate-spin" data-icon="inline-start" />
            )}
            Publish {latest ? `version ${latest.number + 1}` : "version 1"}
          </Button>
          <p className="text-xs text-muted-foreground">
            A published version never changes. Cases keep the version they started with.
          </p>
        </div>
      </div>
      <aside className="space-y-4 self-start lg:sticky lg:top-16" aria-label="Check">
        {checked === null ? (
          <p className="text-sm text-muted-foreground">Checking…</p>
        ) : checked.ok && checked.doc ? (
          <div className="space-y-3">
            <p className="flex items-center gap-1.5 text-sm font-medium text-emerald-700 dark:text-emerald-400">
              <CircleCheck className="size-4" aria-hidden /> Valid
            </p>
            {checked.doc.stages.map((stage, index) => (
              <div key={index} className="rounded-lg border p-3 text-sm">
                <p className="font-medium">
                  {index + 1}. {stage.name}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {stage.form.length} question{stage.form.length === 1 ? "" : "s"} · recommendation:{" "}
                  {(stage.recommendation ?? []).join(" / ")}
                </p>
                <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                  {describeRules(stage).map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        ) : (
          <div className="space-y-2" role="alert">
            <p className="flex items-center gap-1.5 text-sm font-medium text-destructive">
              <CircleAlert className="size-4" aria-hidden /> Not valid yet
            </p>
            <ul className="space-y-1.5 text-xs">
              {(checked.problems ?? []).map((problem) => (
                <li key={problem} className="rounded-md bg-destructive/5 px-2 py-1.5 font-mono">
                  {problem}
                </li>
              ))}
            </ul>
          </div>
        )}
        {template.data.versions.length > 0 && (
          <div className="space-y-1.5">
            <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              Published
            </h3>
            <ul className="space-y-1 text-xs">
              {template.data.versions.map((version) => (
                <li key={version.id} className="flex justify-between gap-2">
                  <span>Version {version.number}</span>
                  <span className="text-muted-foreground tabular-nums">
                    {day(version.published_at)}
                    {version.published_by_name ? ` · ${version.published_by_name}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </aside>
    </div>
  );
}

export function TemplatesPage() {
  const client = useQueryClient();
  const templates = useQuery({
    queryKey: ["templates"],
    queryFn: async () => unwrap(await api.GET("/templates")),
  });
  const starters = useQuery({
    queryKey: ["template-starters"],
    queryFn: async () => unwrap(await api.GET("/templates/starters")),
    staleTime: Infinity,
  });
  const [chosen, setChosen] = useState<string | null>(null);
  const selected = chosen ?? templates.data?.[0]?.id ?? null;
  const units = useUnits();
  // With units on: the unit a new template is for; none means every unit's cases may follow it.
  const forUnit = useUnitChoice(units, units.units);
  // A unit missing from the live list was archived; a template with no unit is for every unit.
  const unitOf = (id?: string | null) =>
    !id ? "Every unit" : (units.units.find((one) => one.id === id)?.name ?? "Archived unit");
  const create = useMutation({
    mutationFn: async (source: string) =>
      unwrap(await api.POST("/templates", { body: { source, unit_id: forUnit.unit || null } })),
    onSuccess: (made) => {
      void client.invalidateQueries({ queryKey: ["templates"] });
      setChosen(made.id);
    },
    onError: (error) => toast.error(error.message),
  });

  return (
    <main className="mx-auto w-full max-w-[1200px] flex-1 space-y-6 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">Hiring templates</h1>
          <p className="text-sm text-muted-foreground">
            The stages a case goes through, what each evaluator fills in, and who sees what when.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {forUnit.pick && (
            <UnitSelect
              label="New templates are for"
              units={units.units}
              value={forUnit.value}
              onChange={forUnit.choose}
              none="Every unit"
              className="w-[12rem]"
            />
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                disabled={forUnit.unit === null || create.isPending}
                title={
                  forUnit.stale ? "That unit is no longer available: choose another." : undefined
                }
              >
                <Plus data-icon="inline-start" />
                New template
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => create.mutate(BLANK)}>Blank</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuLabel className="text-xs text-muted-foreground">
                Start from
              </DropdownMenuLabel>
              {starters.data?.map((starter) => (
                <DropdownMenuItem key={starter.name} onSelect={() => create.mutate(starter.source)}>
                  {starter.title}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
      {templates.data?.length === 0 && (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          No templates yet. Start from one of the ready-made ones under New template, then publish
          it so staff can open cases with it.
        </p>
      )}
      {templates.data && templates.data.length > 0 && (
        <div className="grid gap-6 md:grid-cols-[14rem_minmax(0,1fr)]">
          <nav
            aria-label="Templates"
            className="flex flex-col gap-0.5 max-md:flex-row max-md:flex-wrap"
          >
            {templates.data.map((one) => (
              <button
                key={one.id}
                type="button"
                onClick={() => setChosen(one.id)}
                aria-current={one.id === selected ? "true" : undefined}
                className={cn(
                  "rounded-md px-2.5 py-1.5 text-left text-sm",
                  one.id === selected
                    ? "bg-muted font-medium"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <span className="block truncate">{one.name}</span>
                <span className="block text-xs font-normal text-muted-foreground">
                  {one.latest ? `Version ${one.latest}` : "Draft only"}
                  {units.on && units.ready && ` · ${unitOf(one.unit_id)}`}
                </span>
              </button>
            ))}
          </nav>
          {selected && <Editor key={selected} id={selected} onDeleted={() => setChosen(null)} />}
        </div>
      )}
    </main>
  );
}
