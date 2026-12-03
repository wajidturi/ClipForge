import { Moon, Sun } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Navigate, NavLink, Outlet } from 'react-router'
import { CutifyMark } from '@/components/CutifyMark'
import { Toaster } from '@/components/feedback'
import { useConnection, useServerEvents } from '@/lib/events'
import { settingValue, useSettings } from '@/lib/settings'
import { useStats } from '@/lib/shorts'
import { useTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'
import { NAV } from './nav'

function ConnectionDot() {
  const { t } = useTranslation()
  const state = useConnection((s) => s.state)
  const color = { open: 'bg-ok', connecting: 'bg-warn', closed: 'bg-danger' }[state]
  return (
    <div
      className="flex items-center gap-2 px-1 text-xs text-muted"
      role="status"
      title={t(`conn.${state}`)}
    >
      <span className={cn('size-1.5 rounded-full', color)} aria-hidden />
      <span className="max-md:sr-only">{t(`conn.${state}`)}</span>
    </div>
  )
}

export function AppShell() {
  const { t } = useTranslation()
  const { theme, toggle } = useTheme()
  useServerEvents()
  const settings = useSettings()
  const stats = useStats()
  const toReview = stats.data?.shorts.review ?? 0
  // First run: show the setup wizard once (it sets `onboarded`).
  if (settings.data && settingValue<boolean>(settings.data, 'onboarded') === false)
    return <Navigate to="/welcome" replace />

  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-border bg-surface max-md:w-16">
        <div className="flex h-15 items-center gap-2.5 px-5 max-md:justify-center max-md:px-0">
          <CutifyMark className="size-7 shrink-0 text-fg" />
          <span className="text-[0.9375rem] font-semibold tracking-tight max-md:sr-only">
            {t('app.name')}
          </span>
        </div>
        <nav className="flex-1 space-y-px overflow-y-auto px-3 py-3 max-md:px-2" aria-label="Main">
          {NAV.map(({ to, key, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              title={t(`nav.${key}`)}
              className={({ isActive }) =>
                cn(
                  'group relative flex h-9 items-center gap-3 rounded-lg px-3 text-sm transition-colors max-md:justify-center max-md:px-0',
                  isActive
                    ? 'bg-surface-2 font-medium text-fg'
                    : 'text-muted hover:bg-surface-2/70 hover:text-fg',
                )
              }
            >
              {({ isActive }) => (
                <>
                  <Icon
                    size={17}
                    strokeWidth={isActive ? 2.1 : 1.8}
                    className={cn('shrink-0', isActive && 'text-accent')}
                    aria-hidden
                  />
                  <span className="flex-1 truncate max-md:sr-only">{t(`nav.${key}`)}</span>
                  {key === 'review' && toReview > 0 && (
                    <span className="min-w-5 rounded-full bg-accent px-1.5 text-center text-2xs leading-5 font-semibold text-accent-fg tabular-nums max-md:absolute max-md:top-0.5 max-md:right-0.5 max-md:min-w-4 max-md:px-1 max-md:leading-4">
                      {toReview}
                    </span>
                  )}
                </>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="flex h-13 items-center justify-between gap-2 border-t border-border px-4 max-md:flex-col max-md:justify-center max-md:px-0 max-md:h-auto max-md:py-3">
          <ConnectionDot />
          <button
            onClick={toggle}
            className="flex size-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-fg"
            aria-label={t('theme.toggle')}
            title={t('theme.toggle')}
          >
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <Outlet />
      </main>
      <Toaster />
    </div>
  )
}
