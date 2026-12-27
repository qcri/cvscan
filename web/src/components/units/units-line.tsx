"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, ChevronDown, Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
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
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useDemo, useUnits } from "@/lib/queries";

type Record = components["schemas"]["RecordView"];

const HOW: { [how: string]: string } = {
  upload: "uploaded",
  ingest: "ingested",
  sourced: "sourced",
  position: "for a position",
  referral: "referred",
  manual: "added",
};

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

/**
 * The units with a record of this candidate -- only the viewer's own, never another unit's -- with
 * archiving their own unit's record, adding the candidate to another of their units, and referring
 * them to a unit that is not theirs (which gets a record of its own and nothing theirs wrote).
 */
export function UnitsLine({ candidateId }: { candidateId: string }) {
  const units = useUnits();
  const demo = useDemo();
  const client = useQueryClient();
  const router = useRouter();
  const [archiving, setArchiving] = useState<Record | null>(null);
  const found = useQuery({
    queryKey: ["units", "candidate", candidateId],
    enabled: units.on,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/units", {
          params: { path: { candidate_id: candidateId } },
        }),
      ),
  });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["units"] });
    void client.invalidateQueries({ queryKey: ["candidates"] });
    void client.invalidateQueries({ queryKey: ["facets"] });
  };
  const add = useMutation({
    mutationFn: async (input: { unitId: string; how: "manual" | "referral" }) =>
      unwrap(
        await api.POST("/candidates/{candidate_id}/units", {
          params: { path: { candidate_id: candidateId } },
          body: { unit_id: input.unitId, how: input.how },
        }),
      ),
    onSuccess: (_, input) => {
      const name = [...(found.data?.add_to ?? []), ...(found.data?.refer_to ?? [])].find(
        (one) => one.id === input.unitId,
      )?.name;
      toast.success(input.how === "referral" ? `Referred to ${name}.` : `Added to ${name}.`);
      refresh();
    },
    onError: (error) => toast.error(error.message),
  });
  const archive = useMutation({
    mutationFn: async (record: { unit_id: string; unit_name: string }) =>
      unwrap(
        await api.POST("/candidates/{candidate_id}/units/{unit_id}/archive", {
          params: { path: { candidate_id: candidateId, unit_id: record.unit_id } },
        }),
      ),
    onSuccess: (_, record) => {
      toast.success(`Archived from ${record.unit_name}.`);
      // The last of their units to hold the candidate: the candidate is no longer theirs to see.
      const left = (found.data?.records ?? []).filter(
        (one) => one.yours && !one.archived_at && one.unit_id !== record.unit_id,
      );
      setArchiving(null);
      refresh();
      if (!units.everything && left.length === 0) router.replace("/");
    },
    onError: (error) => toast.error(error.message),
  });

  if (!units.on || !found.data) return null;
  const { add_to: addTo, refer_to: referTo } = found.data;
  const records = found.data.records.filter((one) => !one.archived_at);
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs" aria-label="Units">
      <Building2 className="size-3.5 text-muted-foreground" aria-hidden />
      {records.length === 0 && <span className="text-muted-foreground">In none of your units</span>}
      {records.map((record) =>
        record.yours && !demo ? (
          <DropdownMenu key={record.unit_id}>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="inline-flex min-h-6 max-w-full min-w-0 items-center gap-1 rounded-md border bg-card px-2 hover:bg-muted"
                aria-label={`${record.unit_name}: ${HOW[record.how] ?? record.how} ${day(record.added_at)}`}
              >
                <span className="truncate">{record.unit_name}</span>
                <ChevronDown className="size-3 text-muted-foreground" aria-hidden />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <DropdownMenuLabel className="font-normal text-muted-foreground">
                {HOW[record.how] ?? record.how} {day(record.added_at)}
              </DropdownMenuLabel>
              <DropdownMenuItem variant="destructive" onSelect={() => setArchiving(record)}>
                Archive from {record.unit_name}…
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : (
          <span
            key={record.unit_id}
            className="inline-flex min-h-6 max-w-full min-w-0 items-center rounded-md border bg-card px-2"
            title={`${record.unit_name}: ${HOW[record.how] ?? record.how} ${day(record.added_at)}`}
          >
            <span className="truncate">{record.unit_name}</span>
          </span>
        ),
      )}
      {!demo && (addTo.length > 0 || referTo.length > 0) && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="xs" variant="ghost" className="h-6 text-muted-foreground">
              <Plus data-icon="inline-start" />
              {records.length ? "Add or refer" : "Add to a unit"}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-64">
            {addTo.length > 0 && <DropdownMenuLabel>Add to your unit</DropdownMenuLabel>}
            {addTo.map((unit) => (
              <DropdownMenuItem
                key={unit.id}
                disabled={add.isPending}
                onSelect={() => add.mutate({ unitId: unit.id, how: "manual" })}
              >
                {unit.name}
              </DropdownMenuItem>
            ))}
            {addTo.length > 0 && referTo.length > 0 && <DropdownMenuSeparator />}
            {referTo.length > 0 && (
              <DropdownMenuLabel>
                Refer to another unit
                <span className="block text-xs font-normal text-muted-foreground">
                  They get the CV, not your tags, notes or cases.
                </span>
              </DropdownMenuLabel>
            )}
            {referTo.map((unit) => (
              <DropdownMenuItem
                key={unit.id}
                disabled={add.isPending}
                onSelect={() => add.mutate({ unitId: unit.id, how: "referral" })}
              >
                {unit.name}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <AlertDialog open={archiving !== null} onOpenChange={(open) => !open && setArchiving(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Archive from {archiving?.unit_name}?</AlertDialogTitle>
            <AlertDialogDescription>
              The candidate leaves {archiving?.unit_name}&apos;s CV database; the record is kept for
              its history and comes back if they apply again. Other units are not affected. A unit
              with an open case for them cannot archive them.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep</AlertDialogCancel>
            <AlertDialogAction
              disabled={archive.isPending}
              onClick={(event) => {
                event.preventDefault();
                if (archiving) archive.mutate(archiving);
              }}
            >
              Archive
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
