import { Suspense, lazy, type ComponentType } from "react"
import { createRootRoute, createRoute, createRouter, Outlet } from "@tanstack/react-router"
import { Home, InformationPage } from "./features/public"
import { ActivityPage, IntegrationsPage, Overview, PoliciesPage, Profile, ProjectDetail, Projects, Team, WorkspaceShell } from "./features/workspace"

function RouteFallback() {
  return (
    <div style={{ padding: "24px", fontSize: "13px", color: "var(--muted-foreground)" }}>
      Loading workspace view…
    </div>
  )
}

function withSuspense<P extends object>(Component: ComponentType<P>) {
  return function SuspendedRoute(props: P) {
    return (
      <Suspense fallback={<RouteFallback />}>
        <Component {...props} />
      </Suspense>
    )
  }
}

const AuthPage = withSuspense(lazy(() => import("./features/auth").then((m) => ({ default: m.AuthPage }))))
const RequirementStudio = withSuspense(lazy(() => import("./features/requirements").then((m) => ({ default: m.RequirementStudio }))))
const ReleaseCommandCenter = withSuspense(lazy(() => import("./features/releases").then((m) => ({ default: m.ReleaseCommandCenter }))))
const TesterWorkspace = withSuspense(lazy(() => import("./features/releases").then((m) => ({ default: m.TesterWorkspace }))))
const EvidenceInspector = withSuspense(lazy(() => import("./features/evidence").then((m) => ({ default: m.EvidenceInspector }))))
const JiraIssueCenter = withSuspense(lazy(() => import("./features/issues").then((m) => ({ default: m.JiraIssueCenter }))))
const SignOffCenter = withSuspense(lazy(() => import("./features/signoff").then((m) => ({ default: m.SignOffCenter }))))

const root = createRootRoute({ component: () => <><a className="skip-link" href="#main">Skip to content</a><Outlet/></>, notFoundComponent: () => <InformationPage path="/not-found"/> })
const home = createRoute({ getParentRoute: () => root, path: "/", component: Home })
const info = ["product", "how-it-works", "security", "docs", "privacy", "terms", "contact", "get-started", "demo", "forbidden"].map(path => createRoute({ getParentRoute: () => root, path: `/${path}`, component: () => <InformationPage path={`/${path}`}/> }))
const login = createRoute({ getParentRoute: () => root, path: "/login", component: () => <AuthPage mode="login"/> })
const signup = createRoute({ getParentRoute: () => root, path: "/signup", component: () => <AuthPage mode="signup"/> })
const recovery = createRoute({ getParentRoute: () => root, path: "/forgot-password", component: () => <AuthPage mode="recovery"/> })
const reset = createRoute({ getParentRoute: () => root, path: "/reset-password", component: () => <AuthPage mode="reset"/> })
const invite = createRoute({ getParentRoute: () => root, path: "/invite/$token", component: () => <AuthPage mode="invite"/> })
const app = createRoute({ getParentRoute: () => root, path: "/app", component: WorkspaceShell })
const overview = createRoute({ getParentRoute: () => app, path: "/", component: Overview })
const projects = createRoute({ getParentRoute: () => app, path: "/projects", component: Projects })
const project = createRoute({ getParentRoute: () => app, path: "/projects/$projectId", component: ProjectDetail })
const projectRequirements = createRoute({ getParentRoute: () => app, path: "/projects/$projectId/requirements", component: RequirementStudio })
const releaseCommand = createRoute({ getParentRoute: () => app, path: "/releases/$releaseId", component: ReleaseCommandCenter })
const releaseIssues = createRoute({ getParentRoute: () => app, path: "/releases/$releaseId/issues", component: JiraIssueCenter })
const releaseSignoff = createRoute({ getParentRoute: () => app, path: "/releases/$releaseId/sign-off", component: SignOffCenter })
const myTests = createRoute({ getParentRoute: () => app, path: "/my-tests", component: TesterWorkspace })
const testerWorkspace = createRoute({ getParentRoute: () => app, path: "/tester-workspace", component: TesterWorkspace })
const testerWorkspaceDetail = createRoute({ getParentRoute: () => app, path: "/tester-workspace/$assignmentId", component: TesterWorkspace })
const evidenceSession = createRoute({ getParentRoute: () => app, path: "/evidence/$sessionId", component: EvidenceInspector })
const team = createRoute({ getParentRoute: () => app, path: "/settings/team", component: Team })
const integrations = createRoute({ getParentRoute: () => app, path: "/settings/integrations", component: IntegrationsPage })
const policies = createRoute({ getParentRoute: () => app, path: "/settings/policies", component: PoliciesPage })
const profile = createRoute({ getParentRoute: () => app, path: "/settings/profile", component: Profile })
const activity = createRoute({ getParentRoute: () => app, path: "/activity", component: ActivityPage })
export const router = createRouter({
  defaultPreload: "intent",
  routeTree: root.addChildren([home, ...info, login, signup, recovery, reset, invite, app.addChildren([overview, projects, project, projectRequirements, releaseCommand, releaseIssues, releaseSignoff, myTests, testerWorkspace, testerWorkspaceDetail, evidenceSession, team, integrations, policies, profile, activity])]),
})
declare module "@tanstack/react-router" { interface Register { router: typeof router } }
