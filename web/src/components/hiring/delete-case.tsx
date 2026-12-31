"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

type Reason = components["schemas"]["CaseDeletion"]["reason"];

/**
 * Why, in fixed words: the account history outlives the case, and a sentence typed there could name
 * the candidate where no erasure would find it.
 */
const REASONS: { value: Reason; label: string }[] = [
  { value: "mistake", label: "Opened by mistake" },
  { value: "duplicate", label: "A duplicate of another case" },
  { value: "test", label: "A test" },
  { value: "other", label: "Another reason" },
];

export const REASON_LABEL: Record<string, string> = Object.fromEntries(
  REASONS.map((one) => [one.value, one.label]),
);

/**
 * Admins: delete a hiring case outright, with a reason for the account history. For a case opened by
 * mistake, for a test or twice; a real case is closed, and later minimised by retention, instead.
 */
export function DeleteCaseDialog({
  caseId,
  title,
  open,
  onOpenChange,
  onDeleted,
}: {
  caseId: string;
  title: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDeleted?: () => void;
}) {
  const client = useQueryClient();
  const [reason, setReason] = useState<Reason | "">("");
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/delete", {
          params: { path: { case_id: caseId } },
          body: { reason: reason as Reason },
        }),
      ),
    onSuccess: () => {
      toast.success(`Deleted the case “${title}”`, {
        description: "Recorded in the History on the People page, with your reason.",
      });
      client.removeQueries({ queryKey: ["case", caseId] });
      void client.invalidateQueries({ queryKey: ["cases"] });
      void client.invalidateQueries({ queryKey: ["account-events"] });
      setReason("");
      onOpenChange(false);
      onDeleted?.();
    },
  });
  const settle = (next: boolean) => {
    if (remove.isPending) return;
    if (!next) {
      setReason("");
      remove.reset();
    }
    onOpenChange(next);
  };
  return (
    <Dialog open={open} onOpenChange={settle}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete the case “{title}”?</DialogTitle>
          <DialogDescription>
            Its stages, assignments, evaluations, decisions, comments and log all go, for everyone,
            and this cannot be undone. The candidate&rsquo;s record stays. Use it for a case opened
            by mistake, for a test or twice; a real case is closed instead, so its decision can
            still be accounted for.
          </DialogDescription>
        </DialogHeader>
        <form
          id="delete-case"
          className="space-y-1.5"
          aria-describedby={remove.isError ? "delete-case-error" : undefined}
          onSubmit={(event) => {
            event.preventDefault();
            if (reason) remove.mutate();
          }}
        >
          <Label id="delete-case-reason">Why (kept in the account history)</Label>
          <RadioGroup
            aria-labelledby="delete-case-reason"
            value={reason}
            onValueChange={(value) => setReason(value as Reason)}
            className="gap-2 pt-1"
          >
            {REASONS.map((one) => (
              <div key={one.value} className="flex items-center gap-2">
                <RadioGroupItem value={one.value} id={`delete-case-${one.value}`} />
                <Label htmlFor={`delete-case-${one.value}`} className="font-normal">
                  {one.label}
                </Label>
              </div>
            ))}
          </RadioGroup>
          {remove.isError && (
            <p id="delete-case-error" role="alert" className="text-sm text-destructive">
              {remove.error.message}
            </p>
          )}
        </form>
        <DialogFooter>
          <Button variant="outline" disabled={remove.isPending} onClick={() => settle(false)}>
            Keep it
          </Button>
          <Button
            type="submit"
            form="delete-case"
            variant="destructive"
            disabled={!reason || remove.isPending}
          >
            {remove.isPending ? "Deleting…" : "Delete case"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
