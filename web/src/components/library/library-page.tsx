"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileUp, FolderSearch, Globe, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type ReactNode } from "react";
import { cn } from "cn";
import { useJobs, type Job } from "@/components/jobs";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { UnitSelect } from "@/components/units/unit-select";
import { type UnitChoice, useUnitChoice } from "@/components/units/use-unit-choice";
import { api, ApiError, BACKEND, detailOf, unwrap } from "@/lib/api/client";
import type { Capability, Facets, IngestResponse } from "@/lib/api/types";
import { degreeLabel } from "@/lib/filters";
import { useCapabilities, useDemo, useFacets, useFieldsOfWork, useUnits } from "@/lib/queries";
import { DemoNote } from "@/components/demo";

const IMPORT = "import";

function Card({
  icon,
  title,
  where,
  children,
  className,
}: {
  icon: ReactNode;
  title: string;
  where?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={cn("flex flex-col rounded-lg border bg-card p-4", className)}
      aria-label={title}
    >
      <div className="mb-3 flex items-start gap-2.5">
        <span className="mt-0.5 text-muted-foreground [&_svg]:size-4">{icon}</span>
        <div>
          <h2 className="text-sm font-semibold">{title}</h2>
          {where && <p className="text-xs text-muted-foreground">{where}</p>}
        </div>
      </div>
      <div className="flex flex-1 flex-col">{children}</div>
    </section>
  );
}

function Unavailable({ capability, children }: { capability?: Capability; children: ReactNode }) {
  if (capability?.ready !== false) return null;
  return (
    <p className="mt-2 text-[13px] text-muted-foreground" data-testid="unavailable">
      {children} <span className="text-xs">({capability.detail})</span>
    </p>
  );
}

const plural = (count: number, one: string, many = `${one}s`) =>
  `${count} ${count === 1 ? one : many}`;

/** One line for an import, the way a person counts it. */
export function importSummary(result: IngestResponse): string {
  const parts = [
    `${result.ingested} added`,
    result.unchanged ? `${result.unchanged} already here` : "",
    result.duplicate ? plural(result.duplicate, "duplicate") : "",
    result.skipped ? `${result.skipped} not CVs` : "",
    result.failed ? `${result.failed} failed` : "",
    result.ignored ? `${plural(result.ignored, "non-PDF file")} ignored` : "",
  ];
  if (!result.files.length && !result.unreadable) {
    return result.ignored
      ? `No PDFs. Ignored ${plural(result.ignored, "other file")}.`
      : "No PDFs found.";
  }
  return parts.filter(Boolean).join(" · ");
}

function useImports() {
  const client = useQueryClient();
  const { start } = useJobs();
  return async (label: string, run: () => Promise<IngestResponse>) =>
    start(
      label,
      async () => {
        const result = await run();
        await Promise.all(
          ["candidates", "facets", "tags"].map((key) =>
            client.invalidateQueries({ queryKey: [key] }),
          ),
        );
        return {
          summary: importSummary(result),
          warn: result.failed > 0 || result.unreadable > 0,
          detail: result,
        };
      },
      IMPORT,
    );
}

function Upload({ capability, unit }: { capability?: Capability; unit: Into }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const importing = useImports();
  const ready = capability?.ready !== false && unit.ready;

  function send(files: File[]) {
    const pdfs = files.filter((file) => file.name.toLowerCase().endsWith(".pdf"));
    if (!pdfs.length) return;
    void importing(`Uploading ${plural(pdfs.length, "PDF")}${unit.label}`, async () => {
      const body = new FormData();
      for (const file of pdfs) body.append("files", file);
      const query = unit.id ? `?unit_id=${encodeURIComponent(unit.id)}` : "";
      const response = await fetch(`${BACKEND}/ingest${query}`, { method: "POST", body });
      const json = await response.json().catch(() => undefined);
      if (!response.ok) throw new ApiError(detailOf(json, response.status), response.status);
      return json as IngestResponse;
    });
  }

  return (
    <Card icon={<FileUp />} title="Upload PDFs" where="From this computer or phone">
      <button
        type="button"
        disabled={!ready}
        onClick={() => input.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          send([...event.dataTransfer.files]);
        }}
        className={cn(
          "flex min-h-28 flex-1 flex-col items-center justify-center gap-1 rounded-md border border-dashed px-3 py-4 text-center text-sm text-muted-foreground transition-colors",
          ready && "hover:border-foreground/30 hover:text-foreground",
          over && "border-primary/50 bg-primary/5",
          !ready && "cursor-not-allowed opacity-60",
        )}
        data-testid="upload-zone"
      >
        <span className="font-medium text-foreground">Choose PDFs</span>
        <span className="max-md:hidden">or drop them here</span>
      </button>
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        multiple
        hidden
        onChange={(event) => {
          send([...(event.target.files ?? [])]);
          event.target.value = "";
        }}
      />
      <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
        A CV, and anything that came with it — a cover letter, references, certificates. Only the CV
        is read; the rest are kept on that candidate&apos;s record for you to open. Send one
        candidate at a time: two CVs in one go leaves cvscan unable to tell whose the other
        documents are.
      </p>
      <Unavailable capability={capability}>
        Uploads are disabled: this deployment is configured to read pre-extracted .cv.json sidecars
        only. Scan a folder of CVs with sidecars beside them, or configure model credentials.
      </Unavailable>
    </Card>
  );
}

function ScanFolder({ capability, unit }: { capability?: Capability; unit: Into }) {
  const [path, setPath] = useState("");
  const importing = useImports();
  const ready = capability?.ready !== false && unit.ready;
  return (
    <Card
      icon={<FolderSearch />}
      title="Scan a folder on the server"
      where="Server-side: a folder on the machine cvscan runs on"
      className="max-md:hidden"
    >
      <form
        className="flex flex-1 flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          const target = path.trim() || ".";
          void importing(
            `Scanning ${target === "." ? "the CV folder" : target}${unit.label}`,
            async () =>
              unwrap(
                await api.POST("/ingest/path", {
                  params: { query: { path: target, unit_id: unit.id || null } },
                }),
              ),
          );
        }}
      >
        <Input
          value={path}
          onChange={(event) => setPath(event.target.value)}
          placeholder="Folder inside the CV folder, or blank for all"
          aria-label="Folder on the server"
          disabled={!ready}
          className="h-9"
        />
        <p className="text-xs text-muted-foreground">
          Searched recursively. Non-PDF files, cover letters and transcripts are skipped, and CVs
          already in the store are left alone.
        </p>
        <Button type="submit" variant="outline" className="mt-auto h-9" disabled={!ready}>
          Scan
        </Button>
      </form>
      <Unavailable capability={capability}>Not set up on this server.</Unavailable>
    </Card>
  );
}

function BuildProfile({ capability, unit }: { capability?: Capability; unit: Into }) {
  const [description, setDescription] = useState("");
  const client = useQueryClient();
  const { start } = useJobs();
  const ready = capability?.ready !== false && unit.ready;
  return (
    <Card
      icon={<Globe />}
      title="Build a profile from the web"
      where="For someone with no CV on file"
    >
      <form
        className="flex flex-1 flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          const said = description.trim();
          if (!said) return;
          setDescription("");
          void start(`Profile of ${said.slice(0, 40)}`, async () => {
            const made = unwrap(
              await api.POST("/profiles", {
                body: { description: said, refresh: false, unit_id: unit.id || null },
              }),
            );
            await client.invalidateQueries({ queryKey: ["candidates"] });
            await client.invalidateQueries({ queryKey: ["facets"] });
            const sources = made.sourced?.sources ?? [];
            const kept = sources.filter((one) => one.tie !== "rejected").length;
            const unsettled = made.sourced?.unsettled ?? [];
            return {
              summary:
                `Built a profile for ${made.display_name} from a web search — no CV. ` +
                `${Math.round((made.sourced?.confidence ?? 0) * 100)}% confident this is one person, ` +
                `from ${plural(kept, "source")}, with ${plural(sources.length - kept, "namesake")} rejected. ` +
                "Open their record to see the pages." +
                (unsettled.length ? ` The search could not settle: ${unsettled.join("; ")}` : ""),
              href: `/candidates/${encodeURIComponent(made.id)}`,
            };
          });
        }}
      >
        <Textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          placeholder="Layla Haddad, computer vision lead at Careem in Dubai, PhD from EPFL"
          aria-label="Who to build a profile of"
          disabled={!ready}
          rows={2}
          className="min-h-16 resize-none text-sm"
        />
        <p className="text-xs text-muted-foreground">
          An agent searches the public record and builds the same profile a CV would, marked
          everywhere as built from a search. Name them, and add whatever pins the name down: an
          employer, a university, a city, a link. The more there is to anchor on, the less chance of
          profiling somebody who shares the name.
        </p>
        <Button
          type="submit"
          variant="outline"
          className="mt-auto h-9"
          disabled={!ready || !description.trim()}
        >
          Build
        </Button>
      </form>
      <Unavailable capability={capability}>Web search is not set up here.</Unavailable>
    </Card>
  );
}

const STATUS: Record<string, string> = {
  ingested: "Added",
  unchanged: "Already here",
  duplicate: "Duplicate",
  skipped: "Not a CV",
  failed: "Failed",
};

function ImportRow({ job }: { job: Job }) {
  const result = job.detail as IngestResponse | undefined;
  return (
    <li className="py-2.5" data-testid="import-row">
      <Collapsible>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-sm font-medium">{job.label}</span>
          <span className="text-xs text-muted-foreground">
            {new Date(job.started).toLocaleTimeString(undefined, { timeStyle: "short" })}
          </span>
          <span className="flex-1 text-[13px] text-muted-foreground">
            {job.state === "running" ? (
              <span className="inline-flex items-center gap-1">
                <Loader2 className="size-3 animate-spin" /> Running…
              </span>
            ) : (
              job.summary
            )}
          </span>
          {result && result.files.length > 0 && (
            <CollapsibleTrigger className="group inline-flex items-center gap-0.5 text-xs text-muted-foreground hover:text-foreground">
              Files
              <ChevronRight className="size-3 transition-transform group-data-[state=open]:rotate-90" />
            </CollapsibleTrigger>
          )}
        </div>
        {result && (
          <CollapsibleContent>
            <ul className="mt-2 divide-y rounded-md border bg-background text-[13px]">
              {result.files.map((file) => (
                <li
                  key={file.filename}
                  className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5"
                >
                  <span className="w-24 shrink-0 text-muted-foreground">
                    {STATUS[file.status] ?? file.status}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{file.filename}</span>
                  {file.candidate_id && file.name && (
                    <span>
                      <Link
                        href={`/candidates/${encodeURIComponent(file.candidate_id)}`}
                        className="text-primary hover:underline"
                      >
                        {file.name}
                      </Link>
                      {file.status === "ingested" && typeof file.education_score === "number" && (
                        <span className="text-xs text-muted-foreground">
                          {" "}
                          (edu {Math.round(file.education_score)})
                        </span>
                      )}
                    </span>
                  )}
                  {(file.error || file.reason || file.duplicate_of) && (
                    <span className="basis-full pl-27 text-xs text-muted-foreground">
                      {file.error || file.reason || `Same file as ${file.duplicate_of}`}
                    </span>
                  )}
                </li>
              ))}
            </ul>
            {result.unreadable > 0 && (
              <p className="mt-1.5 text-xs text-muted-foreground">
                {plural(result.unreadable, "folder")} could not be read, so anything inside was not
                scanned.
              </p>
            )}
          </CollapsibleContent>
        )}
      </Collapsible>
    </li>
  );
}

function Stat({ label, rows }: { label: string; rows: [string, number][] }) {
  if (!rows.length) return null;
  return (
    <section>
      <h3 className="mb-1.5 text-xs font-medium text-muted-foreground">{label}</h3>
      <ul className="space-y-0.5 text-[13px]">
        {rows.slice(0, 8).map(([name, count]) => (
          <li key={name} className="flex justify-between gap-3">
            <span className="truncate">{name}</span>
            <span className="tabular text-muted-foreground">{count}</span>
          </li>
        ))}
        {rows.length > 8 && (
          <li className="text-xs text-muted-foreground">and {rows.length - 8} more</li>
        )}
      </ul>
    </section>
  );
}

function CorpusStats({ facets }: { facets: Facets }) {
  const fields = useFieldsOfWork();
  const pairs = (value: unknown) => (Array.isArray(value) ? (value as [string, number][]) : []);
  return (
    <Collapsible className="rounded-lg border bg-card">
      <CollapsibleTrigger className="group flex w-full items-center gap-2 px-4 py-3 text-left text-sm font-semibold">
        <ChevronRight className="size-4 text-muted-foreground transition-transform group-data-[state=open]:rotate-90" />
        What is in the library
        <span className="tabular font-normal text-muted-foreground">
          · {facets.total.toLocaleString()} CVs
        </span>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="grid gap-6 border-t px-4 py-4 sm:grid-cols-2 lg:grid-cols-3">
          <Stat
            label="Highest degree"
            rows={pairs(facets.degree_levels).map(([name, count]) => [degreeLabel(name), count])}
          />
          <Stat
            label="Field of work"
            rows={pairs(facets.fields_of_work).map(([name, count]) => [
              fields.data?.get(name)?.label ?? name,
              count,
            ])}
          />
          <Stat label="Institutions" rows={pairs(facets.institutions)} />
          <Stat label="Countries of study" rows={pairs(facets.countries)} />
          <Stat label="Skills" rows={pairs(facets.skills)} />
          <Stat label="Your tags" rows={pairs(facets.tags)} />
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}

/** Where CVs come in: three ways to add them, what each import did, and what the library holds. */
/** The unit new candidates go into, with units on: what every way of adding CVs sends. */
type Into = { id: string; label: string; ready: boolean };

function intoUnit(units: ReturnType<typeof useUnits>, choice: UnitChoice): Into {
  const name = units.units.find((one) => one.id === choice.unit)?.name;
  return { id: choice.unit ?? "", label: name ? ` into ${name}` : "", ready: choice.unit !== null };
}

function IntoUnit({ units, choice }: { units: ReturnType<typeof useUnits>; choice: UnitChoice }) {
  if (!units.ready || !units.on) return null;
  if (choice.none) {
    return (
      <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
        You have no unit to add candidates to yet. Ask an admin to grant you one.
      </p>
    );
  }
  if (choice.only) {
    return (
      <p className="text-[13px] text-muted-foreground">
        New candidates go into{" "}
        <span className="font-medium text-foreground">{choice.only.name}</span>.
      </p>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2 text-[13px]">
      <Label htmlFor="library-unit">New candidates go into</Label>
      <UnitSelect
        id="library-unit"
        units={units.units}
        value={choice.value}
        onChange={choice.choose}
        none={units.everything ? "No unit (only staff who see every unit)" : undefined}
        className="w-[18rem]"
      />
      {choice.unit === null && (
        <span className="text-muted-foreground" role="status">
          {choice.stale
            ? "That unit is no longer available: choose another."
            : "Choose one of your units first."}
        </span>
      )}
    </div>
  );
}

export function LibraryPage() {
  const capabilities = useCapabilities();
  const demo = useDemo();
  const facets = useFacets();
  const units = useUnits();
  const choice = useUnitChoice(units, units.units);
  const into = intoUnit(units, choice);
  const { jobs } = useJobs();
  const imports = jobs.filter((job) => job.kind === IMPORT);
  return (
    <main className="mx-auto w-full max-w-[1100px] flex-1 space-y-5 px-4 py-5 sm:px-6">
      <div>
        <h1 className="text-lg font-semibold tracking-tight">Library</h1>
        <p className="text-[13px] text-muted-foreground">
          {facets.data
            ? `${facets.data.total.toLocaleString()} CVs in ${units.on && !units.everything ? "your units" : "cvscan"}. `
            : ""}
          {!demo &&
            "Imports run in the background; you can carry on elsewhere and a note appears when each one ends."}
        </p>
      </div>
      {demo ? (
        <div className="rounded-lg border bg-card p-4">
          <h2 className="text-sm font-semibold">Adding CVs</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">
            cvscan takes PDFs by upload or from a folder on the server, and can build a profile from
            a description of a person by searching the public record.
          </p>
          <DemoNote className="mt-2">
            the eight sample CVs here are fixed, and adding more reads them with a model
          </DemoNote>
        </div>
      ) : (
        <>
          <IntoUnit units={units} choice={choice} />
          <div className="grid gap-3 md:grid-cols-3">
            <Upload capability={capabilities.data?.extraction} unit={into} />
            <ScanFolder capability={capabilities.data?.server_side_ingest} unit={into} />
            <BuildProfile capability={capabilities.data?.web_search} unit={into} />
          </div>
        </>
      )}
      {!demo && (
        <section aria-label="Imports">
          <h2 className="mb-1 text-sm font-semibold">Imports</h2>
          {imports.length ? (
            <ul className="divide-y rounded-lg border bg-card px-4" data-testid="imports">
              {imports.map((job) => (
                <ImportRow key={job.id} job={job} />
              ))}
            </ul>
          ) : (
            <p className="text-[13px] text-muted-foreground">
              Nothing imported in this visit. What each import added, recognised, set aside as not a
              CV, or could not read is listed here.
            </p>
          )}
        </section>
      )}
      {facets.data && <CorpusStats facets={facets.data} />}
    </main>
  );
}
