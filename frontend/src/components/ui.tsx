/** Cutify design-system primitives. Token-based, so they follow the light and dark theme. */
import type { ComponentProps, HTMLAttributes, ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { buttonClass, type Size, type Variant } from './styles'

/* ------------------------------------------------------------------ buttons */

export function Button({
  variant = 'primary',
  size = 'md',
  className,
  ...props
}: ComponentProps<'button'> & { variant?: Variant; size?: Size }) {
  return <button className={buttonClass(variant, size, className)} {...props} />
}

/** Square icon-only button. Always pass an aria-label. */
export function IconButton({
  className,
  size = 'md',
  type = 'button',
  ...props
}: ComponentProps<'button'> & { size?: Size }) {
  return (
    <button
      type={type}
      className={cn(
        'inline-flex shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-fg disabled:pointer-events-none disabled:opacity-50',
        size === 'sm' ? 'size-8' : 'size-9',
        className,
      )}
      {...props}
    />
  )
}

/* -------------------------------------------------------------------- cards */

export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('rounded-xl border border-border bg-surface shadow-card', className)}
      {...props}
    />
  )
}

export function CardHeader({
  title,
  description,
  action,
}: {
  title: ReactNode
  description?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex min-h-13 items-center justify-between gap-3 border-b border-border px-5 py-3">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold">{title}</h2>
        {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
      </div>
      {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
    </div>
  )
}

/* ------------------------------------------------------------------- badges */

export type Tone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'accent'

const dots: Record<Tone, string> = {
  neutral: 'bg-muted',
  ok: 'bg-ok',
  warn: 'bg-warn',
  danger: 'bg-danger',
  info: 'bg-accent',
  accent: 'bg-accent',
}

/** Quiet status pill: neutral chip, the tone shows as a small dot. */
export function Badge({ tone = 'neutral', children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={cn(
        'inline-flex h-5 items-center gap-1.5 rounded-full border border-border bg-surface-2 px-2 text-2xs font-medium whitespace-nowrap',
        tone === 'neutral' ? 'text-muted' : 'text-fg',
      )}
    >
      {tone !== 'neutral' && (
        <span className={cn('size-1.5 rounded-full', dots[tone])} aria-hidden />
      )}
      {children}
    </span>
  )
}

/* ----------------------------------------------------------------- progress */

export function Progress({ value, tone = 'accent' }: { value: number; tone?: Tone }) {
  const pct = Math.max(0, Math.min(100, value))
  const bar: Record<Tone, string> = {
    neutral: 'bg-muted',
    ok: 'bg-ok',
    warn: 'bg-warn',
    danger: 'bg-danger',
    info: 'bg-accent',
    accent: 'bg-accent',
  }
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-surface-2"
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
    >
      <div
        className={cn('h-full rounded-full transition-[width] duration-300', bar[tone])}
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

/* ------------------------------------------------------------------- fields */

const fieldSizes: Record<Size, string> = { sm: 'h-8 px-2.5 text-xs', md: 'h-9 px-3 text-sm' }

export function Input({
  className,
  size = 'md',
  ...props
}: Omit<ComponentProps<'input'>, 'size'> & { size?: Size }) {
  return <input className={cn('field', fieldSizes[size], className)} {...props} />
}

export function Select({
  className,
  size = 'md',
  ...props
}: Omit<ComponentProps<'select'>, 'size'> & { size?: Size }) {
  return <select className={cn('field', fieldSizes[size], className)} {...props} />
}

export function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  return <textarea className={cn('field px-3 py-2 text-sm', className)} {...props} />
}

/* ------------------------------------------------------------------- layout */

/** Every page uses the same width and padding, so headers never jump between pages. */
export function Page({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('mx-auto w-full max-w-6xl px-5 pt-8 pb-16 sm:px-8 lg:px-10', className)}
      {...props}
    />
  )
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="mb-7 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <h1 className="text-[1.375rem] leading-tight font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1.5 max-w-2xl text-sm text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  )
}

/** Grey block that holds the space of content still loading. */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('skeleton', className)} aria-hidden />
}

/** Centered message for an empty list or panel. */
export function EmptyState({
  icon,
  title,
  children,
  className,
}: {
  icon?: ReactNode
  title?: ReactNode
  children?: ReactNode
  className?: string
}) {
  return (
    <div className={cn('flex flex-col items-center px-6 py-12 text-center', className)}>
      {icon && (
        <div className="mb-3 flex size-10 items-center justify-center rounded-full bg-surface-2 text-muted">
          {icon}
        </div>
      )}
      {title && <p className="text-sm font-medium">{title}</p>}
      {children && <div className="mt-1 max-w-sm text-sm text-muted">{children}</div>}
    </div>
  )
}

/** Full-page loading state: same frame as a real page, so nothing jumps when data lands. */
export function PageSkeleton() {
  return (
    <Page aria-busy="true">
      <div className="mb-7">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="mt-2.5 h-4 w-80 max-w-full" />
      </div>
      <div className="space-y-6">
        <Skeleton className="h-40 rounded-xl" />
        <Skeleton className="h-64 rounded-xl" />
      </div>
    </Page>
  )
}
