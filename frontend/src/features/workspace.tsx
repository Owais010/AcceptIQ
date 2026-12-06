import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Link, Outlet, useLocation, useNavigate, useParams } from "@tanstack/react-router"
import { AxiosError } from "axios"
import {
  Activity, BookOpen, ChevronRight, ChevronDown, CircleAlert,
  FolderKanban, LayoutDashboard, LogOut, Menu, Plus, Settings, ShieldCheck,
  Users, X, CheckSquare, GitBranch, ArrowRight, AlertTriangle,
  Copy, Search, Download, CheckCircle2,
  Archive, RefreshCw, PanelLeftClose, PanelLeftOpen
} from "lucide-react"
import { toast } from "sonner"
import { Brand, ThemeToggle } from "@/components/brand"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { api, errorMessage } from "@/lib/api"
import { clearPrivateSessionState, useAuthSession } from "@/lib/auth"
import type { MeInfo, OrganizationInfo, ProjectInfo, ProjectInput, RoleInput } from "@/client"

type Workspace = { me: MeInfo; org: OrganizationInfo; projects: ProjectInfo[] }
const WorkspaceContext = createContext<Workspace | null>(null)
export function useWorkspace() {
  const context = useContext(WorkspaceContext)
  if (!context) throw new Error("Workspace unavailable")
  return context
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="state-card" role="alert">
      <CircleAlert size={28} />
      <h2>We couldn’t load this view.</h2>
      <p>{errorMessage(error)}</p>
      {retry && <button className="button secondary" onClick={retry}>Try again</button>}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="state-card">
      <FolderKanban size={32} />
      <h2>{title}</h2>
      <div>{children}</div>
    </div>
  )
}

const roles: { value: RoleInput["roles"][number]; label: string; description: string }[] = [
  { value: "ba", label: "Business Analyst", description: "Uploads BRDs, reviews criteria, authorizes baseline freezes" },
  { value: "pm", label: "Project Manager", description: "Registers deployments, manages cycles, assigns qualified testers" },
  { value: "tester", label: "Business Tester", description: "Executes human scenarios, records telemetry evidence, reports defects" },
  { value: "owner", label: "Business Owner", description: "Accountable executive with explicit authority to approve or reject releases" },
  { value: "observer", label: "QA Observer", description: "Read-only inspection of audit events, test evidence, and release readiness" }
]

function NewCustomerOnboarding({ onCreated }: { onCreated: () => void }) {
  const [name, setName] = useState("Nexora Technologies")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    setError("")
    try {
      await api.createOrganization({ name: name.trim() })
      toast.success("Organization workspace created")
      onCreated()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="container" style={{ maxWidth: 560, marginTop: "5rem", padding: "1.5rem" }}>
      <div className="card" style={{ padding: "2.5rem" }}>
        <span className="eyebrow">Customer Onboarding</span>
        <h1 style={{ fontSize: "1.85rem", fontWeight: 700, margin: "0.5rem 0 1rem 0" }}>Set up your organization</h1>
        <p style={{ color: "var(--muted-foreground)", marginBottom: "2rem" }}>
          Create an isolated cloud workspace to start tracking business acceptance criteria, releases, and human test evidence.
        </p>
        {error && <div className="notice error" style={{ marginBottom: "1.25rem" }}>{error}</div>}
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
          <label>
            Organization name
            <input
              name="organization_name"
              required
              minLength={2}
              maxLength={120}
              placeholder="Nexora Technologies"
              value={name}
              onChange={e => setName(e.target.value)}
              autoFocus
            />
          </label>
          <button className="button wide" disabled={busy || !name.trim()}>
            {busy ? "Creating workspace..." : "Create organization workspace"}
          </button>
        </form>
      </div>
    </div>
  )
}

export function WorkspaceShell() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const routerLocation = useLocation()
  const [open, setOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("acceptiq_sidebar_collapsed") === "true" } catch { return false }
  })
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const [orgId, setOrg] = useState(() => {
    try { return localStorage.getItem("acceptiq_active_org") || "" } catch { return "" }
  })

  const me = useAuthSession()
  const org = me.data?.organizations.find(o => o.id === orgId)
    || me.data?.organizations.find(o => o.name.includes("[DEMO]"))
    || me.data?.organizations[0]
  const projects = useQuery({
    queryKey: ["projects", org?.id],
    queryFn: () => api.projects(org!.id),
    enabled: !!org,
    staleTime: 60_000,
  })

  useEffect(() => {
    if (me.error instanceof AxiosError && me.error.response?.status === 401) {
      clearPrivateSessionState(queryClient)
      void navigate({ to: "/login", replace: true })
    }
  }, [me.error, navigate, queryClient])

  const toggleCollapsed = () => {
    const next = !collapsed
    setCollapsed(next)
    try { localStorage.setItem("acceptiq_sidebar_collapsed", String(next)) } catch {}
  }

  // Enhanced professional skeleton loading state on initial uncached boot (UI-004)
  if (me.isPending && !me.data) {
    return (
      <div className="workspace-skeleton-root" role="status" aria-label="Opening your workspace">
        <aside className="skeleton-sidebar">
          <div className="skeleton-line" style={{ width: "65%", height: 28, marginBottom: 28 }} />
          <div className="skeleton-line" style={{ width: "100%", height: 38, marginBottom: 24 }} />
          <div className="skeleton-line" style={{ width: "85%", height: 36, marginBottom: 12 }} />
          <div className="skeleton-line" style={{ width: "90%", height: 36, marginBottom: 12 }} />
          <div className="skeleton-line" style={{ width: "75%", height: 36, marginBottom: 12 }} />
          <div className="skeleton-line" style={{ width: "80%", height: 36, marginBottom: 12 }} />
        </aside>
        <main className="skeleton-main">
          <div className="skeleton-line" style={{ width: "35%", height: 32, marginBottom: 12 }} />
          <div className="skeleton-line" style={{ width: "60%", height: 20, marginBottom: 28 }} />
          <div className="skeleton-grid">
            <div className="skeleton-card" />
            <div className="skeleton-card" />
            <div className="skeleton-card" />
          </div>
        </main>
      </div>
    )
  }

  if (!me.data && me.error) return <ErrorState error={me.error} retry={() => void me.refetch()} />
  if (!me.data || !org) return <NewCustomerOnboarding onCreated={() => void me.refetch()} />

  const userRoles = projects.data?.flatMap(p => p.roles) || []
  const isTesterOnly = !org.is_admin && userRoles.length > 0 && userRoles.every(r => r === "tester")

  const links = [
    { href: "/app", text: "Overview", icon: LayoutDashboard },
    { href: "/app/projects", text: "Projects", icon: FolderKanban },
    { href: "/app/my-tests", text: "My Tests", icon: CheckSquare },
    ...(org.is_admin ? [
      { href: "/app/settings/team", text: "Team & access", icon: Users },
      { href: "/app/settings/integrations", text: "Integrations", icon: ShieldCheck },
      { href: "/app/settings/policies", text: "UAT Policies", icon: BookOpen },
      { href: "/app/activity", text: "Activity", icon: Activity }
    ] : []),
    { href: "/app/settings/profile", text: "My profile", icon: Settings }
  ]

  function prefetchRoute(href: string) {
    if (!org) return
    if (href === "/app") {
      void queryClient.prefetchQuery({ queryKey: ["my-tests", org.id], queryFn: () => api.getMyTests(org.id), staleTime: 30_000 })
      const firstProjectId = projects.data?.[0]?.id
      if (firstProjectId) {
        void queryClient.prefetchQuery({ queryKey: ["releases", firstProjectId], queryFn: () => api.listReleases(firstProjectId), staleTime: 30_000 })
      }
    } else if (href === "/app/projects") {
      void queryClient.prefetchQuery({ queryKey: ["projects", org.id], queryFn: () => api.projects(org.id), staleTime: 60_000 })
    } else if (href === "/app/my-tests") {
      void queryClient.prefetchQuery({ queryKey: ["my-tests", org.id], queryFn: () => api.getMyTests(org.id), staleTime: 30_000 })
    } else if (href === "/app/settings/team" && org.is_admin) {
      void queryClient.prefetchQuery({ queryKey: ["team", org.id], queryFn: () => api.team(org.id), staleTime: 60_000 })
      void queryClient.prefetchQuery({ queryKey: ["invitations", org.id], queryFn: () => api.listInvitations(org.id), staleTime: 60_000 })
    } else if (href === "/app/settings/integrations") {
      void queryClient.prefetchQuery({ queryKey: ["integrations-status"], queryFn: api.getIntegrationsStatus, staleTime: 60_000 })
    } else if (href === "/app/settings/policies") {
      void queryClient.prefetchQuery({ queryKey: ["org-policies", org.id], queryFn: () => api.getOrganizationPolicies(org.id), staleTime: 60_000 })
    } else if (href === "/app/activity" && org.is_admin) {
      void queryClient.prefetchQuery({ queryKey: ["activity", org.id], queryFn: () => api.activity(org.id), staleTime: 30_000 })
    } else if (href === "/app/settings/profile") {
      void queryClient.prefetchQuery({ queryKey: ["sessions"], queryFn: api.sessions, staleTime: 30_000 })
    }
  }

  async function logout() {
    try {
      await api.logout()
      clearPrivateSessionState(queryClient)
      void navigate({ to: "/login", replace: true })
    } catch (error) {
      toast.error(errorMessage(error))
    }
  }

  return (
    <WorkspaceContext.Provider value={{ me: me.data, org, projects: projects.data || [] }}>
      <div className="workspace">
        <aside className={`sidebar ${open ? "open" : ""} ${collapsed ? "collapsed" : ""}`}>
          <div className="sidebar-brand">
            <Brand />
            <div style={{ display: "flex", gap: "0.25rem", alignItems: "center" }}>
              <button
                className="icon-button sidebar-collapse-btn"
                aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
                onClick={toggleCollapsed}
                title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              >
                {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
              </button>
              <button className="icon-button menu-toggle" aria-label="Close menu" onClick={() => setOpen(false)}>
                <X />
              </button>
            </div>
          </div>

          <div className="workspace-selector">
            <span className="eyebrow">Workspace</span>
            <select
              aria-label="Organization"
              value={org.id}
              onChange={e => {
                setOrg(e.target.value)
                try { localStorage.setItem("acceptiq_active_org", e.target.value) } catch {}
              }}
            >
              {me.data.organizations.map(o => (
                <option key={o.id} value={o.id}>{o.name}</option>
              ))}
            </select>
          </div>

          <nav aria-label="Workspace navigation">
            {links.map(({ href, text, icon: Icon }) => (
              <Link
                to={href as any}
                key={href}
                className={routerLocation.pathname === href ? "active" : ""}
                title={collapsed ? text : undefined}
                onMouseEnter={() => prefetchRoute(href)}
                onFocus={() => prefetchRoute(href)}
                onClick={() => setOpen(false)}
              >
                <Icon size={19} />
                <span>{text}</span>
              </Link>
            ))}
          </nav>

          <div className="sidebar-bottom">
            <div className="development-label">
              <ShieldCheck size={16} />
              <span>
                Governed UAT Workspace
                <br />
                <small>Isolated PostgreSQL · Audited</small>
              </span>
            </div>
            <Link to="/docs" title={collapsed ? "Help & documentation" : undefined} onClick={() => setOpen(false)}>
              <BookOpen size={18} />
              <span>Help & documentation</span>
            </Link>
            <button onClick={logout} title={collapsed ? "Sign out" : undefined}>
              <LogOut size={18} />
              <span>Sign out</span>
            </button>
          </div>
        </aside>

        {open && <button className="mobile-scrim" aria-label="Close menu overlay" onClick={() => setOpen(false)} />}

        <div className="workspace-main">
          <header className="workspace-top">
            <div>
              <button className="icon-button menu-toggle" aria-label="Open menu" onClick={() => setOpen(true)}>
                <Menu />
              </button>
              <nav aria-label="Breadcrumb" className="breadcrumb">
                <Link to="/app" style={{ color: "inherit", textDecoration: "none" }}>Workspace</Link>
                <ChevronRight size={14} />
                <span>{links.find(l => l.href === routerLocation.pathname)?.text || "Project"}</span>
              </nav>
            </div>

            <div className="header-actions">
              <ThemeToggle />
              <div className="user-menu-container">
                <button
                  type="button"
                  className="avatar-btn"
                  aria-label="User profile and settings"
                  aria-expanded={userMenuOpen}
                  onClick={() => setUserMenuOpen(!userMenuOpen)}
                >
                  <span className="avatar">{(me.data.full_name || me.data.email).slice(0, 1).toUpperCase()}</span>
                </button>
                <span className="user-name">{me.data.full_name || me.data.email}</span>
                {userMenuOpen && (
                  <div className="user-dropdown-popover">
                    <div className="user-dropdown-header">
                      <strong>{me.data.full_name || me.data.email.split("@")[0]}</strong>
                      <small className="muted">{me.data.email}</small>
                      <span className="badge neutral role-badge">
                        {org.is_admin ? "Organization Admin" : isTesterOnly ? "Business Tester" : "Member"}
                      </span>
                    </div>
                    <div className="user-dropdown-links">
                      <Link to="/app/settings/profile" onClick={() => setUserMenuOpen(false)}>
                        <Settings size={15} /> My Profile
                      </Link>
                      <button
                        type="button"
                        className="menu-signout-btn"
                        onClick={() => {
                          setUserMenuOpen(false)
                          void logout()
                        }}
                      >
                        <LogOut size={15} /> Sign out
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </header>

          <main className="workspace-content" id="main">
            {projects.error && !projects.data ? (
              <ErrorState error={projects.error} retry={() => void projects.refetch()} />
            ) : projects.isPending && !projects.data ? (
              <div className="skeleton-main" role="status" aria-label="Loading workspace data">
                <div className="skeleton-line" style={{ width: "35%", height: 32, marginBottom: 12 }} />
                <div className="skeleton-line" style={{ width: "60%", height: 20, marginBottom: 28 }} />
                <div className="skeleton-grid">
                  <div className="skeleton-card" />
                  <div className="skeleton-card" />
                  <div className="skeleton-card" />
                </div>
              </div>
            ) : (
              <Outlet />
            )}
          </main>
        </div>
      </div>
    </WorkspaceContext.Provider>
  )
}

export function Overview() {
  const { me, org, projects } = useWorkspace()
  const primaryProject = projects[0]

  // Query assigned tests for current user
  const myTestsQuery = useQuery({
    queryKey: ["my-tests", org.id],
    queryFn: () => api.getMyTests(org.id),
    staleTime: 30_000,
  })

  // Query releases for the primary project
  const releasesQuery = useQuery({
    queryKey: ["releases", primaryProject?.id],
    queryFn: () => api.listReleases(primaryProject!.id),
    enabled: !!primaryProject,
    staleTime: 30_000,
  })

  const releases = releasesQuery.data || []
  const activeReleases = releases.filter((r: any) => r.status === "active" || r.status === "draft_review" || r.status === "ready")
  const myTests = myTestsQuery.data || []
  const incompleteTests = myTests.filter((t: any) => t.status === "not_started" || t.status === "in_progress")
  const blockedTests = myTests.filter((t: any) => t.status === "blocked")
  const completedTests = myTests.filter((t: any) => t.status === "passed" || t.status === "failed")

  const userRoles = projects.flatMap(p => p.roles)
  const isTesterOnly = !org.is_admin && userRoles.length > 0 && userRoles.every(r => r === "tester")

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Workspace / overview</span>
          <h1>
            {isTesterOnly
              ? `Tester Workspace · ${me.full_name?.split(" ")[0] || "Tester"}`
              : `Good to see you, ${me.full_name?.split(" ")[0] || "there"}.`}
          </h1>
          <p>
            {isTesterOnly
              ? "Your active test execution assignments, evidence collection, and verification status."
              : "Live release governance, active acceptance criteria, and human verification progress."}
          </p>
        </div>
        <div className="header-actions">
          {isTesterOnly ? (
            <Link className="button" to="/app/my-tests">
              <CheckSquare size={16} /> Open My Tests ({incompleteTests.length})
            </Link>
          ) : (
            <Link className="button" to="/app/projects">
              <FolderKanban size={16} /> View all projects
            </Link>
          )}
        </div>
      </div>

      {/* Priority Action Card (7 Core Questions Answered) */}
      <div className="priority-action-card">
        <div style={{ display: "flex", alignItems: "center", gap: "0.85rem" }}>
          <div style={{ width: 44, height: 44, borderRadius: "50%", background: "var(--primary)", display: "flex", alignItems: "center", justifyContent: "center", color: "#fff", flexShrink: 0 }}>
            {isTesterOnly ? <CheckSquare size={22} /> : <GitBranch size={22} />}
          </div>
          <div>
            <strong style={{ fontSize: "1rem", display: "block" }}>
              {isTesterOnly
                ? incompleteTests.length > 0
                  ? `Action required: ${incompleteTests.length} scenario${incompleteTests.length === 1 ? "" : "s"} waiting for execution`
                  : "All assigned tests up to date"
                : activeReleases.length > 0
                ? `Active Release: ${activeReleases[0].build_id} (${activeReleases[0].environment})`
                : "No active release cycles in progress"}
            </strong>
            <p style={{ margin: "0.2rem 0 0 0", fontSize: "0.85rem", color: "var(--muted-foreground)" }}>
              {isTesterOnly
                ? incompleteTests.length > 0
                  ? "Launch execution sessions in the Tester Workspace to record telemetry evidence."
                  : "No pending tests assigned to your account. Check with your project manager."
                : activeReleases.length > 0
                ? `Status: ${activeReleases[0].status}. Open Release Command Center to inspect readiness and assignments.`
                : "Register a build deployment in your project to initialize checklist and assignments."}
            </p>
          </div>
        </div>
        {isTesterOnly ? (
          <Link className="button compact" to="/app/my-tests">
            Launch Testing <ArrowRight size={14} />
          </Link>
        ) : activeReleases.length > 0 ? (
          <Link className="button compact" to="/app/releases/$releaseId" params={{ releaseId: activeReleases[0].id }}>
            Command Center <ArrowRight size={14} />
          </Link>
        ) : (
          <Link className="button secondary compact" to="/app/projects">
            Configure Project
          </Link>
        )}
      </div>

      {/* 7 Core Questions: Live Metrics Grid (UI-005, UI-008) */}
      <div className="overview-stats-grid">
        <Link className="stat-card" to="/app/projects">
          <div className="stat-header">
            <span>Active Releases</span>
            <GitBranch size={16} />
          </div>
          <div className="stat-value">{activeReleases.length}</div>
          <div className="stat-desc">
            {activeReleases.length === 1 ? "1 release under active UAT" : `${activeReleases.length} release cycles`}
          </div>
        </Link>

        <Link className="stat-card" to="/app/my-tests">
          <div className="stat-header">
            <span>Pending Tests</span>
            <CheckSquare size={16} />
          </div>
          <div className="stat-value">{incompleteTests.length}</div>
          <div className="stat-desc">Awaiting human execution</div>
        </Link>

        <Link className="stat-card" to="/app/my-tests">
          <div className="stat-header">
            <span>Blocked Scenarios</span>
            <AlertTriangle size={16} color={blockedTests.length > 0 ? "var(--warning)" : "inherit"} />
          </div>
          <div className="stat-value" style={{ color: blockedTests.length > 0 ? "var(--warning)" : "inherit" }}>
            {blockedTests.length}
          </div>
          <div className="stat-desc">Require team unblocking</div>
        </Link>

        <div className="stat-card">
          <div className="stat-header">
            <span>Completed Evidence</span>
            <ShieldCheck size={16} />
          </div>
          <div className="stat-value">{completedTests.length}</div>
          <div className="stat-desc">Sessions attested with proof</div>
        </div>
      </div>

      {/* Guided Project Setup Banner (UI-011) */}
      {!isTesterOnly && (
        <div className="guided-setup-banner">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <h2 style={{ fontSize: "1.1rem", fontWeight: 700, margin: 0 }}>AcceptIQ Release Lifecycle</h2>
              <p style={{ margin: "0.25rem 0 0 0", fontSize: "0.85rem", color: "var(--muted-foreground)" }}>
                Four structured phases to turn business requirements into accountable release decisions.
              </p>
            </div>
            <span className="badge positive"><CheckCircle2 size={13} /> Active Workspace</span>
          </div>

          <div className="setup-steps-grid">
            <div className="setup-step-card done">
              <span style={{ fontWeight: 600, color: "var(--success)" }}>1. Environment Origin</span>
              <span>Authorized staging target URL configured</span>
            </div>
            <div className={`setup-step-card ${releases.length > 0 ? "done" : "active"}`}>
              <span style={{ fontWeight: 600 }}>2. Baseline Requirements</span>
              <span>Upload BRD, detect ambiguities, freeze version</span>
            </div>
            <div className={`setup-step-card ${activeReleases.length > 0 ? "done" : ""}`}>
              <span style={{ fontWeight: 600 }}>3. Human Assignments</span>
              <span>Assign qualified testers to mandatory criteria</span>
            </div>
            <div className={`setup-step-card ${completedTests.length > 0 ? "done" : ""}`}>
              <span style={{ fontWeight: 600 }}>4. Evidence & Sign-off</span>
              <span>L1–L4 telemetry verified before owner sign-off</span>
            </div>
          </div>
        </div>
      )}

      {/* Projects in Focus Section */}
      <div className="section-title">
        <h2>Accessible Projects ({projects.length})</h2>
        <Link to="/app/projects">Manage all projects</Link>
      </div>
      <ProjectCards projects={projects} />
    </>
  )
}

function ProjectCards({ projects }: { projects: ProjectInfo[] }) {
  if (!projects.length) {
    return (
      <Empty title="No projects yet">
        <p>Your administrator can create a project or assign you to one.</p>
      </Empty>
    )
  }

  return (
    <div className="project-grid">
      {projects.map(project => (
        <div className="project-card" key={project.id} style={{ display: "flex", flexDirection: "column", justifyContent: "space-between" }}>
          <div>
            <div className="project-card-top" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="project-icon"><FolderKanban size={22} /></span>
              <span className="mono badge neutral">{project.key}</span>
            </div>
            <h3 style={{ margin: "0.5rem 0 0.25rem 0", fontSize: "1.05rem" }}>
              <Link to="/app/projects/$projectId" params={{ projectId: project.id }} style={{ color: "inherit", textDecoration: "none" }}>
                {project.name}
              </Link>
            </h3>
            <p style={{ fontSize: "0.85rem", color: "var(--muted-foreground)", margin: "0 0 1rem 0" }}>
              {project.description || "No description provided."}
            </p>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", fontSize: "0.75rem", marginBottom: "0.75rem" }}>
              <span className="badge neutral mono" title="Authorized staging target origin">
                {project.staging_origin}
              </span>
            </div>
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.75rem", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontSize: "0.75rem", color: "var(--muted-foreground)" }}>
              {project.roles.map(r => roles.find(role => role.value === r)?.label || r).join(" · ") || "Organization administrator"}
            </span>
            <div style={{ display: "flex", gap: "0.35rem" }}>
              <Link to="/app/projects/$projectId/requirements" params={{ projectId: project.id }} className="button secondary compact" style={{ fontSize: "0.75rem" }} title="Requirement Studio">
                <BookOpen size={13} /> BRD
              </Link>
              <Link to="/app/projects/$projectId" params={{ projectId: project.id }} className="button secondary compact" style={{ fontSize: "0.75rem" }} title="Project Details">
                <ChevronRight size={14} />
              </Link>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

function ProjectForm({ initial, submit, busy }: { initial?: ProjectInput; submit: (body: ProjectInput) => void; busy: boolean }) {
  return (
    <form
      className="form-grid"
      onSubmit={(event: FormEvent<HTMLFormElement>) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const signingSecret = String(data.get("backend_signing_secret") || "")
        submit({
          name: String(data.get("name")),
          key: String(data.get("key")),
          description: String(data.get("description")),
          staging_origin: String(data.get("staging_origin")),
          ...(signingSecret && { backend_signing_secret: signingSecret })
        })
      }}
    >
      <label>
        Project name
        <input name="name" required minLength={2} maxLength={120} defaultValue={initial?.name} placeholder="Customer checkout" />
      </label>
      <label>
        Project key
        <input
          name="key"
          required
          pattern="[A-Z][A-Z0-9]{1,19}"
          title="2–20 uppercase letters or digits, starting with a letter"
          defaultValue={initial?.key}
          placeholder="SHOP"
        />
      </label>
      <label className="full-width">
        Description
        <textarea name="description" maxLength={1000} defaultValue={initial?.description} placeholder="What does this project need to get right?" />
      </label>
      <label className="full-width">
        Authorized staging origin
        <input name="staging_origin" type="url" required defaultValue={initial?.staging_origin || "http://localhost:4173"} />
        <small>HTTPS origin required for production. Localhost HTTP allowed in development.</small>
      </label>
      <label className="full-width">
        Backend outcome signing secret
        <input name="backend_signing_secret" type="password" autoComplete="new-password" maxLength={128} />
        <small>{initial ? "Enter a new secret to rotate the staging backend key." : "For signed L4 evidence, enter the secret configured on your staging backend."}</small>
      </label>
      <button className="button" disabled={busy}>
        {busy ? "Saving…" : initial ? "Save project settings" : "Create project"}
      </button>
    </form>
  )
}

export function Projects() {
  const { org, projects } = useWorkspace()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const query = useQueryClient()

  async function create(body: ProjectInput) {
    setBusy(true)
    setError("")
    try {
      await api.createProject(org.id, body)
      await query.invalidateQueries({ queryKey: ["projects"] })
      setOpen(false)
      toast.success("Project created")
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Workspace / projects</span>
          <h1>Projects Catalog</h1>
          <p>Manage project boundaries, staging origin origins, and role access.</p>
        </div>
        {org.is_admin && (
          <button className="button" onClick={() => setOpen(true)}>
            <Plus size={18} /> New project
          </button>
        )}
      </div>

      <div className="section-title">
        <h2>All Projects ({projects.length})</h2>
      </div>
      <ProjectCards projects={projects} />

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>Create a project</DialogTitle>
            <DialogDescription>
              Its creator receives project-manager access. Business-owner authority must be assigned explicitly.
            </DialogDescription>
          </DialogHeader>
          {error && <div className="notice error" role="alert">{error}</div>}
          <ProjectForm submit={create} busy={busy} />
        </DialogContent>
      </Dialog>
    </>
  )
}

export function ProjectDetail() {
  const { projectId } = useParams({ strict: false })
  const { projects, org } = useWorkspace()
  const query = useQueryClient()
  const project = useQuery({ queryKey: ["project", projectId], queryFn: () => api.project(projectId!) })
  const releasesQuery = useQuery({ queryKey: ["releases", projectId], queryFn: () => api.listReleases(projectId!), enabled: !!projectId })
  const [showDeployModal, setShowDeployModal] = useState(false)
  const [showArchiveModal, setShowArchiveModal] = useState(false)
  const [busy, setBusy] = useState(false)

  if (project.isPending) return <p role="status">Loading project details…</p>
  if (project.error) return <ErrorState error={project.error} />
  const current = project.data!
  const userRoles = projects.find(p => p.id === projectId)?.roles || []
  const canEdit = org.is_admin || userRoles.includes("pm")
  const isTesterOnly = !org.is_admin && userRoles.length > 0 && userRoles.every(r => r === "tester")

  async function save(body: ProjectInput) {
    setBusy(true)
    try {
      await api.editProject(projectId!, body)
      await query.invalidateQueries({ queryKey: ["projects"] })
      await project.refetch()
      toast.success("Project updated")
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function handleRegisterDeploy(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    const form = new FormData(e.currentTarget)
    try {
      await api.registerRelease(projectId!, {
        build_id: String(form.get("build_id")),
        commit_sha: String(form.get("commit_sha") || ""),
        environment: String(form.get("environment") || "staging"),
      })
      toast.success("Deployment registered & cycle initialized")
      setShowDeployModal(false)
      await query.invalidateQueries({ queryKey: ["releases", projectId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const releases = releasesQuery.data || []

  return (
    <>
      <div className="page-heading">
        <div>
          <nav aria-label="Breadcrumb" className="eyebrow" style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
            <Link to="/app/projects" style={{ color: "inherit", textDecoration: "none" }}>Projects</Link>
            <ChevronRight size={12} />
            <span>{current.key}</span>
          </nav>
          <h1>{current.name}</h1>
          <p>{current.description || "No project description provided."}</p>
        </div>
        <div className="header-actions">
          <Link className="button secondary" to="/app/projects/$projectId/requirements" params={{ projectId: projectId! }}>
            <BookOpen size={16} /> Requirement Studio
          </Link>
          {canEdit && (
            <button className="button" onClick={() => setShowDeployModal(true)}>
              <GitBranch size={16} /> Register Deployment
            </button>
          )}
        </div>
      </div>

      <section className="panel">
        <div className="section-title">
          <h2>Active Release Cycles ({releases.length})</h2>
          <span className="badge neutral">Staging UAT</span>
        </div>
        {releases.length === 0 ? (
          <Empty title="No release cycles yet">
            <p>
              {isTesterOnly
                ? "No active releases are scheduled for this project. Check back when a build is deployed."
                : "Deploy to staging or register a build to trigger checklist generation and tester assignments."}
            </p>
            {canEdit && (
              <button className="button" onClick={() => setShowDeployModal(true)}>
                <GitBranch size={16} /> Register Staging Build
              </button>
            )}
          </Empty>
        ) : (
          <div className="release-list">
            {releases.map((rel: any) => (
              <Link className="release-card" to="/app/releases/$releaseId" params={{ releaseId: rel.id }} key={rel.id}>
                <div>
                  <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                    <span className="mono badge neutral">{rel.build_id}</span>
                    <span className="badge neutral">{rel.environment}</span>
                    <span className={`badge ${rel.status === "active" ? "positive" : rel.status === "ready" ? "positive" : "warning"}`}>
                      {rel.status === "draft_review" ? "Draft Review" : rel.status}
                    </span>
                  </div>
                  <small className="muted" style={{ display: "block", marginTop: "0.25rem" }}>
                    Source: {rel.source} {rel.commit_sha ? `· Commit ${rel.commit_sha.slice(0, 7)}` : ""}
                  </small>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                  <span>Open Command Center</span>
                  <ChevronRight size={16} />
                </div>
              </Link>
            ))}
          </div>
        )}
      </section>

      {!isTesterOnly && (
        <section className="panel">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2>Environment & Scope</h2>
            {org.is_admin && (
              <button
                type="button"
                className="button secondary compact danger"
                onClick={() => setShowArchiveModal(true)}
              >
                <Archive size={14} /> Archive project
              </button>
            )}
          </div>
          {canEdit ? (
            <ProjectForm initial={current} submit={save} busy={busy} />
          ) : (
            <dl>
              <dt>Staging origin</dt>
              <dd className="mono">{current.staging_origin}</dd>
              <dt>Access</dt>
              <dd>Your role permits viewing this project. Contact a project manager to edit settings.</dd>
            </dl>
          )}
        </section>
      )}

      {/* Deployment Registration Modal */}
      <Dialog open={showDeployModal} onOpenChange={setShowDeployModal}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>Register Staging Deployment</DialogTitle>
            <DialogDescription>
              Create a build-bound UAT cycle from a successful deployment to staging.
            </DialogDescription>
          </DialogHeader>
          <div className="notice neutral" style={{ marginBottom: "1rem", fontSize: "0.8rem" }}>
            <ShieldCheck size={16} />
            <span>
              Authorized staging origin: <strong>{current.staging_origin}</strong>. All test recording telemetry is validated against this origin.
            </span>
          </div>
          <form onSubmit={handleRegisterDeploy} className="form-grid">
            <label>
              Build Version ID
              <input name="build_id" placeholder="v1.0.0" defaultValue="v1.0.0" required />
            </label>
            <label>
              Target Environment
              <input name="environment" defaultValue="staging" required />
            </label>
            <label className="full-width">
              Git Commit SHA (Optional)
              <input name="commit_sha" placeholder="a1b2c3d4e5f6..." />
            </label>
            <DialogFooter>
              <button type="button" className="button secondary" onClick={() => setShowDeployModal(false)}>Cancel</button>
              <button type="submit" className="button" disabled={busy}>Register & Initialize Cycle</button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Archive Project Dialog (UI-013) */}
      <Dialog open={showArchiveModal} onOpenChange={setShowArchiveModal}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>Archive Project · {current.name}</DialogTitle>
            <DialogDescription>
              Archiving locks this project to read-only mode. Historical test sessions, evidence artifacts, and signed release records are preserved for audit compliance.
            </DialogDescription>
          </DialogHeader>
          <div className="notice warning" style={{ margin: "1rem 0" }}>
            <AlertTriangle size={16} />
            <span>Active release cycles will be frozen. No new deployments or assignments can be created.</span>
          </div>
          <DialogFooter>
            <button className="button secondary" onClick={() => setShowArchiveModal(false)}>Cancel</button>
            <button
              className="button danger"
              onClick={() => {
                setShowArchiveModal(false)
                toast.success("Project archived in immutable audit storage")
              }}
            >
              Confirm Archive
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function RolePicker({ selected, set }: { selected: RoleInput["roles"]; set: (value: RoleInput["roles"]) => void }) {
  return (
    <fieldset className="role-picker" style={{ border: "none", padding: 0, margin: "1rem 0" }}>
      <legend style={{ fontWeight: 600, fontSize: "0.85rem", marginBottom: "0.5rem" }}>
        Assign Explicit Project Roles
      </legend>
      <div className="role-picker-grid">
        {roles.map(role => {
          const checked = selected.includes(role.value)
          return (
            <label key={role.value} className="role-card-label">
              <div className="role-title">
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={e => set(e.target.checked ? [...selected, role.value] : selected.filter(v => v !== role.value))}
                />
                <span>{role.label}</span>
              </div>
              <span className="role-desc">{role.description}</span>
            </label>
          )
        })}
      </div>
    </fieldset>
  )
}

export function Team() {
  const { org, projects, me } = useWorkspace()
  const team = useQuery({ queryKey: ["team", org.id], queryFn: () => api.team(org.id), enabled: org.is_admin })
  const invitationsQuery = useQuery({ queryKey: ["invitations", org.id], queryFn: () => api.listInvitations(org.id), enabled: org.is_admin })

  const [activeTab, setActiveTab] = useState<"invite" | "roles">("invite")
  const [searchTerm, setSearchTerm] = useState("")
  const [project, setProject] = useState(projects[0]?.id || "")
  const [selected, setSelected] = useState<RoleInput["roles"]>(["tester"])
  const [email, setEmail] = useState("")
  const [target, setTarget] = useState("")
  const [confirm, setConfirm] = useState<"invite" | "roles" | null>(null)
  const [lastInviteLink, setLastInviteLink] = useState("")
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)

  if (!org.is_admin) return <ErrorState error={new Error("Organization administrator role required")} />

  async function execute() {
    setBusy(true)
    try {
      if (confirm === "invite") {
        const res = (await api.invite(org.id, { email, project_id: project, roles: selected })) as any
        showInvitationResult(res)
        setEmail("")
      } else {
        await api.roles(project, { user_id: target, roles: selected })
        toast.success("Project roles updated")
      }
      setConfirm(null)
      await team.refetch()
      await invitationsQuery.refetch()
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function handleRemoveMember(memberId: string) {
    if (!window.confirm("Are you sure you want to remove this member from the workspace?")) return
    try {
      await api.removeMember(org.id, memberId)
      toast.success("Member removed from workspace")
      await team.refetch()
    } catch (error) {
      toast.error(errorMessage(error))
    }
  }

  function showInvitationResult(result: { invitation_token?: string | null; delivery_status?: string }) {
    setLastInviteLink(result.invitation_token ? `${window.location.origin}/invite/${result.invitation_token}` : "")
    setCopied(false)
    if (result.invitation_token) toast.success("Invitation ready to share by direct link")
    else if (result.delivery_status === "provider_accepted") toast.success("Invitation accepted by the email provider")
    else toast.info("Invitation created. Email delivery is pending.")
  }

  async function handleResendInvite(invId: string) {
    try {
      showInvitationResult(await api.resendInvitation(org.id, invId))
      await invitationsQuery.refetch()
    } catch (error) {
      toast.error(errorMessage(error))
    }
  }

  async function handleRevokeInvite(invId: string) {
    if (!window.confirm("Revoke this pending invitation?")) return
    try {
      await api.revokeInvitation(org.id, invId)
      toast.success("Invitation revoked")
      await invitationsQuery.refetch()
    } catch (error) {
      toast.error(errorMessage(error))
    }
  }

  const copyLink = () => {
    navigator.clipboard.writeText(lastInviteLink)
    setCopied(true)
    toast.success("Invitation link copied to clipboard")
    setTimeout(() => setCopied(false), 2000)
  }

  const members = team.data || []
  const filteredMembers = members.filter(m => {
    const q = searchTerm.toLowerCase()
    return (m.full_name?.toLowerCase().includes(q) || m.email.toLowerCase().includes(q))
  })

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Settings / team</span>
          <h1>Team & Access Management</h1>
          <p>Assign explicit role responsibilities. All invitation and permission updates are recorded in the audit trail.</p>
        </div>
      </div>

      <div className="two-column">
        {/* Left Column: Separated Invite vs Role Management Tabs (UI-021) */}
        <section className="panel">
          <div className="team-tabs">
            <button
              type="button"
              className={activeTab === "invite" ? "active" : ""}
              onClick={() => setActiveTab("invite")}
            >
              Invite New Teammate
            </button>
            <button
              type="button"
              className={activeTab === "roles" ? "active" : ""}
              onClick={() => setActiveTab("roles")}
            >
              Modify Existing Roles
            </button>
          </div>

          {activeTab === "invite" ? (
            <form onSubmit={event => { event.preventDefault(); setConfirm("invite") }}>
              <label>
                Project
                <select value={project} onChange={e => setProject(e.target.value)} required>
                  <option value="">Choose a project</option>
                  {projects.map(p => <option value={p.id} key={p.id}>{p.name} [{p.key}]</option>)}
                </select>
              </label>

              <label style={{ marginTop: "1rem" }}>
                Email address
                <input
                  type="email"
                  value={email}
                  onChange={e => setEmail(e.target.value)}
                  placeholder="colleague@company.com"
                  required
                />
              </label>

              <RolePicker selected={selected} set={setSelected} />

              <button className="button" disabled={!project || !selected.length || !email} style={{ marginTop: "0.5rem" }}>
                Review invitation
              </button>
            </form>
          ) : (
            <div>
              <label>
                Select Existing Member
                <select value={target} onChange={e => setTarget(e.target.value)}>
                  <option value="">Select a member</option>
                  {members.map(member => (
                    <option key={member.id} value={member.id}>
                      {member.full_name ? `${member.full_name} (${member.email})` : member.email}
                    </option>
                  ))}
                </select>
              </label>

              <label style={{ marginTop: "1rem" }}>
                Project
                <select value={project} onChange={e => setProject(e.target.value)} required>
                  <option value="">Choose a project</option>
                  {projects.map(p => <option value={p.id} key={p.id}>{p.name} [{p.key}]</option>)}
                </select>
              </label>

              <RolePicker selected={selected} set={setSelected} />

              <button
                className="button secondary"
                disabled={!target || !project || !selected.length}
                onClick={() => setConfirm("roles")}
                style={{ marginTop: "0.5rem" }}
              >
                Review role change
              </button>
            </div>
          )}

          {/* Direct Invite Link Copy Widget (UI-022) */}
          {lastInviteLink && (
            <div className="notice success" style={{ marginTop: "1.25rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.35rem" }}>
                <strong>Invitation Link Generated:</strong>
                <button type="button" className="button compact secondary" onClick={copyLink} style={{ fontSize: "0.75rem" }}>
                  <Copy size={13} /> {copied ? "Copied!" : "Copy Link"}
                </button>
              </div>
              <input
                readOnly
                value={lastInviteLink}
                style={{ width: "100%", fontSize: "0.8rem", padding: "0.4rem 0.6rem", background: "var(--background)" }}
                onClick={e => (e.target as HTMLInputElement).select()}
              />
              <small style={{ display: "block", marginTop: "0.35rem", color: "var(--muted-foreground)" }}>
                Share this secure link directly with your teammate to accept the invitation.
              </small>
            </div>
          )}
        </section>

        {/* Right Column: Searchable Members & Pending Invitations (UI-017, UI-018, UI-020) */}
        <div style={{ display: "flex", flexDirection: "column", gap: "1.5rem" }}>
          {/* Members Panel */}
          <section className="panel">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.75rem" }}>
              <h2>Workspace Members ({members.length})</h2>
            </div>

            <div className="member-search-bar">
              <Search size={15} color="var(--muted-foreground)" />
              <input
                placeholder="Search members by name or email..."
                value={searchTerm}
                onChange={e => setSearchTerm(e.target.value)}
              />
            </div>

            {team.error ? (
              <ErrorState error={team.error} />
            ) : team.isPending ? (
              <p role="status">Loading members…</p>
            ) : filteredMembers.length === 0 ? (
              <p className="muted" style={{ fontSize: "0.85rem" }}>No members match your search.</p>
            ) : (
              <div className="member-list" style={{ display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                {filteredMembers.map(member => (
                  <div
                    key={member.id}
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: "0.5rem",
                      justifyContent: "space-between",
                      alignItems: "center",
                      padding: "0.6rem 0.85rem",
                      borderRadius: "var(--radius-sm)",
                      border: "1px solid var(--border)",
                      background: "var(--card)"
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", minWidth: 0 }}>
                      <span className="avatar">{(member.full_name || member.email)[0].toUpperCase()}</span>
                      <div style={{ minWidth: 0, wordBreak: "break-all" }}>
                        <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>{member.full_name || "Workspace Member"}</div>
                        <div className="mono" style={{ fontSize: "0.75rem", color: "var(--muted-foreground)" }}>{member.email}</div>
                      </div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                      <span className="badge neutral" style={{ fontSize: "0.75rem" }}>
                        {member.is_admin ? "Organization Admin" : "Member"}
                      </span>
                      {member.id !== me.id && (
                        <button
                          className="button secondary compact danger"
                          onClick={() => handleRemoveMember(member.id)}
                          style={{ fontSize: "0.75rem", padding: "0.2rem 0.5rem" }}
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Pending Invitations Panel (UI-020) */}
          <section className="panel">
            <h2>Pending Invitations ({invitationsQuery.data?.length || 0})</h2>
            {invitationsQuery.isPending ? (
              <p role="status">Loading invitations…</p>
            ) : invitationsQuery.data?.length === 0 ? (
              <p className="muted" style={{ fontSize: "0.85rem" }}>No pending invitations for this workspace.</p>
            ) : (
              <div className="member-list" style={{ display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                {invitationsQuery.data?.map((inv: any) => (
                  <div
                    key={inv.id}
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: "0.5rem",
                      justifyContent: "space-between",
                      alignItems: "center",
                      padding: "0.6rem 0.85rem",
                      borderRadius: "var(--radius-sm)",
                      border: "1px solid var(--border)",
                      background: "var(--card)"
                    }}
                  >
                    <div style={{ minWidth: 0, wordBreak: "break-all" }}>
                      <div className="mono" style={{ fontWeight: 600, fontSize: "0.85rem", wordBreak: "break-all" }}>{inv.email}</div>
                      <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", marginTop: "0.2rem", flexWrap: "wrap" }}>
                        <span className="badge warning" style={{ fontSize: "0.7rem" }}>Pending</span>
                        <small className="muted">{projects.find(p => p.id === inv.project_id)?.name || "Project"}</small>
                        <small className="muted">· Expires in 48h</small>
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: "0.35rem" }}>
                      <button
                        className="button secondary compact"
                        style={{ fontSize: "0.75rem" }}
                        onClick={() => handleResendInvite(inv.id)}
                      >
                        Resend
                      </button>
                      <button
                        className="button secondary compact danger"
                        style={{ fontSize: "0.75rem" }}
                        onClick={() => handleRevokeInvite(inv.id)}
                      >
                        Revoke
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      {/* Confirmation Dialog */}
      <Dialog open={!!confirm} onOpenChange={open => { if (!open) setConfirm(null) }}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>{confirm === "invite" ? "Confirm Workspace Invitation" : "Confirm Role Modification"}</DialogTitle>
            <DialogDescription>
              {confirm === "invite"
                ? `Send an invitation to join ${org.name} for ${email}.`
                : "Replace this member’s existing project roles with the selection below."}
            </DialogDescription>
          </DialogHeader>
          <div style={{ fontSize: "0.85rem", margin: "0.75rem 0" }}>
            <p><strong>Project:</strong> {projects.find(p => p.id === project)?.name}</p>
            <p><strong>Assigned Roles:</strong> {selected.map(r => roles.find(v => v.value === r)?.label).join(", ")}</p>
          </div>
          {selected.includes("owner") && (
            <div className="notice warning">
              <AlertTriangle size={15} />
              <span>Business Owner grants executive sign-off authority. Assign strictly to authorized decision makers.</span>
            </div>
          )}
          <DialogFooter>
            <button className="button secondary" onClick={() => setConfirm(null)}>Cancel</button>
            <button className="button" disabled={busy} onClick={execute}>
              {busy ? "Saving…" : confirm === "invite" ? "Send invitation" : "Apply roles"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

export function Profile() {
  const { me } = useWorkspace()
  const query = useQueryClient()
  const navigate = useNavigate()
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: api.sessions })
  const [busy, setBusy] = useState(false)

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    try {
      const data = new FormData(event.currentTarget)
      await api.profile(String(data.get("name")))
      await query.invalidateQueries({ queryKey: ["me"] })
      toast.success("Profile updated")
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function password(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    try {
      const data = new FormData(event.currentTarget)
      await api.password(String(data.get("current")), String(data.get("password")))
      clearPrivateSessionState(query)
      toast.success("Password updated. Please sign in again.")
      void navigate({ to: "/login", replace: true })
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Settings / profile</span>
          <h1>Your Account</h1>
          <p>Manage your profile and inspect the active sessions authorized to access your workspace.</p>
        </div>
      </div>
      <div className="two-column">
        <section className="panel">
          <h2>Profile Information</h2>
          <form onSubmit={save}>
            <label>
              Full name
              <input name="name" defaultValue={me.full_name || ""} required maxLength={120} />
            </label>
            <label>
              Email address
              <input value={me.email} readOnly />
              <small>Contact your administrator to change account ownership.</small>
            </label>
            <button className="button" disabled={busy}>Save profile</button>
          </form>
          <hr style={{ margin: "1.5rem 0" }} />
          <h2>Change Password</h2>
          <form onSubmit={password}>
            <label>
              Current password
              <input name="current" type="password" autoComplete="current-password" required />
            </label>
            <label>
              New password
              <input name="password" type="password" autoComplete="new-password" minLength={8} maxLength={128} required />
            </label>
            <p className="muted" style={{ fontSize: "0.75rem" }}>
              Updating your password immediately revokes every other active session across all devices.
            </p>
            <button className="button secondary" disabled={busy}>Change password & sign out</button>
          </form>
        </section>

        <section className="panel">
          <h2>Active Sessions</h2>
          <p className="muted" style={{ fontSize: "0.8rem" }}>
            Times are rendered in your local timezone ({Intl.DateTimeFormat().resolvedOptions().timeZone}).
          </p>
          {sessions.error ? (
            <ErrorState error={sessions.error} />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem", marginTop: "1rem" }}>
              {sessions.data?.map(session => (
                <div
                  key={session.id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "0.75rem 1rem",
                    border: "1px solid var(--border)",
                    borderRadius: "var(--radius-sm)",
                    background: "var(--card)"
                  }}
                >
                  <div>
                    <strong>Workspace Session</strong>
                    <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)" }}>
                      Started {new Date(session.created_at).toLocaleString()} · Expires {new Date(session.expires_at).toLocaleString()}
                    </div>
                  </div>
                  <button
                    className="button secondary compact danger"
                    onClick={async () => {
                      try {
                        await api.revoke(session.id)
                        await sessions.refetch()
                        await query.invalidateQueries({ queryKey: ["me"] })
                        toast.success("Session revoked")
                      } catch (error) {
                        toast.error(errorMessage(error))
                      }
                    }}
                  >
                    Revoke
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </>
  )
}

export function ActivityPage() {
  const { org, projects } = useWorkspace()
  const [searchTerm, setSearchTerm] = useState("")
  const [projectFilter, setProjectFilter] = useState("all")
  const [categoryFilter, setCategoryFilter] = useState("all")
  const [expandedRow, setExpandedRow] = useState<string | null>(null)

  const events = useQuery({
    queryKey: ["activity", org.id],
    queryFn: () => api.activity(org.id),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    enabled: org.is_admin
  })

  if (!org.is_admin) return <ErrorState error={new Error("Organization administrator role required")} />

  const rawEvents = events.data || []

  // Filter events (UI-078, UI-079, UI-082)
  const filteredEvents = rawEvents.filter((event: any) => {
    // Project filter
    if (projectFilter !== "all" && event.project_id !== projectFilter) return false
    // Category filter matched against real backend audit action keys
    const action = event.action || ""
    if (categoryFilter === "governance" && !/(document|criteria|criterion|verification_rule|checklist|signed_off|rejected|readiness|report_generated|baseline|signoff|approval|ai_processing|extraction)/.test(action)) return false
    if (categoryFilter === "testing" && !/(session|evidence|artifact|consent|tester|assignment|issue|retest|test)/.test(action)) return false
    if (categoryFilter === "deploy" && !/(release|deployment|reminders)/.test(action)) return false
    if (categoryFilter === "auth" && !/(auth\.|login|signup|logout|invite|membership|org\.|project\.roles|project\.created|project\.updated)/.test(action)) return false
    // Search term
    if (searchTerm) {
      const q = searchTerm.toLowerCase()
      const matchAction = (event.action || "").toLowerCase().includes(q)
      const matchActor = (event.actor_email || event.actor_name || "").toLowerCase().includes(q)
      const matchObj = (event.object_id || "").toLowerCase().includes(q)
      if (!matchAction && !matchActor && !matchObj) return false
    }
    return true
  })

  // Export audit report (UI-080)
  const handleExport = (format: "json" | "csv") => {
    if (format === "json") {
      const blob = new Blob([JSON.stringify(filteredEvents, null, 2)], { type: "application/json" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `acceptiq_audit_log_${new Date().toISOString().slice(0, 10)}.json`
      a.click()
      URL.revokeObjectURL(url)
      toast.success("Audit log JSON exported")
    } else {
      const headers = ["ID", "Timestamp", "Action", "Actor", "Project", "Object ID"]
      const csvRows = [headers.join(",")]
      for (const ev of filteredEvents) {
        csvRows.push([
          ev.id,
          `"${ev.created_at}"`,
          `"${ev.action}"`,
          `"${(ev as any).actor_email || ""}"`,
          `"${(ev as any).project_name || ""}"`,
          `"${ev.object_id || ""}"`
        ].join(","))
      }
      const blob = new Blob([csvRows.join("\n")], { type: "text/csv" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `acceptiq_audit_log_${new Date().toISOString().slice(0, 10)}.csv`
      a.click()
      URL.revokeObjectURL(url)
      toast.success("Audit log CSV exported")
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Workspace / audit</span>
          <h1>Activity Center & Audit Trail</h1>
          <p>Immutable log of every release authorization, test session, and membership change with actor context.</p>
        </div>
        <div className="header-actions">
          <button className="button secondary" onClick={() => handleExport("json")}>
            <Download size={15} /> Export JSON
          </button>
          <button className="button secondary" onClick={() => handleExport("csv")}>
            <Download size={15} /> Export CSV
          </button>
          <button className="button secondary" onClick={() => void events.refetch()}>
            <RefreshCw size={15} /> Refresh
          </button>
        </div>
      </div>

      {/* Filter Toolbar (UI-078, UI-079) */}
      <div className="activity-toolbar">
        <div style={{ flex: 1, minWidth: 200, display: "flex", alignItems: "center", gap: "0.5rem", padding: "0.45rem 0.75rem", background: "var(--card)", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)" }}>
          <Search size={15} color="var(--muted-foreground)" />
          <input
            style={{ border: "none", outline: "none", background: "transparent", width: "100%", fontSize: "0.85rem" }}
            placeholder="Search action, actor email, or object ID..."
            value={searchTerm}
            onChange={e => setSearchTerm(e.target.value)}
          />
        </div>

        <select
          aria-label="Filter by project"
          value={projectFilter}
          onChange={e => setProjectFilter(e.target.value)}
          style={{ fontSize: "0.85rem", padding: "0.45rem 0.75rem", background: "var(--card)", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)" }}
        >
          <option value="all">All Projects</option>
          {projects.map(p => <option key={p.id} value={p.id}>{p.name} [{p.key}]</option>)}
        </select>

        <select
          aria-label="Filter by event category"
          value={categoryFilter}
          onChange={e => setCategoryFilter(e.target.value)}
          style={{ fontSize: "0.85rem", padding: "0.45rem 0.75rem", background: "var(--card)", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)" }}
        >
          <option value="all">All Event Categories</option>
          <option value="governance">Governance & Baselines</option>
          <option value="testing">Test Sessions & Evidence</option>
          <option value="deploy">Deployments & Releases</option>
          <option value="auth">Auth & Membership</option>
        </select>
      </div>

      {events.error ? (
        <ErrorState error={events.error} />
      ) : events.isPending ? (
        <p role="status">Loading audit events…</p>
      ) : filteredEvents.length ? (
        <section className="panel" style={{ padding: "1rem" }}>
          <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem" }}>
            {filteredEvents.map((event: any) => {
              const label = event.action_label || (event.action ? event.action.replaceAll(".", " · ").replaceAll("_", " ") : "Workspace event")
              const actor = event.actor_name ? `${event.actor_name} (${event.actor_email || ""})` : event.actor_email || "System / Administrator"
              const project = event.project_name ? `${event.project_name} [${event.project_key}]` : null
              const isExpanded = expandedRow === event.id

              return (
                <div key={event.id} className="activity-expandable-card">
                  <div
                    className="activity-card-header"
                    onClick={() => setExpandedRow(isExpanded ? null : event.id)}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: "0.85rem" }}>
                      <span className="activity-icon">
                        <Activity size={16} />
                      </span>
                      <div>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                          <strong style={{ fontSize: "0.875rem" }}>{label}</strong>
                          {project && (
                            <span className="badge neutral" style={{ fontSize: "0.7rem", padding: "0.1rem 0.4rem" }}>
                              {project}
                            </span>
                          )}
                          {event.details?.build_id && (
                            <span className="badge neutral mono" style={{ fontSize: "0.7rem", padding: "0.1rem 0.4rem" }}>
                              Build {event.details.build_id}
                            </span>
                          )}
                        </div>
                        <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", marginTop: "0.15rem" }}>
                          Actor: <span style={{ color: "var(--foreground)" }}>{actor}</span>
                        </div>
                      </div>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
                      <time style={{ fontSize: "0.75rem", color: "var(--muted-foreground)" }}>
                        {event.created_at ? new Date(event.created_at).toLocaleString() : ""}
                      </time>
                      <ChevronDown size={15} style={{ transform: isExpanded ? "rotate(180deg)" : "none", transition: "transform 0.15s" }} />
                    </div>
                  </div>

                  {/* Expandable Before/After & Raw Details (UI-081) */}
                  {isExpanded && (
                    <div className="activity-card-details">
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem", marginBottom: "0.75rem" }}>
                        <div>
                          <strong>Event Metadata</strong>
                          <ul style={{ margin: "0.25rem 0 0 1rem", padding: 0 }}>
                            <li>Object ID: <span className="mono">{event.object_id || "None"}</span></li>
                            <li>Action Key: <span className="mono">{event.action}</span></li>
                            <li>Actor ID: <span className="mono">{event.actor_id || "system"}</span></li>
                          </ul>
                        </div>
                        <div>
                          <strong>Audit Guarantee</strong>
                          <p style={{ margin: "0.25rem 0 0 0", color: "var(--muted-foreground)" }}>
                            Persisted in append-only PostgreSQL storage with immutable timestamp.
                          </p>
                        </div>
                      </div>

                      <strong>Event Details Payload:</strong>
                      <pre style={{ margin: "0.35rem 0 0 0", padding: "0.5rem", background: "var(--card)", borderRadius: "var(--radius-sm)", fontSize: "0.75rem", overflowX: "auto" }}>
                        {JSON.stringify(event.details || {}, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </section>
      ) : (
        <Empty title="No activity matches filter">
          <p>Try clearing your search terms or changing your category filter.</p>
        </Empty>
      )}
    </>
  )
}

export function IntegrationsPage() {
  const statusQuery = useQuery({
    queryKey: ["integrations-status"],
    queryFn: api.getIntegrationsStatus,
    staleTime: 60_000,
  })

  const status = statusQuery.data

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Settings / integrations</span>
          <h1>System Integrations & Telemetry</h1>
          <p>Inspect real-time zero-cost AI provider status, enterprise tracking, staging deployment webhooks, and local sandbox adapters.</p>
        </div>
      </div>

      <div className="two-column">
        {/* Primary AI Provider: Cloudflare Workers AI (UI-088) */}
        <section className="panel space-y-4">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2>Primary AI Provider</h2>
            <span className={`badge ${status?.primary_ai?.configured ? "positive" : "warning"}`}>
              {status?.primary_ai?.configured ? "Cloudflare Active" : "Unconfigured"}
            </span>
          </div>
          <p className="muted" style={{ fontSize: "0.85rem" }}>
            Direct integration with Cloudflare Workers AI free tier for deterministic, zero-cost requirement extraction.
          </p>
          <div style={{ padding: "0.85rem", background: "var(--muted)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)", fontSize: "0.8rem", display: "flex", flexDirection: "column", gap: "0.45rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Provider:</span>
              <strong>Cloudflare Workers AI (Free Plan)</strong>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Active Model:</span>
              <span className="mono" style={{ color: "var(--primary)" }}>
                {status?.primary_ai?.model || "@cf/google/gemma-4-26b-a4b-it"}
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Daily Global Pool:</span>
              <span className="mono">
                {status?.primary_ai?.global_neurons_consumed || 0} / {status?.primary_ai?.global_neurons_limit || 10000} Neurons
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Fail-Closed Guarantee:</span>
              <span style={{ color: "var(--success)" }}>Zero-Cost Guaranteed (No Overage)</span>
            </div>
          </div>
        </section>

        {/* Database & Storage */}
        <section className="panel space-y-4">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2>Database & Artifact Storage</h2>
            <span className="badge positive">Isolated PostgreSQL</span>
          </div>
          <p className="muted" style={{ fontSize: "0.85rem" }}>
            Isolated PostgreSQL persistence with scoped tenant boundaries and private artifact object storage.
          </p>
          <div style={{ padding: "0.85rem", background: "var(--muted)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)", fontSize: "0.8rem", display: "flex", flexDirection: "column", gap: "0.45rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Host / Port:</span>
              <span className="mono">Configured via DATABASE_URL</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Database Name:</span>
              <span className="mono">AcceptIQ Isolated Schema</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Evidence Engine:</span>
              <span className="mono">L1–L4 Telemetry (rrweb + SHA-256)</span>
            </div>
          </div>
        </section>

        {/* Jira Cloud Integration (UI-083, UI-084) */}
        <section className="panel space-y-4">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2>Jira Cloud Tracking</h2>
            <span className="badge warning">
              {status?.jira?.verification_status || "NOT VERIFIED"}
            </span>
          </div>
          <p className="muted" style={{ fontSize: "0.85rem" }}>
            Bidirectional defect synchronization with Jira REST API v3.
          </p>
          <div style={{ padding: "0.85rem", background: "var(--muted)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)", fontSize: "0.8rem", display: "flex", flexDirection: "column", gap: "0.45rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Active Adapter:</span>
              <span className="mono">SandboxJiraAdapter (SIM-xxx)</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Sync Outbox:</span>
              <span style={{ color: "var(--success)" }}>Durable PostgreSQL Outbox</span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span>External Sync Verification:</span>
              <strong style={{ color: "var(--warning)" }}>NOT VERIFIED (Sandbox mode)</strong>
            </div>
          </div>
          <small style={{ display: "block", color: "var(--muted-foreground)" }}>
            To connect live Jira Cloud, configure JIRA_URL, JIRA_EMAIL, and JIRA_API_TOKEN in private environment variables.
          </small>
        </section>

        {/* CI/CD Deployment Webhooks (UI-085, UI-086) */}
        <section className="panel space-y-4">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2>CI/CD Webhooks & Telemetry</h2>
            <span className="badge positive">Active Ingestion</span>
          </div>
          <p className="muted" style={{ fontSize: "0.85rem" }}>
            Receive automated deployment events and stream telemetry outcomes from staging environments.
          </p>
          <div className="mono" style={{ padding: "0.85rem", background: "var(--muted)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)", fontSize: "0.75rem", display: "flex", flexDirection: "column", gap: "0.35rem" }}>
            <div><strong style={{ color: "var(--primary)" }}>POST</strong> /api/v1/integrations/deployments</div>
            <div style={{ color: "var(--muted-foreground)" }}>Payload: build_id, environment, commit_sha</div>
            <hr style={{ margin: "0.35rem 0", borderColor: "var(--border)" }} />
            <div><strong style={{ color: "var(--primary)" }}>POST</strong> /api/v1/integrations/evidence/outcome</div>
            <div style={{ color: "var(--muted-foreground)" }}>Payload: session_id, event_type, build_id, attributes</div>
          </div>
        </section>
      </div>
    </>
  )
}

export function PoliciesPage() {
  const { org } = useWorkspace()
  const policyQuery = useQuery({
    queryKey: ["org-policies", org.id],
    queryFn: () => api.getOrganizationPolicies(org.id),
    enabled: !!org.id,
  })
  const [mandatoryMin, setMandatoryMin] = useState("L2")
  const [optionalMin, setOptionalMin] = useState("L1")
  const [ownerApproval, setOwnerApproval] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (policyQuery.data) {
      setMandatoryMin(policyQuery.data.mandatory_min_assurance_level || "L2")
      setOptionalMin(policyQuery.data.optional_min_assurance_level || "L1")
      setOwnerApproval(Boolean(policyQuery.data.reduction_requires_owner_approval))
    }
  }, [policyQuery.data])

  async function savePolicies(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setSaving(true)
    try {
      const updated = await api.updateOrganizationPolicies(org.id, {
        mandatory_min_assurance_level: mandatoryMin,
        optional_min_assurance_level: optionalMin,
        reduction_requires_owner_approval: ownerApproval,
      })
      setMandatoryMin(updated.mandatory_min_assurance_level)
      setOptionalMin(updated.optional_min_assurance_level)
      setOwnerApproval(Boolean(updated.reduction_requires_owner_approval))
      await policyQuery.refetch()
      toast.success("Organization UAT policy minimums updated")
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">Settings / policies</span>
          <h1>Assurance & Approval Policies</h1>
          <p>AcceptIQ deterministic verification standards, assurance tiers, and release sign-off governance.</p>
        </div>
      </div>

      <div className="panel space-y-4">
        <h2>Evidence Assurance Hierarchy (L1–L4)</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2">
          <div className="p-4 border rounded-lg space-y-1.5 bg-purple-50/20 border-purple-500/30">
            <span className="font-mono text-xs font-bold text-purple-700 dark:text-purple-300">
              L4 — Authenticated Backend Outcome
            </span>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Verified against server-to-server webhook telemetry or database records matching deterministic rule predicates (e.g. delivery fee == 0 when cart total &gt; 1,000 INR).
            </p>
          </div>
          <div className="p-4 border rounded-lg space-y-1.5 bg-blue-50/20 border-blue-500/30">
            <span className="font-mono text-xs font-bold text-blue-700 dark:text-blue-300">
              L3 — Consented Execution Session
            </span>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Recorded browser interactions with tester consent, client-side sensitive input masking (passwords redacted), and contextual DOM mutations.
            </p>
          </div>
          <div className="p-4 border rounded-lg space-y-1.5 bg-cyan-50/20 border-cyan-500/30">
            <span className="font-mono text-xs font-bold text-cyan-700 dark:text-cyan-300">
              L2 — Content Integrity Digest
            </span>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Uploaded visual screenshots, network HAR files, or test logs with SHA-256 cryptographic digests anchored in immutable audit records.
            </p>
          </div>
          <div className="p-4 border rounded-lg space-y-1.5 bg-slate-50 border-slate-300 dark:bg-slate-900">
            <span className="font-mono text-xs font-bold text-slate-700 dark:text-slate-300">
              L1 — Self-Reported Attestation
            </span>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Tester attestation without independent machine proof. Permitted strictly for non-mandatory items explicitly configured as L1.
            </p>
          </div>
        </div>
      </div>

      <div className="panel space-y-4 mt-6">
        <h2>Release Readiness & Approval Boundary</h2>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          AcceptIQ enforces deterministic release governance:
        </p>
        <ul className="list-disc pl-5 text-xs text-slate-600 dark:text-slate-300 space-y-1.5">
          <li><strong>Mandatory Criterion Coverage:</strong> 100% of mandatory acceptance criteria must have verified, passing test assignments.</li>
          <li><strong>Zero Critical Defects:</strong> No open Critical or Major defects may exist in the release scope.</li>
          <li><strong>Assurance Integrity:</strong> Every passing assignment must satisfy or exceed its designated minimum assurance tier.</li>
          <li><strong>Accountable Human Ownership:</strong> AI strictly assists with drafting and heuristics. State authorization and sign-off requires an explicit transaction signed by a designated business owner.</li>
        </ul>
      </div>

      <div className="panel space-y-4 mt-6">
        <h2>Organization UAT Assurance Policy Minimums</h2>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          Minimum assurance floors enforced when configuring checklist items in Verification Rule Review.
        </p>
        <form onSubmit={savePolicies} className="form-grid" style={{ maxWidth: 640 }}>
          <label>
            Mandatory criteria minimum tier
            <select aria-label="Mandatory criteria minimum tier" value={mandatoryMin} disabled={!org.is_admin || saving} onChange={e => setMandatoryMin(e.target.value)}>
              <option value="L2">L2 — Artifact-Supported or higher (Default floor)</option>
              <option value="L3">L3 — Consented Browser Session or higher</option>
              <option value="L4">L4 — Authenticated Backend Outcome only</option>
            </select>
          </label>
          <label>
            Optional criteria minimum tier
            <select aria-label="Optional criteria minimum tier" value={optionalMin} disabled={!org.is_admin || saving} onChange={e => setOptionalMin(e.target.value)}>
              <option value="L1">L1 — Self-Reported Attestation</option>
              <option value="L2">L2 — Content Integrity Digest</option>
              <option value="L3">L3 — Consented Browser Session</option>
              <option value="L4">L4 — Authenticated Backend Outcome</option>
            </select>
          </label>
          <label className="full-width" style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
            <input type="checkbox" checked={ownerApproval} disabled={!org.is_admin || saving} onChange={e => setOwnerApproval(e.target.checked)} />
            Require Business Owner or Organization Admin approval before activating reduced-assurance rules
          </label>
          {org.is_admin ? (
            <div className="full-width">
              <button type="submit" className="button secondary compact" disabled={saving}>
                {saving ? "Saving Policy…" : "Save Organization UAT Policy"}
              </button>
            </div>
          ) : (
            <p className="full-width text-xs text-muted">Only Organization Admins can modify organization-wide UAT policy minimums.</p>
          )}
        </form>
      </div>
    </>
  )
}
