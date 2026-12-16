"use client";

import { Plus } from "lucide-react";
import { useState, type ReactNode } from "react";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useTagCounts } from "@/lib/queries";

/**
 * Choose a tag, or name a new one. `only` limits the choice to the tags given (for removing);
 * otherwise whatever is typed can become a tag.
 */
export function TagCommand({
  onPick,
  only,
  heading,
}: {
  onPick: (tag: string) => void;
  only?: string[];
  heading?: string;
}) {
  const [typed, setTyped] = useState("");
  const counts = useTagCounts();
  const known = only
    ? only.map((tag) => ({ tag, candidates: undefined as number | undefined }))
    : (counts.data ?? []).map((row) => ({
        tag: row.tag,
        candidates: row.candidates as number | undefined,
      }));
  const fresh = typed.trim();
  const isNew =
    !only && fresh && !known.some((row) => row.tag.toLowerCase() === fresh.toLowerCase());
  const pick = (tag: string) => {
    onPick(tag);
    setTyped("");
  };
  return (
    <Command>
      <CommandInput
        placeholder={only ? "Find a tag…" : "shortlist, phone screen, rejected…"}
        value={typed}
        onValueChange={setTyped}
      />
      <CommandList>
        <CommandEmpty>
          {only
            ? "No such tag."
            : "Your own labels. They survive re-ingesting and rescoring, and Filters can narrow by them."}
        </CommandEmpty>
        {isNew && (
          <CommandGroup>
            <CommandItem value={`create ${fresh}`} onSelect={() => pick(fresh)}>
              <Plus className="text-muted-foreground" />
              Create “{fresh}”
            </CommandItem>
          </CommandGroup>
        )}
        {known.length > 0 && (
          <CommandGroup heading={heading}>
            {known.map((row) => (
              <CommandItem key={row.tag} value={row.tag} onSelect={() => pick(row.tag)}>
                <span className="flex-1 truncate">{row.tag}</span>
                {row.candidates !== undefined && (
                  <span className="tabular text-xs text-muted-foreground">{row.candidates}</span>
                )}
              </CommandItem>
            ))}
          </CommandGroup>
        )}
      </CommandList>
    </Command>
  );
}

/** `TagCommand` in a popover under a trigger. */
export function TagPicker({
  trigger,
  onPick,
  only,
  heading,
  align = "start",
}: {
  trigger: ReactNode;
  onPick: (tag: string) => void;
  only?: string[];
  heading?: string;
  align?: "start" | "end" | "center";
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent className="w-64 p-0" align={align}>
        <TagCommand
          only={only}
          heading={heading}
          onPick={(tag) => {
            onPick(tag);
            setOpen(false);
          }}
        />
      </PopoverContent>
    </Popover>
  );
}
