/** Class-string helpers of the design system, for elements that are not ui.tsx components. */
import { cn } from '@/lib/utils'

export type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
export type Size = 'sm' | 'md'

const variants: Record<Variant, string> = {
  primary: 'bg-accent text-accent-fg shadow-card hover:bg-accent/90 active:bg-accent/85',
  secondary:
    'border border-border bg-surface text-fg shadow-card hover:border-border-strong hover:bg-surface-2',
  ghost: 'text-muted hover:bg-surface-2 hover:text-fg',
  danger:
    'border border-border bg-surface text-danger shadow-card hover:border-danger/50 hover:bg-danger/8',
}

const sizes: Record<Size, string> = {
  sm: 'h-8 gap-1.5 px-3 text-xs',
  md: 'h-9 gap-2 px-3.5 text-sm',
}

/** Class string for anything that should look like a button (links, labels). */
export function buttonClass(variant: Variant = 'secondary', size: Size = 'md', className?: string) {
  return cn(
    'inline-flex shrink-0 items-center justify-center rounded-lg font-medium whitespace-nowrap transition-colors duration-150 select-none',
    'disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50',
    sizes[size],
    variants[variant],
    className,
  )
}

/** Segmented control look for tab rows (the caller owns the buttons). */
export const segmented = {
  group: 'inline-flex items-center gap-0.5 rounded-lg border border-border bg-surface-2 p-0.5',
  item: (active: boolean) =>
    cn(
      'inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium whitespace-nowrap transition-colors',
      active ? 'bg-surface text-fg shadow-card ring-1 ring-border' : 'text-muted hover:text-fg',
    ),
}
