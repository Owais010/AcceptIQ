import { AxiosError } from "axios"
import { WorkspaceService as W } from "@/client"
import { client } from "@/client/client.gen"
import type { Login, TokenInput, ProjectInput, InviteInput, RoleInput } from "@/client"

client.setConfig({ baseURL: "", withCredentials: true })
client.instance.interceptors.request.use((config) => {
  const csrf = document.cookie.split("; ").find((v) => v.startsWith("acceptiq_csrf="))?.split("=")[1]
  if (csrf) config.headers.set("X-CSRF-Token", csrf)
  return config
})

let unauthorizedHandler: (() => void) | null = null
export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler
}

client.instance.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error instanceof AxiosError && error.response?.status === 401) {
      const reqUrl = String(error.config?.url || "")
      const isAuthFlow = /\/api\/v1\/auth\/(login|signup|recovery|reset|accept-invite|invitation-details|me)/.test(reqUrl)
      if (!isAuthFlow && unauthorizedHandler) {
        unauthorizedHandler()
      }
    }
    return Promise.reject(error)
  }
)

export const api = {
  me: async () => (await W.meApiV1AuthMeGet()).data,
  refreshSession: async () => (await client.instance.post("/api/v1/auth/refresh")).data,
  login: async (body: Login) => (await W.loginApiV1AuthLoginPost({ body })).data,
  signup: async (body: { email: string; password: string; full_name: string; organization_name?: string }) =>
    (await client.instance.post("/api/v1/auth/signup", body)).data,
  logout: async () => (await W.logoutApiV1AuthLogoutPost()).data,
  recovery: async (email: string) => (await W.recoveryApiV1AuthRecoveryPost({ body: { email } })).data,
  reset: async (body: TokenInput) => (await W.resetApiV1AuthResetPost({ body })).data,
  accept: async (body: TokenInput) => (await W.acceptInviteApiV1AuthAcceptInvitePost({ body })).data,
  getInvitationDetails: async (token: string) =>
    (await client.instance.get(`/api/v1/auth/invitation-details?token=${encodeURIComponent(token)}`)).data as {
      email: string
      organization_name: string
      project_name: string
      project_key: string
      roles: string[]
      expires_at: string
    },
  createOrganization: async (body: { name: string }) =>
    (await client.instance.post("/api/v1/organizations", body)).data,
  removeMember: async (orgId: string, userId: string) =>
    (await client.instance.delete(`/api/v1/organizations/${orgId}/members/${userId}`)).data,
  deleteAccount: async () =>
    (await client.instance.delete("/api/v1/auth/account")).data,
  projects: async (org: string) => (await W.projectsApiV1OrganizationsOrgIdProjectsGet({ path: { org_id: org } })).data,
  project: async (id: string) => (await W.readProjectApiV1ProjectsProjectIdGet({ path: { project_id: id } })).data,
  createProject: async (org: string, body: ProjectInput) => (await W.createProjectApiV1OrganizationsOrgIdProjectsPost({ path: { org_id: org }, body })).data,
  editProject: async (id: string, body: ProjectInput) => (await W.editProjectApiV1ProjectsProjectIdPatch({ path: { project_id: id }, body })).data,
  team: async (org: string) => (await W.teamApiV1OrganizationsOrgIdMembersGet({ path: { org_id: org } })).data,
  invite: async (org: string, body: InviteInput) => (await W.inviteApiV1OrganizationsOrgIdInvitationsPost({ path: { org_id: org }, body })).data,
  roles: async (project: string, body: RoleInput) => (await W.assignRolesApiV1ProjectsProjectIdRolesPut({ path: { project_id: project }, body })).data,
  activity: async (org: string) => (await W.activityApiV1OrganizationsOrgIdActivityGet({ path: { org_id: org } })).data,
  profile: async (full_name: string) => (await W.profileApiV1AuthProfilePatch({ body: { full_name } })).data,
  password: async (current_password: string, password: string) => (await W.changePasswordApiV1AuthChangePasswordPost({ body: { current_password, password } })).data,
  sessions: async () => (await W.sessionsApiV1AuthSessionsGet()).data,
  revoke: async (id: string) => (await W.revokeSessionApiV1AuthSessionsSessionIdDelete({ path: { session_id: id } })).data,
  // Requirements module APIs
  uploadDocument: async (projectId: string, file: File) => {
    const SERVERLESS_DIRECT_THRESHOLD = 4 * 1024 * 1024
    if (file.size > SERVERLESS_DIRECT_THRESHOLD) {
      const signed = (await client.instance.post(`/api/v1/projects/${projectId}/documents/signed-upload`, {
        filename: file.name,
        content_type: file.type || "application/octet-stream",
      })).data
      const putRes = await fetch(signed.upload_url, {
        method: "PUT",
        headers: { "Content-Type": file.type || "application/octet-stream" },
        body: file,
      })
      if (!putRes.ok) {
        throw new Error(`Direct storage upload failed (${putRes.status})`)
      }
      return (await client.instance.post(`/api/v1/projects/${projectId}/documents/complete-upload`, {
        document_id: signed.document_id,
        filename: file.name,
        content_type: file.type || "application/octet-stream",
        storage_path: signed.storage_path,
      })).data
    }
    const formData = new FormData()
    formData.append("file", file)
    return (await client.instance.post(`/api/v1/projects/${projectId}/documents/upload`, formData)).data
  },
  listDocuments: async (projectId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/documents`)).data
  },
  getDocument: async (projectId: string, docId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/documents/${docId}`)).data
  },
  extractCriteria: async (projectId: string, docId: string, mode: string = "heuristic", provider?: string, authorizeAi: boolean = false) => {
    let url = `/api/v1/projects/${projectId}/documents/${docId}/extract?mode=${mode}`
    if (provider) url += `&provider=${encodeURIComponent(provider)}`
    if (authorizeAi) url += `&authorize_external_ai=true`
    const res = await client.instance.post(url)
    return {
      data: res.data,
      provider: res.headers["x-ai-provider"],
      model: res.headers["x-ai-model"],
      mode: res.headers["x-ai-mode"],
      cached: res.headers["x-ai-cached"] === "true",
      neurons: res.headers["x-ai-neurons-consumed"],
        estimatedNeurons: res.headers["x-ai-neurons-estimated"],
      chunks: res.headers["x-ai-chunks-processed"]
    }
  },
  getAiQuota: async (projectId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/ai-quota`)).data
  },
  authorizeAi: async (projectId: string, authorized: boolean = true) => {
    return (await client.instance.post(`/api/v1/projects/${projectId}/authorize-ai`, { authorized })).data
  },
  listCriteria: async (projectId: string, docId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/documents/${docId}/criteria`)).data
  },
  createCriterion: async (projectId: string, docId: string, body: any) => {
    return (await client.instance.post(`/api/v1/projects/${projectId}/documents/${docId}/criteria`, body)).data
  },
  updateCriterion: async (projectId: string, critId: string, body: any) => {
    return (await client.instance.put(`/api/v1/projects/${projectId}/criteria/${critId}`, body)).data
  },
  approveDocument: async (projectId: string, docId: string) => {
    return (await client.instance.post(`/api/v1/projects/${projectId}/documents/${docId}/approve`)).data
  },
  reviseDocument: async (projectId: string, docId: string) => {
    return (await client.instance.post(`/api/v1/projects/${projectId}/documents/${docId}/revisions`)).data
  },
  getCoverage: async (projectId: string, docId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/documents/${docId}/coverage`)).data
  },
  // Releases & UAT Lifecycle APIs
  registerRelease: async (projectId: string, body: any) => {
    return (await client.instance.post(`/api/v1/projects/${projectId}/releases/register`, body)).data
  },
  listReleases: async (projectId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/releases`)).data
  },
  getRelease: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}`)).data
  },
  getReleaseChecklist: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/checklist`)).data
  },
  generateChecklist: async (releaseId: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/checklist/generate`)).data
  },
  publishChecklist: async (releaseId: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/checklist/publish`)).data
  },
  activateChecklistRule: async (releaseId: string, itemId: string, body: any) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/checklist/items/${itemId}/activate-rule`, body)).data
  },
  saveChecklistRule: async (releaseId: string, itemId: string, body: any) => {
    return (await client.instance.put(`/api/v1/releases/${releaseId}/checklist/items/${itemId}/rule`, body)).data
  },
  updateChecklistAssurance: async (releaseId: string, itemId: string, body: any) => {
    return (await client.instance.put(`/api/v1/releases/${releaseId}/checklist/items/${itemId}/assurance`, body)).data
  },
  getOrganizationPolicies: async (orgId: string) => {
    return (await client.instance.get(`/api/v1/organizations/${orgId}/policies`)).data
  },
  updateOrganizationPolicies: async (orgId: string, body: any) => {
    return (await client.instance.put(`/api/v1/organizations/${orgId}/policies`, body)).data
  },
  reviseChecklist: async (releaseId: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/checklist/revisions`)).data
  },
  assignTester: async (releaseId: string, body: any) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/assignments`, body)).data
  },
  listAssignments: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/assignments`)).data
  },
  getMyTests: async (organizationId?: string) => {
    return (await client.instance.get(organizationId ? `/api/v1/my-tests?organization_id=${organizationId}` : `/api/v1/my-tests`)).data
  },
  updateAssignmentStatus: async (assignmentId: string, status: string, notes?: string) => {
    return (await client.instance.put(`/api/v1/assignments/${assignmentId}/status`, { status, notes })).data
  },
  getReleaseMetrics: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/metrics`)).data
  },
  // Evidence & Execution Session APIs
  startSession: async (assignmentId: string) => {
    return (await client.instance.post(`/api/v1/assignments/${assignmentId}/sessions/start`)).data
  },
  getSession: async (sessionId: string) => {
    return (await client.instance.get(`/api/v1/sessions/${sessionId}`)).data
  },
  submitSession: async (sessionId: string) => {
    return (await client.instance.post(`/api/v1/sessions/${sessionId}/submit`)).data
  },
  setConsent: async (sessionId: string, consent: boolean = true) => {
    return (await client.instance.post(`/api/v1/sessions/${sessionId}/consent`, { consent })).data
  },
  listAssignmentSessions: async (assignmentId: string) => {
    return (await client.instance.get(`/api/v1/assignments/${assignmentId}/sessions`)).data
  },
  getAssignmentWorkspace: async (assignmentId: string) => {
    return (await client.instance.get(`/api/v1/assignments/${assignmentId}/workspace`)).data
  },
  blockAssignment: async (assignmentId: string, category: string, description: string) => {
    return (await client.instance.post(`/api/v1/assignments/${assignmentId}/block`, { category, description })).data
  },
  reportAssignmentFailure: async (assignmentId: string, body: { title: string; description: string; severity?: string; repro_steps?: string; actual_behavior?: string; expected_behavior?: string; session_id?: string }) => {
    return (await client.instance.post(`/api/v1/assignments/${assignmentId}/report-failure`, body)).data
  },
  submitSessionEvaluation: async (sessionId: string, attestation: string = "passed", notes?: string) => {
    return (await client.instance.post(`/api/v1/sessions/${sessionId}/submit`, { tester_attestation: attestation, tester_notes: notes })).data
  },
  getRrwebEvents: async (sessionId: string) => {
    return (await client.instance.get(`/api/v1/sessions/${sessionId}/rrweb-events`)).data
  },
  // Issues & Reminders APIs
  retestOptions: async (issueId: string) =>
    (await client.instance.get(`/api/v1/issues/${issueId}/retest-options`)).data as
      {assignment_id: string, session_id: string, build_id: string, criterion: string}[],
  resolveRetestedIssue: async (issueId: string, assignment: string, session: string) =>
    (await client.instance.patch(`/api/v1/issues/${issueId}`, {status: 'resolved',
      retest_assignment_id: assignment, retest_session_id: session})).data,
  listReleaseIssues: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/issues`)).data
  },
  reportIssue: async (releaseId: string, body: any) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/issues`, body)).data
  },
  syncIssue: async (issueId: string) => {
    return (await client.instance.post(`/api/v1/issues/${issueId}/sync`)).data
  },
  triggerReminders: async (releaseId: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/reminders/trigger`)).data
  },
  listReminders: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/reminders`)).data
  },
  // Sign-Off, Readiness Gates & Audit Report APIs
  getReadiness: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/readiness`)).data
  },
  submitSignOff: async (releaseId: string, statement: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/sign-off`, { statement })).data
  },
  submitRejection: async (releaseId: string, reason: string) => {
    return (await client.instance.post(`/api/v1/releases/${releaseId}/reject`, { reason })).data
  },
  getApproval: async (releaseId: string) => {
    return (await client.instance.get(`/api/v1/releases/${releaseId}/approval`)).data
  },
  getIntegrationsStatus: async () => {
    return (await client.instance.get(`/api/v1/integrations/status`)).data
  },
  listInvitations: async (orgId: string) => {
    return (await client.instance.get(`/api/v1/organizations/${orgId}/invitations`)).data
  },
  resendInvitation: async (orgId: string, invitationId: string) => {
    return (await client.instance.post(`/api/v1/organizations/${orgId}/invitations/${invitationId}/resend`)).data
  },
  revokeInvitation: async (orgId: string, invitationId: string) => {
    return (await client.instance.delete(`/api/v1/organizations/${orgId}/invitations/${invitationId}`)).data
  },
  getProjectTesters: async (projectId: string) => {
    return (await client.instance.get(`/api/v1/projects/${projectId}/testers`)).data
  },
  deleteAssignment: async (releaseId: string, assignmentId: string) => {
    return (await client.instance.delete(`/api/v1/releases/${releaseId}/assignments/${assignmentId}`)).data
  },
  reassignTester: async (releaseId: string, assignmentId: string, testerId: string) => {
    return (await client.instance.patch(`/api/v1/releases/${releaseId}/assignments/${assignmentId}`, { tester_id: testerId })).data
  },
  deleteCriterion: async (projectId: string, criterionId: string) => {
    return (await client.instance.delete(`/api/v1/projects/${projectId}/criteria/${criterionId}`)).data
  },
  get: async <T = any>(url: string): Promise<T> => {
    return (await client.instance.get(`/api/v1${url}`)).data
  },
  post: async <T = any>(url: string, body?: any): Promise<T> => {
    return (await client.instance.post(`/api/v1${url}`, body)).data
  },
  put: async <T = any>(url: string, body?: any): Promise<T> => {
    return (await client.instance.put(`/api/v1${url}`, body)).data
  },
  delete: async <T = any>(url: string): Promise<T> => {
    return (await client.instance.delete(`/api/v1${url}`)).data
  },
}

export function errorMessage(error: unknown): string {
  if (error instanceof AxiosError) {
    const data = error.response?.data
    if (typeof data?.detail === "string") return data.detail
    if (Array.isArray(data?.detail)) return data.detail.map((d: any) => d.msg || JSON.stringify(d)).join(", ")
    if (data?.message) return data.message
    return error.response?.status ? `Request failed with status ${error.response.status}` : "Unable to reach AcceptIQ. Check your connection and try again."
  }
  return error instanceof Error ? error.message : "The request could not be completed."
}
