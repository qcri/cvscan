"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleAlert, LoaderCircle, Plus, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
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
import { day } from "./words";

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
  return (
    <EditorBody
      template={template.data}
      text={text}
      setSource={setSource}
      checked={checked}
      latest={latest}
      unchanged={unchanged}
      save={() => save.mutate()}
      saving={save.isPending}
      publish={() => publish.mutate()}
      publishing={publish.isPending}
      onDeleted={onDeleted}
    />
  );
}

/** Keeps a field the keyboard moves to clear of the app header and the sticky bar: the page's
 * scroll padding is their height, so focusing a field under them scrolls it into the open. */
function useScrollClearOf(bar: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    const element = bar.current;
    if (!element) return;
    const root = document.documentElement;
    const before = root.style.scrollPaddingTop;
    const apply = () => {
      // Where the bar sticks (below the app header) plus its own height: where it ends once stuck.
      const stuckAt = parseFloat(getComputedStyle(element).top) || 0;
      root.style.scrollPaddingTop = `${Math.ceil(stuckAt + element.offsetHeight) + 8}px`;
    };
    // The bar wraps on narrow screens, so its height is measured, not assumed.
    const observer = new ResizeObserver(apply);
    observer.observe(element);
    apply();
    return () => {
      observer.disconnect();
      root.style.scrollPaddingTop = before;
    };
  }, [bar]);
}

function EditorBody({
  template,
  text,
  setSource,
  checked,
  latest,
  unchanged,
  save,
  saving,
  publish,
  publishing,
  onDeleted,
}: {
  template: TemplateDetail;
  text: string;
  setSource: (next: string) => void;
  checked: Checked | null;
  latest: TemplateDetail["versions"][number] | undefined;
  unchanged: boolean;
  save: () => void;
  saving: boolean;
  publish: () => void;
  publishing: boolean;
  onDeleted: () => void;
}) {
  const bar = useRef<HTMLDivElement>(null);
  useScrollClearOf(bar);
  const ok = checked?.ok === true;
  const problems = checked && !checked.ok ? (checked.problems ?? []) : [];
  return (
    <div className="min-w-0 space-y-3">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">{template.name}</h2>
          {latest ? (
            <Badge variant="secondary">Version {latest.number}</Badge>
          ) : (
            <Badge variant="outline">Not published</Badge>
          )}
          {latest && !unchanged && <Badge variant="outline">Unpublished changes</Badge>}
          <DeleteTemplate template={template} onDeleted={onDeleted} />
        </div>
        <p className="text-xs text-muted-foreground">
          {latest
            ? `Published ${day(latest.published_at)}${latest.published_by_name ? ` by ${latest.published_by_name}` : ""}. `
            : ""}
          A published version never changes: cases keep the version they started with.
        </p>
      </div>
      <Tabs defaultValue="form" className="gap-3">
        {/* Stays in view while the form scrolls: switching view, the check and saving. */}
        <div
          ref={bar}
          className="sticky top-12 z-20 -mx-2 flex flex-wrap items-center gap-2 border-b bg-background/95 px-2 py-2 backdrop-blur"
        >
          <TabsList>
            <TabsTrigger value="form">Form</TabsTrigger>
            <TabsTrigger value="yaml">YAML</TabsTrigger>
          </TabsList>
          <CheckStatus checked={checked} />
          <div className="ml-auto flex items-center gap-2">
            <Button variant="outline" size="sm" disabled={saving} onClick={save}>
              Save draft
            </Button>
            <Button size="sm" disabled={!ok || unchanged || publishing} onClick={publish}>
              {publishing && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
              Publish {latest ? `version ${latest.number + 1}` : "version 1"}
            </Button>
          </div>
        </div>
        {problems.length > 0 && (
          <ul role="alert" aria-label="Problems to fix before publishing" className="space-y-1">
            {problems.map((problem) => (
              <li
                key={problem}
                className="rounded-md bg-destructive/5 px-2.5 py-1.5 font-mono text-xs text-destructive"
              >
                {problem}
              </li>
            ))}
          </ul>
        )}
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
    </div>
  );
}

/** Whether the template can be published, in a word. The problems themselves are listed below. */
function CheckStatus({ checked }: { checked: Checked | null }) {
  if (checked === null) return <span className="text-xs text-muted-foreground">Checking…</span>;
  if (checked.ok)
    return (
      <span className="flex items-center gap-1 text-xs font-medium text-emerald-700 dark:text-emerald-400">
        <CircleCheck className="size-3.5" aria-hidden /> Valid
      </span>
    );
  const n = checked.problems?.length ?? 0;
  return (
    <span className="flex items-center gap-1 text-xs font-medium text-destructive">
      <CircleAlert className="size-3.5" aria-hidden /> {plural(n, "problem", "problems")} to fix
    </span>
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
        <div className="grid gap-6 md:grid-cols-[13rem_minmax(0,1fr)]">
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
                <span className="line-clamp-2 block">{one.name}</span>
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
