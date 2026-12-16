import { cn } from "cn";
import { scoreTone, type Tone } from "@/lib/present";

const TONE_FILL: Record<Tone, string> = {
  strong: "bg-tone-strong",
  fair: "bg-tone-fair",
  thin: "bg-tone-thin",
};

/** Scores are shown whole everywhere a single figure stands for one; breakdowns use one decimal. */
export function wholeScore(value: number): string {
  return Math.round(value).toString();
}

/**
 * One score, compact: a short label, the figure, and a hairline meter whose colour carries the
 * strong / fair / thin reading, so the number stays the thing that is read.
 */
export function ScoreFigure({
  label,
  name = label,
  value,
  className,
}: {
  label: string;
  /** The full name, for the tooltip and screen readers, when `label` is abbreviated. */
  name?: string;
  value: number;
  className?: string;
}) {
  const tone = scoreTone(value);
  const width = Math.min(Math.max(value, 0), 100);
  return (
    <div
      className={cn("w-[4.5rem]", className)}
      title={`${name} ${wholeScore(value)} of 100 · ${tone}`}
    >
      <div className="flex items-baseline justify-between gap-1.5">
        <span className="text-[11px] text-muted-foreground">{label}</span>
        <span className="tabular text-sm font-semibold text-foreground">{wholeScore(value)}</span>
      </div>
      <div
        className="mt-1 h-[3px] overflow-hidden rounded-full bg-muted"
        role="meter"
        aria-label={name}
        aria-valuenow={Math.round(value)}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cn("h-full rounded-full", TONE_FILL[tone])}
          style={{ width: `${width}%` }}
        />
      </div>
    </div>
  );
}
