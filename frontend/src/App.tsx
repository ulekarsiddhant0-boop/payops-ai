import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity, ArrowRightLeft, BadgeCheck, Boxes, ChevronDown, CircleDot, ClipboardList, CreditCard,
  FlaskConical, Gauge, LayoutDashboard, Menu, Moon, Settings, Sparkles, Sun, X,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { getSession, startSession } from './api'
import type { Merchant, Role, Session } from './api'
import { merchantNames, roleNames } from './format'
import { OverviewPage } from './Overview'
import { PaymentsPage, ReconciliationPage, SettlementsPage } from './Financial'
import { ApprovalsPage, AuditPage, InvestigationsPage } from './Investigations'
import { AnomaliesPage, SettingsPage, SimulationPage } from './Operations'
import { SystemHealthPage } from './SystemHealth'
import { ErrorState, Loading, ToastProvider, useToast } from './ui'

const groups = [
  {
    label: 'Workspace',
    links: [
      { name: 'Overview', path: '/', icon: LayoutDashboard },
      { name: 'Payments', path: '/payments', icon: CreditCard },
      { name: 'Reconciliation', path: '/reconciliation', icon: ArrowRightLeft },
      { name: 'Settlements', path: '/settlements', icon: Boxes },
      { name: 'Anomalies', path: '/anomalies', icon: Activity },
    ],
  },
  {
    label: 'Operations',
    links: [
      { name: 'Investigations', path: '/investigations', icon: Sparkles },
      { name: 'Approvals', path: '/approvals', icon: BadgeCheck },
      { name: 'Audit log', path: '/audit', icon: ClipboardList },
      { name: 'Evaluation & health', path: '/system', icon: Gauge },
    ],
  },
  {
    label: 'Sandbox',
    links: [
      { name: 'Simulation Lab', path: '/simulation', icon: FlaskConical },
      { name: 'Settings', path: '/settings', icon: Settings },
    ],
  },
]

export type Theme = 'dark' | 'light'

export function App() {
  return <ToastProvider><Workspace /></ToastProvider>
}

function Workspace() {
  const [theme, setTheme] = useState<Theme>(() => localStorage.getItem('payops-theme') === 'light' ? 'light' : 'dark')
  const [mobileMenu, setMobileMenu] = useState(false)
  const [accountMenu, setAccountMenu] = useState(false)
  const location = useLocation()
  const queryClient = useQueryClient()
  const toast = useToast()
  const session = useQuery({ queryKey: ['session'], queryFn: getSession, staleTime: 300_000 })
  const changeSession = useMutation({
    mutationFn: ({ role, merchant }: { role: Role; merchant: Merchant }) => startSession(role, merchant),
    onSuccess: async (next, change) => {
      if (change.merchant !== session.data?.merchant) {
        await queryClient.cancelQueries({ predicate: query => query.queryKey[0] !== 'session' })
        queryClient.removeQueries({ predicate: query => query.queryKey[0] !== 'session' })
      }
      queryClient.setQueryData(['session'], next)
      await queryClient.invalidateQueries({ predicate: query => query.queryKey[0] !== 'session' })
      setAccountMenu(false)
      toast({ title: 'Demo session updated', detail: `${merchantNames[next.merchant]} · ${roleNames[next.role]}` })
    },
  })
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('payops-theme', theme)
  }, [theme])
  const pathname = location.pathname
  const active = groups.flatMap(group => group.links).find(link => link.path === '/' ? pathname === '/' : pathname.startsWith(link.path))
  const actor = session.data

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      {mobileMenu && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileMenu(false)} />}
      <aside className={`sidebar${mobileMenu ? ' is-open' : ''}`} aria-label="Sidebar">
        <Link to="/" className="wordmark" onClick={() => setMobileMenu(false)} aria-label="PayOps AI home">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span>PayOps<span className="brand-ai"> AI</span><small>PAYMENT OPERATIONS</small></span>
        </Link>
        <div className="sidebar-content">
          <div className="merchant-tile">
            <span className="merchant-icon">{actor?.merchant === 'northstar' ? 'NR' : 'MC'}</span>
            <span><strong>{actor ? merchantNames[actor.merchant] : 'Demo workspace'}</strong><small>Merchant workspace</small></span>
          </div>
          <nav aria-label="Main navigation">
            {groups.map(group => (
              <div className="nav-group" key={group.label}>
                <p>{group.label}</p>
                {group.links.map(({ name, path, icon: Icon }) => (
                  <NavLink className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`} end={path === '/'} key={path} to={path} onClick={() => setMobileMenu(false)}>
                    <Icon size={17} strokeWidth={1.8} /><span>{name}</span>
                  </NavLink>
                ))}
              </div>
            ))}
          </nav>
        </div>
        <div className="sidebar-footer">
          <span className="sandbox-icon"><CircleDot size={16} /></span>
          <span><strong>{actor?.read_only ? 'Hosted demo' : 'Sandbox mode'}</strong><small>Synthetic payment data</small></span>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <div className="topbar-left">
            <button className="icon-button mobile-toggle" onClick={() => setMobileMenu(!mobileMenu)} aria-label={mobileMenu ? 'Close navigation' : 'Open navigation'} aria-expanded={mobileMenu}>
              {mobileMenu ? <X size={20} /> : <Menu size={20} />}
            </button>
            <div className="breadcrumb"><span>Workspace</span><span className="breadcrumb-slash">/</span><strong>{active?.name ?? 'Overview'}</strong></div>
          </div>
          <div className="topbar-actions">
            <span className="environment-badge"><i /> Simulation</span>
            <button className="icon-button theme-button" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}>
              {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
            </button>
            {actor && <div className="topbar-separator" />}
            {actor?.read_only && <span className="environment-badge">Read-only demo</span>}
            {actor && !actor.read_only && <div className="account-control">
              <button className="account-button" aria-expanded={accountMenu} aria-controls="account-popover" onClick={() => setAccountMenu(!accountMenu)}>
                <span className="avatar">{actor.role === 'approver' ? 'AP' : actor.role === 'admin' ? 'AD' : 'OA'}</span>
                <span className="account-text"><strong>{roleNames[actor.role]}</strong><small>Demo access</small></span>
                <ChevronDown size={14} />
              </button>
              {accountMenu && (
                <div className="account-popover" id="account-popover" onKeyDown={event => { if (event.key === 'Escape') setAccountMenu(false) }}>
                  <strong>Demo access</strong>
                  <label>Role
                    <select aria-label="Demo role" value={actor.role} disabled={changeSession.isPending} onChange={event => changeSession.mutate({ role: event.target.value as Role, merchant: actor.merchant })}>
                      {Object.entries(roleNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                  </label>
                  <label>Merchant
                    <select aria-label="Demo merchant" value={actor.merchant} disabled={changeSession.isPending} onChange={event => changeSession.mutate({ role: actor.role, merchant: event.target.value as Merchant })}>
                      {Object.entries(merchantNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                  </label>
                  {changeSession.isError && <ErrorState error={changeSession.error} inline />}
                </div>
              )}
            </div>}
          </div>
        </header>
        <main className="main-content" id="main-content">
          {session.isPending && <Loading label="Connecting to workspace" />}
          {session.isError && <ErrorState error={session.error} retry={() => void session.refetch()} />}
          {actor && <WorkspaceRoutes key={actor.merchant} session={actor} theme={theme} setTheme={setTheme} />}
        </main>
      </div>
    </div>
  )
}

function WorkspaceRoutes({ session, theme, setTheme }: { session: Session; theme: Theme; setTheme: (theme: Theme) => void }) {
  const readOnly = session.read_only ?? false
  return (
    <Routes>
      <Route path="/" element={<OverviewPage session={session} />} />
      <Route path="/payments" element={<PaymentsPage readOnly={readOnly} />} />
      <Route path="/reconciliation" element={<ReconciliationPage readOnly={readOnly} />} />
      <Route path="/settlements" element={<SettlementsPage readOnly={readOnly} />} />
      <Route path="/anomalies" element={<AnomaliesPage readOnly={readOnly} />} />
      <Route path="/investigations" element={<InvestigationsPage session={session} />} />
      <Route path="/approvals" element={<ApprovalsPage session={session} />} />
      <Route path="/audit" element={<AuditPage />} />
      <Route path="/system" element={<SystemHealthPage />} />
      <Route path="/simulation" element={<SimulationPage session={session} />} />
      <Route path="/settings" element={<SettingsPage session={session} theme={theme} setTheme={setTheme} />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
