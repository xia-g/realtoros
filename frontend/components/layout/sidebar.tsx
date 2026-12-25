'use client'
import Link from 'next/link'
import { useUIStore } from '@store/ui'
import { useAuthStore } from '@store/auth'
import { cn } from '@/lib/utils'
import { RU, label, MEMBERSHIP_ROLE } from '@/lib/i18n'

type NavItem = {
  section: string
  label: string
  href: string
  icon: string
  group?: string
}

const G = RU.nav.groups

// Подписи берутся из общего словаря (lib/i18n/ru.ts), чтобы меню и заголовки
// страниц не разъезжались.
const navItems: NavItem[] = [
  { section: 'dashboard', label: RU.nav.dashboard, href: '/', icon: '\u25FB' },
  // ── Бухгалтерия ──
  { section: 'accounting-events', label: RU.nav.accountingEvents, href: '/accounting/events', icon: '\u25A3', group: G.accounting },
  { section: 'accounting-decisions', label: RU.nav.accountingDecisions, href: '/accounting/decisions', icon: '\u25C7', group: G.accounting },
  { section: 'accounting-replay', label: RU.nav.accountingReplay, href: '/accounting/replay', icon: '\u21BB', group: G.accounting },
  { section: 'accounting-operations', label: RU.nav.accountingOperations, href: '/accounting/operations', icon: '\u2691', group: G.accounting },
  // ── Главная книга ──
  { section: 'ledger-entries', label: RU.nav.ledgerEntries, href: '/ledger/entries', icon: '\u25C8', group: G.ledger },
  { section: 'ledger-accounts', label: RU.nav.ledgerAccounts, href: '/ledger/accounts', icon: '\u25A1', group: G.ledger },
  { section: 'ledger-periods', label: RU.nav.ledgerPeriods, href: '/ledger/periods', icon: '\u25CB', group: G.ledger },
  // ── Налоги ──
  { section: 'tax-registers', label: RU.nav.taxRegisters, href: '/tax/registers', icon: '\u2B22', group: G.tax },
  { section: 'tax-assignments', label: RU.nav.taxAssignments, href: '/tax/assignments', icon: '\u21C4', group: G.tax },
  { section: 'tax-policies', label: RU.nav.taxPolicies, href: '/tax/policies', icon: '\u2696', group: G.tax },
  { section: 'tax-optimization', label: RU.nav.taxOptimization, href: '/tax/optimization', icon: '\u26A1', group: G.tax },
  // ── Отчёты ──
  { section: 'reports-turnover', label: RU.nav.reportsTurnover, href: '/reports/turnover', icon: '\u2211', group: G.reports },
  { section: 'reports-tax-summary', label: RU.nav.reportsTaxSummary, href: '/reports/tax-summary', icon: '\u20BD', group: G.reports },
  { section: 'reports-drafts', label: RU.nav.reportsDrafts, href: '/reports/drafts', icon: '\u2630', group: G.reports },
  { section: 'reports-templates', label: RU.nav.reportsTemplates, href: '/reports/templates', icon: '\u2714', group: G.reports },
  { section: 'reports-audit', label: RU.nav.reportsAudit, href: '/reports/audit', icon: '\u2606', group: G.reports },
  // ── Сверка ──
  { section: 'reconciliation-runs', label: RU.nav.reconciliationRuns, href: '/reconciliation/runs', icon: '\u2691', group: G.reconciliation },
  { section: 'reconciliation-matches', label: RU.nav.reconciliationMatches, href: '/reconciliation/matches', icon: '\u2713', group: G.reconciliation },
  { section: 'reconciliation-gaps', label: RU.nav.reconciliationGaps, href: '/reconciliation/gaps', icon: '\u26A0', group: G.reconciliation },
  // ── Управление ──
  { section: 'control-actions', label: RU.nav.controlActions, href: '/control/actions', icon: '\u2699', group: G.control },
  { section: 'control-approval', label: RU.nav.controlApproval, href: '/control/approval', icon: '\u2714', group: G.control },
  { section: 'control-state', label: RU.nav.controlState, href: '/control/state', icon: '\u2693', group: G.control },
  { section: 'control-metrics', label: RU.nav.controlMetrics, href: '/control/metrics', icon: '\u2261', group: G.control },
  // ── Импорт ──
  { section: 'imports-bank', label: RU.nav.importsBank, href: '/imports', icon: '\u21E7', group: G.imports },
  { section: 'imports-documents', label: RU.nav.importsDocuments, href: '/imports/documents', icon: '\u25A3', group: G.imports },
  { section: 'imports-ocr', label: RU.nav.importsOcr, href: '/imports/ocr', icon: '\u2316', group: G.imports },
  { section: 'imports-history', label: RU.nav.importsHistory, href: '/imports/history', icon: '\u23F0', group: G.imports },
  { section: 'ocr-lab', label: RU.nav.ocrLab, href: '/ocr', icon: '\u25A4', group: G.imports },
  { section: 'companies', label: RU.nav.companies, href: '/companies', icon: '\u26B2', group: G.settings },
  { section: 'settings', label: RU.nav.settings, href: '/settings', icon: '\u2699', group: G.settings },
  // ── Календарь ──
  { section: 'obligations', label: RU.nav.obligations, href: '/obligations', icon: '\uD83D\uDCC5', group: G.calendar },
  { section: 'scheduler', label: RU.nav.scheduler, href: '/scheduler', icon: '\u23F1', group: G.calendar },
]

// CRM — раскрывающийся блок под меню.
const crmItems: NavItem[] = [
  { section: 'clients', label: RU.nav.clients, href: '/clients', icon: '\u25C9' },
  { section: 'leads', label: RU.nav.leads, href: '/leads', icon: '\u2B21' },
  { section: 'properties', label: RU.nav.properties, href: '/properties', icon: '\u25C7' },
  { section: 'deals', label: RU.nav.deals, href: '/deals', icon: '\u25C6' },
  { section: 'documents', label: RU.nav.documents, href: '/documents', icon: '\u25A3' },
  { section: 'compliance', label: RU.nav.compliance, href: '/compliance', icon: '\u2696' },
  { section: 'operations', label: RU.nav.operations, href: '/operations', icon: '\u2699' },
]

export function Sidebar() {
  const { sidebar, activeSection, setActiveSection } = useUIStore()
  const { user } = useAuthStore()
  const collapsed = sidebar === 'collapsed'

  const linkClass = (section: string) =>
    cn(
      'flex items-center gap-3 px-3 py-1.5 rounded-lg text-sm transition-colors',
      activeSection === section
        ? 'bg-brand-100 text-brand-800 font-medium'
        : 'text-foreground hover:bg-gray-100'
    )

  // Render a nav item
  const NavLink = ({ item }: { item: NavItem }) => (
    <Link key={item.section} href={item.href}
      onClick={() => setActiveSection(item.section as any)}
      className={linkClass(item.section)}>
      <span className="text-base w-5 text-center">{item.icon}</span>
      {!collapsed && <span>{item.label}</span>}
    </Link>
  )

  // Group items
  const groups: Record<string, NavItem[]> = {}
  for (const item of navItems) {
    if (item.group) {
      if (!groups[item.group]) groups[item.group] = []
      groups[item.group].push(item)
    }
  }

  return (
    <aside className={cn(
      'flex flex-col border-r bg-card transition-all overflow-y-auto',
      collapsed ? 'w-16' : 'w-56'
    )}>
      <div className="p-4 border-b shrink-0">
        <h2 className={cn('font-bold', collapsed && 'text-center')}>
          {collapsed ? RU.brand.short : RU.brand.name}
        </h2>
      </div>
      <nav className="flex-1 p-2 space-y-3">
        {/* Дашборд */}
        <NavLink item={{ section: 'dashboard', label: RU.nav.dashboard, href: '/', icon: '\u25FB' }} />

        {/* Группы меню */}
        {Object.entries(groups).map(([group, items]) => (
          <div key={group} className="space-y-0.5">
            {!collapsed && (
              <p className="text-[10px] uppercase tracking-wider text-muted-foreground px-3 py-1 font-semibold">
                {group}
              </p>
            )}
            {items.map((item) => (
              <div key={item.section}>
                <NavLink item={item} />
              </div>
            ))}
          </div>
        ))}

        {/* CRM */}
        <div className="space-y-0.5 pt-2 border-t">
          {!collapsed && (
            <p className="text-[10px] uppercase tracking-wider text-muted-foreground px-3 py-1 font-semibold">
              {G.crm}
            </p>
          )}
          {crmItems.map((item) => (
            <Link key={item.section} href={item.href}
              onClick={() => setActiveSection(item.section as any)}
              className={linkClass(item.section)}>
              <span className="text-base w-5 text-center">{item.icon}</span>
              {!collapsed && <span>{item.label}</span>}
            </Link>
          ))}
        </div>
      </nav>
      <div className="p-3 border-t shrink-0">
        {!collapsed && user && (
          <div className="text-xs text-muted-foreground">
            <p className="font-medium">{user.full_name}</p>
            <p>{label(MEMBERSHIP_ROLE, user.role)}</p>
          </div>
        )}
      </div>
    </aside>
  )
}
