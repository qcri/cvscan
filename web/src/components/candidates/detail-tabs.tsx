"use client";

import {
  Download,
  ExternalLink,
  FileText,
  Link as LinkIcon,
  Mail,
  MapPin,
  Phone,
  RotateCw,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useMemo, type ReactNode } from "react";
import { IconButton } from "@/components/icon-button";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { BACKEND } from "@/lib/api/client";
import type { Candidate, ScoreBreakdown } from "@/lib/api/types";
import { roleSpan } from "@/lib/present";
import {
  useCandidateLines,
  useCandidateText,
  useCvPdf,
  useDocuments,
  useScoring,
} from "@/lib/queries";
import { useMedia, WIDE } from "@/hooks/use-media";
import {
  Chips,
  IntegrityList,
  integrityHeadline,
  integritySummary,
  integrityWarnings,
  notCheckedNote,
} from "./badges";
import { SourceRow } from "./investigate";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";

/** The file's own name: never the server's path, which means nothing to a reviewer. */
export function fileName(sourcePath: string): string {
  const bare = sourcePath.replace(/^upload:/, "");
  return bare.split(/[\\/]/).pop() || bare;
}

export function Heading({ children }: { children: ReactNode }) {
  return <h3 className="mb-2 text-xs font-medium text-muted-foreground">{children}</h3>;
}

export function ContactLine({ candidate }: { candidate: Candidate }) {
  const cv = candidate.cv;
  const items: { icon: ReactNode; text: string; href?: string }[] = [];
  if (cv.email) items.push({ icon: <Mail />, text: cv.email, href: `mailto:${cv.email}` });
  if (cv.phone)
    items.push({ icon: <Phone />, text: cv.phone, href: `tel:${cv.phone.replace(/\s+/g, "")}` });
  if (cv.location) items.push({ icon: <MapPin />, text: cv.location });
  for (const link of cv.links ?? []) {
    const safe = /^https?:\/\//i.test(link) ? link : undefined;
    items.push({ icon: <LinkIcon />, text: link.replace(/^https?:\/\/(www\.)?/i, ""), href: safe });
  }
  if (!items.length)
    return <p className="text-xs text-muted-foreground">No contact details found.</p>;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
      {items.map((item, index) => (
        <li
          key={index}
          className="inline-flex min-w-0 items-center gap-1.5 [&_svg]:size-3.5 [&_svg]:shrink-0"
        >
          {item.icon}
          {item.href ? (
            <a
              href={item.href}
              target={item.href.startsWith("http") ? "_blank" : undefined}
              rel="noreferrer"
              className="truncate hover:text-foreground hover:underline"
            >
              {item.text}
            </a>
          ) : (
            <span className="truncate">{item.text}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

const TIE: Record<string, { state: "checked" | "open" | "against"; label: string }> = {
  described: { state: "checked", label: "Described" },
  corroborated: { state: "checked", label: "Corroborated" },
  unconfirmed: { state: "open", label: "Unconfirmed" },
  rejected: { state: "against", label: "Someone else" },
};

/**
 * What a profile with no document behind it was built from: the pages, what the search was
 * anchored to, and what it could not settle. A reviewer about to act on an assembled record is
 * owed all of it, not only the badge.
 */
function SourcingPanel({ sourced }: { sourced: NonNullable<Candidate["sourced"]> }) {
  const sources = sourced.sources ?? [];
  const kept = sources.filter((one) => one.tie !== "rejected").length;
  const rejected = sources.length - kept;
  const built = sourced.built_at ? new Date(sourced.built_at) : null;
  return (
    <section className="space-y-2 rounded-lg border bg-muted/40 p-3 text-sm" data-testid="sourcing">
      <p>
        <span className="font-medium">Built from a web search. No CV was supplied.</span>{" "}
        <span className="text-muted-foreground">
          Everything below was read off public pages, not off a document this person sent.
        </span>
      </p>
      <p className="text-xs text-muted-foreground">
        {Math.round((sourced.confidence ?? 0) * 100)}% confident this is one person · {kept}{" "}
        {kept === 1 ? "source" : "sources"} kept · {rejected}{" "}
        {rejected === 1 ? "namesake" : "namesakes"} rejected
        {built && !Number.isNaN(built.getTime())
          ? ` · searched ${built.toISOString().slice(0, 10)}`
          : ""}
      </p>
      <p className="text-xs text-muted-foreground">Described as: {sourced.description}</p>
      {(sourced.anchors?.length ?? 0) > 0 && (
        <p className="text-xs text-muted-foreground">
          Searched against: {sourced.anchors!.join(", ")}
        </p>
      )}
      {(sourced.unsettled?.length ?? 0) > 0 && (
        <div>
          <p className="text-[13px] font-medium">Not settled</p>
          <ul className="list-disc pl-5 text-[13px] text-muted-foreground">
            {sourced.unsettled!.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </div>
      )}
      {sources.length > 0 && (
        <Collapsible>
          <CollapsibleTrigger className="text-xs text-muted-foreground underline decoration-dotted underline-offset-4">
            {sources.length} {sources.length === 1 ? "page" : "pages"} looked at
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="divide-y">
              {sources.map((one) => {
                const tie = TIE[one.tie] ?? TIE.unconfirmed;
                return (
                  <SourceRow
                    key={one.url + one.title}
                    state={tie.state}
                    label={tie.label}
                    kind={one.kind}
                    url={one.url}
                    title={one.title}
                    says={one.says}
                    signals={one.signals}
                    against={one.against}
                  />
                );
              })}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      )}
    </section>
  );
}

export function Overview({ candidate }: { candidate: Candidate }) {
  const cv = candidate.cv;
  const research = useCandidateLines(candidate.id).data?.research_summary ?? "";
  const warnings = integrityWarnings(candidate.integrity_flags ?? []);
  const unchecked = notCheckedNote(candidate.integrity_flags ?? []);
  return (
    <div className="space-y-6">
      {candidate.sourced && <SourcingPanel sourced={candidate.sourced} />}
      {!!warnings.length && (
        <section
          className="rounded-md border border-red-200 bg-red-50/60 p-3"
          aria-label="Integrity warning"
          data-testid="integrity-panel"
        >
          <p className="flex items-center gap-1.5 text-sm font-medium text-red-800">
            <TriangleAlert className="size-4 shrink-0" aria-hidden />
            {integrityHeadline(warnings)}
          </p>
          <p className="mt-0.5 mb-2.5 text-[13px] text-muted-foreground">
            {integritySummary(warnings)}
          </p>
          <IntegrityList flags={warnings} />
        </section>
      )}
      {unchecked && (
        <p className="text-[13px] text-muted-foreground" data-testid="integrity-not-checked">
          {unchecked.detail}
        </p>
      )}
      {cv.analysis && (
        <p className="max-w-[75ch] text-[15px] leading-relaxed text-foreground/90">{cv.analysis}</p>
      )}
      {(cv.headline || research) && (
        <div className="space-y-1 text-[13px] text-muted-foreground">
          {cv.headline && <p>From the CV: {cv.headline}</p>}
          {research && <p>{research}</p>}
        </div>
      )}
      <div className="grid gap-6 md:grid-cols-2">
        <section>
          <Heading>Education</Heading>
          <ul className="space-y-3">
            {(cv.education ?? []).map((education, index) => {
              const match = candidate.university_matches?.[index];
              const years = education.start_year
                ? `${education.start_year}–${education.end_year ?? "?"}`
                : String(education.end_year ?? "?");
              return (
                <li key={index} className="text-sm">
                  <p>
                    <span className="font-medium">
                      {education.degree || education.degree_level}
                    </span>
                    , {education.institution}
                    {education.gpa_raw && (
                      <span className="text-muted-foreground"> — {education.gpa_raw}</span>
                    )}
                  </p>
                  <p className="tabular text-xs text-muted-foreground">
                    {years} ·{" "}
                    {match?.matched_name && match.world_rank
                      ? `rank ${match.world_rank}, matched ${match.matched_name} (${Math.round(match.confidence * 100)}%)`
                      : "not in the ranking table"}
                  </p>
                </li>
              );
            })}
            {!cv.education?.length && (
              <li className="text-sm text-muted-foreground">None stated.</li>
            )}
          </ul>
        </section>
        <section>
          <Heading>Experience</Heading>
          <ul className="space-y-3">
            {(cv.experience ?? []).map((role, index) => (
              <li key={index} className="text-sm">
                <p>
                  <span className="font-medium">{role.title || "Role"}</span>, {role.employer}
                  {role.is_internship && (
                    <span className="text-muted-foreground"> (internship)</span>
                  )}
                </p>
                <p className="tabular text-xs text-muted-foreground">
                  {roleSpan(role.start, role.end)} · {role.seniority}
                </p>
              </li>
            ))}
            {!cv.experience?.length && (
              <li className="text-sm text-muted-foreground">None stated.</li>
            )}
          </ul>
        </section>
      </div>
      <div className="grid gap-6 md:grid-cols-2">
        {cv.skills && cv.skills.length > 0 && (
          <section>
            <Heading>Skills</Heading>
            <Chips values={cv.skills} limit={40} />
          </section>
        )}
        {((cv.languages?.length ?? 0) > 0 || (cv.certifications?.length ?? 0) > 0) && (
          <section className="space-y-4">
            {cv.languages && cv.languages.length > 0 && (
              <div>
                <Heading>Languages</Heading>
                <Chips values={cv.languages} />
              </div>
            )}
            {cv.certifications && cv.certifications.length > 0 && (
              <div>
                <Heading>Certifications</Heading>
                <Chips values={cv.certifications} />
              </div>
            )}
          </section>
        )}
      </div>
      <p className="border-t pt-3 text-xs text-muted-foreground">
        {candidate.from_search
          ? `No document · built from a web search · composed by ${candidate.extraction_model ?? "a model"}`
          : `${fileName(candidate.source_path)} · ${candidate.source_pages} ${candidate.source_pages === 1 ? "page" : "pages"} · read by ${candidate.extraction_model ?? "an unknown extractor"}`}
      </p>
    </div>
  );
}

const PART_HELP: Record<string, string> = {
  institution: "How well ranked the best institution attended is.",
  gpa: "The grade, as a share of its own scale.",
  degree_level: "The highest degree that counts toward the field.",
  years: "Net years of experience, on a curve.",
  seniority: "The most senior level reached.",
  continuity: "How unbroken the career is.",
};

function Breakdown({
  label,
  breakdown,
  maxima,
}: {
  label: string;
  breakdown: ScoreBreakdown;
  maxima: Record<string, number> | undefined;
}) {
  return (
    <section className="rounded-lg border bg-card p-4">
      <div className="flex items-baseline justify-between">
        <h3 className="text-sm font-medium">{label}</h3>
        <span className="tabular text-sm">
          <span className="font-semibold">{breakdown.total.toFixed(1)}</span>
          <span className="text-muted-foreground"> / 100</span>
        </span>
      </div>
      <dl className="mt-3 space-y-2">
        {Object.entries(breakdown.components ?? {}).map(([name, value]) => {
          const max = maxima?.[name];
          const words = name.replace(/_/g, " ").replace(/\bgpa\b/i, "GPA");
          return (
            <div key={name} className="text-sm" title={PART_HELP[name]}>
              <div className="flex items-baseline justify-between">
                <dt className="text-muted-foreground">
                  {words.charAt(0).toUpperCase() + words.slice(1)}
                </dt>
                <dd className="tabular">
                  {value.toFixed(1)}
                  {max !== undefined && (
                    <span className="text-muted-foreground"> / {max.toFixed(0)}</span>
                  )}
                </dd>
              </div>
              {max !== undefined && (
                <div className="mt-1 h-[3px] overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-foreground/35"
                    style={{ width: `${Math.min(100, (value / max) * 100)}%` }}
                  />
                </div>
              )}
            </div>
          );
        })}
      </dl>
      {breakdown.notes && breakdown.notes.length > 0 && (
        <ul className="mt-3 space-y-1 border-t pt-3 text-[13px] leading-relaxed text-muted-foreground">
          {breakdown.notes.map((note, index) => (
            <li key={index}>{note}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Scores({ candidate }: { candidate: Candidate }) {
  const scoring = useScoring();
  const gpa = candidate.representative_gpa;
  const floor = scoring.data?.gpa_floor ?? 0.6;
  const gpaMax = scoring.data?.education.gpa;
  return (
    <div className="space-y-4">
      <p className="text-[13px] text-muted-foreground">
        Each score is out of 100: the sum of its parts, each out of its own maximum. Shown to one
        decimal here; the list rounds them to whole points.
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <Breakdown
          label="Education"
          breakdown={candidate.education_score}
          maxima={scoring.data?.education}
        />
        <Breakdown
          label="Experience"
          breakdown={candidate.experience_score}
          maxima={scoring.data?.experience}
        />
      </div>
      <section className="rounded-lg border bg-muted/30 p-4 text-[13px] leading-relaxed text-muted-foreground">
        <h3 className="mb-1 font-medium text-foreground">How a grade is read</h3>
        <p>
          A GPA is taken as a share of its own scale, so grades on different scales compare:{" "}
          {gpa != null ? (
            <>
              this CV&apos;s <span className="tabular text-foreground">{gpa.toFixed(2)}</span> is{" "}
              {Math.round(gpa * 100)}% of its scale ({(gpa * 4).toFixed(1)} of 4.0).
            </>
          ) : (
            `this CV states no grade, so a neutral ${scoring.data?.gpa_neutral ?? 55} of 100 stands in.`
          )}{" "}
          At or below {Math.round(floor * 100)}% of the scale scores nothing and a perfect grade
          scores the full {gpaMax?.toFixed(0) ?? "grade"} points; in between is a straight line.
        </p>
        {scoring.data && (
          <p className="mt-2 text-xs">Scoring rules, version {scoring.data.version}.</p>
        )}
      </section>
    </div>
  );
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** The text read off the CV, for a phone where an embedded PDF is unreadable. */
function ExtractedText({ id }: { id: string }) {
  const full = useCandidateText(id);
  if (full.isPending) return <Skeleton className="h-40 w-full" />;
  if (full.isError) return <p className="text-sm text-muted-foreground">{full.error.message}</p>;
  if (!full.data)
    return <p className="text-sm text-muted-foreground">No text was read from this CV.</p>;
  return (
    <pre className="max-h-[70vh] overflow-auto rounded-lg border bg-card p-3 font-sans text-[13px] leading-relaxed whitespace-pre-wrap">
      {full.data}
    </pre>
  );
}

export function Documents({ candidate, active }: { candidate: Candidate; active: boolean }) {
  const wide = useMedia(WIDE);
  const pdfUrl = `${BACKEND}/candidates/${encodeURIComponent(candidate.id)}/pdf`;
  const pdf = useCvPdf(candidate.id, active && !candidate.from_search && wide);
  const documents = useDocuments(active ? candidate.id : null);
  const blobUrl = useMemo(() => (pdf.data ? URL.createObjectURL(pdf.data) : null), [pdf.data]);
  useEffect(
    () => () => {
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    },
    [blobUrl],
  );

  return (
    <div className="space-y-5">
      <section>
        <div className="mb-2 flex items-center justify-between gap-2">
          <Heading>
            {candidate.from_search ? (
              "The CV"
            ) : (
              <>
                The CV · <span className="text-foreground">{fileName(candidate.source_path)}</span>
              </>
            )}
          </Heading>
          {!candidate.from_search && wide && (
            <div className="-mt-2 flex gap-0.5">
              <IconButton label="Open in a new tab" size="icon-sm" asChild>
                <a href={`${pdfUrl}?inline=1`} target="_blank" rel="noreferrer">
                  <ExternalLink />
                </a>
              </IconButton>
              <IconButton label="Download the PDF" size="icon-sm" asChild>
                <a href={pdfUrl} download>
                  <Download />
                </a>
              </IconButton>
            </div>
          )}
        </div>
        {candidate.from_search ? (
          <p className="text-sm text-muted-foreground">
            There is no document: this profile was built from a web search.
          </p>
        ) : !wide ? (
          <div className="space-y-3">
            <Button variant="outline" asChild className="w-full">
              <a href={`${pdfUrl}?inline=1`} target="_blank" rel="noreferrer">
                <ExternalLink data-icon="inline-start" />
                Open the PDF
              </a>
            </Button>
            <Heading>The text read from it</Heading>
            {active && <ExtractedText id={candidate.id} />}
          </div>
        ) : pdf.isPending ? (
          <Skeleton className="h-[60vh] w-full" />
        ) : pdf.isError ? (
          <div
            className="flex items-start justify-between gap-4 rounded-lg border bg-muted/40 p-4 text-sm"
            data-testid="pdf-error"
          >
            <div>
              <p className="font-medium">The PDF could not be shown</p>
              <p className="mt-1 text-muted-foreground">{pdf.error.message}</p>
            </div>
            <IconButton label="Try again" size="icon-sm" onClick={() => pdf.refetch()}>
              <RotateCw />
            </IconButton>
          </div>
        ) : (
          blobUrl && (
            <iframe
              title={`CV of ${candidate.display_name}`}
              src={`${blobUrl}#navpanes=0&view=FitH`}
              className="h-[72vh] w-full rounded-lg border bg-muted"
            />
          )
        )}
      </section>
      <section>
        <Heading>Other documents they sent</Heading>
        {documents.isPending ? (
          <Skeleton className="h-8 w-full" />
        ) : documents.isError ? (
          <p className="text-sm text-muted-foreground">{documents.error.message}</p>
        ) : documents.data.length === 0 ? (
          <p className="text-[13px] text-muted-foreground">
            {candidate.from_search
              ? "There is no document here. This profile was built from a web search rather than read off a CV — the pages it rests on are under Overview."
              : "The CV is the only file this candidate sent. Anything else is picked up from the folder the CV was ingested from — a cover letter filed elsewhere is not attached to it."}
          </p>
        ) : (
          <>
            <p className="mb-2 text-[13px] text-muted-foreground">
              The CV, and {documents.data.length} other{" "}
              {documents.data.length === 1 ? "document" : "documents"} this candidate sent, kept as
              they arrived. cvscan has not read those: none of them reaches a score or a shortlist.
            </p>
            <ul className="divide-y rounded-lg border bg-card">
              {documents.data.map((document) => (
                <li key={document.digest} className="flex items-center gap-3 px-3 py-2 text-sm">
                  <FileText className="size-4 text-muted-foreground" />
                  <span className="flex-1 truncate">{document.filename}</span>
                  <span className="tabular text-xs text-muted-foreground">
                    {formatBytes(document.bytes)}
                  </span>
                  {document.present && document.filename.toLowerCase().endsWith(".pdf") && (
                    <IconButton label={`Open ${document.filename}`} size="icon-sm" asChild>
                      <a
                        href={`${BACKEND}/candidates/${encodeURIComponent(candidate.id)}/documents/${document.digest}?inline=1`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <ExternalLink />
                      </a>
                    </IconButton>
                  )}
                  {document.present ? (
                    <IconButton label={`Download ${document.filename}`} size="icon-sm" asChild>
                      <a
                        href={`${BACKEND}/candidates/${encodeURIComponent(candidate.id)}/documents/${document.digest}`}
                        download
                      >
                        <Download />
                      </a>
                    </IconButton>
                  ) : (
                    <span className="text-xs text-muted-foreground">
                      not where it was attached from
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}
