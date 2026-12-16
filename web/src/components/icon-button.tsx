"use client";

import type { ComponentProps, ReactNode } from "react";
import { cn } from "cn";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/**
 * An icon-only button. The label is both its accessible name and a real tooltip, which opens on
 * keyboard focus as well as on hover. On a touch screen an invisible margin makes it 44px to hit,
 * without making it look any bigger.
 */
export function IconButton({
  label,
  children,
  side,
  variant = "ghost",
  size = "icon",
  className,
  ...props
}: Omit<ComponentProps<typeof Button>, "aria-label"> & {
  label: string;
  children: ReactNode;
  side?: "top" | "bottom" | "left" | "right";
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant={variant}
          size={size}
          aria-label={label}
          className={cn(
            "relative pointer-coarse:after:absolute pointer-coarse:after:top-1/2 pointer-coarse:after:left-1/2 pointer-coarse:after:size-11 pointer-coarse:after:-translate-1/2",
            className,
          )}
          {...props}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent side={side}>{label}</TooltipContent>
    </Tooltip>
  );
}
