import { useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Link, useParams } from "@tanstack/react-router"
import {
  GitBranch, CheckCircle2, AlertTriangle, ShieldCheck,
  CheckSquare, ArrowRight, Play
} from "lucide-react"
import { toast } from "sonner"
import { api, errorMessage } from "@/lib/api"
import { useWorkspace, Empty } from "./workspace"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"

const statusLabels: Record<string, string> = {
  awaiting_requirements: "Awaiting Requirements",
  draft_review: "Draft Review",
  active: "Active UAT",
  ready: "Ready for Sign-Off",
  approved: "Approved & Released",
  superseded: "Superseded",
  rejected: "Rejected"
}

const assignmentStatusLabels: Record<string, string> = {
  not_started: "Not Started",
  in_progress: "In Progress",
  passed: "Passed",
  failed: "Failed",
  blocked: "Blocked"
}

const assuranceTierDescriptions: Record<string, string> = {
  L4: "L4 — Authenticated Backend Outcome (verified against server-side events and database predicates)",
  L3: "L3 — Consented Execution Session (browser DOM trace, rrweb recording, sensitive input masking)",
  L2: "L2 — Content Integrity Digest (uploaded visual screenshots with SHA-256 integrity digests)",
  L1: "L1 — Self-Reported Attestation (tester attestation only, non-mandatory criteria)"
}

const ASSURANCE_RANK: Record<string, number> = { L1: 1, L2: 2, L3: 3, L4: 4 }
const ASSURANCE_OPTIONS = ["L4", "L3", "L2", "L1"] as const

export function ReleaseCommandCenter() {
  const { releaseId } = useParams({ strict: false })
  const { projects, org, me } = useWorkspace()
  const queryClient = useQueryClient()

  const [showAssignModal, setShowAssignModal] = useState(false)
  const [selectedItem, setSelectedItem] = useState<any | null>(null)
  const [selectedTester, setSelectedTester] = useState<string>("")
  const [reviewingRuleItem, setReviewingRuleItem] = useState<any | null>(null)
  const [ruleDraft, setRuleDraft] = useState("")
  const [selectedAssurance, setSelectedAssurance] = useState<string>("L4")
  const [assuranceJustification, setAssuranceJustification] = useState("")
  const [confirmAssuranceReduction, setConfirmAssuranceReduction] = useState(false)
  const [ruleNote, setRuleNote] = useState("")
  const [instrumentationConfirmed, setInstrumentationConfirmed] = useState(false)
  const [ruleError, setRuleError] = useState<string | null>(null)
  const [reassigningAssignment, setReassigningAssignment] = useState<any | null>(null)
  const [reassignTesterId, setReassignTesterId] = useState<string>("")
  const [busy, setBusy] = useState(false)

  const releaseQuery = useQuery({
    queryKey: ["release", releaseId],
    queryFn: () => api.getRelease(releaseId!),
    enabled: !!releaseId,
  })

  const checklistQuery = useQuery({
    queryKey: ["checklist", releaseId],
    queryFn: () => api.getReleaseChecklist(releaseId!),
    enabled: !!releaseId,
  })

  const assignmentsQuery = useQuery({
    queryKey: ["assignments", releaseId],
    queryFn: () => api.listAssignments(releaseId!),
    enabled: !!releaseId,
  })

  const metricsQuery = useQuery({
    queryKey: ["metrics", releaseId],
    queryFn: () => api.getReleaseMetrics(releaseId!),
    enabled: !!releaseId,
    staleTime: 15_000,
    refetchInterval: () => {
      const status = releaseQuery.data?.status
      if (status && ["approved", "rejected", "superseded"].includes(status)) return false
      return 15_000
    },
    refetchIntervalInBackground: false,
  })

  const cycle = releaseQuery.data
  const checklist = checklistQuery.data
  const assignments = assignmentsQuery.data || []
  const metrics = metricsQuery.data
  const currentProject = projects.find(p => p.id === cycle?.project_id)

  const projectTestersQuery = useQuery({
    queryKey: ["project-testers", cycle?.project_id],
    queryFn: () => api.getProjectTesters(cycle!.project_id),
    enabled: !!cycle?.project_id,
  })

  const teamQuery = useQuery({
    queryKey: ["team", org.id],
    queryFn: () => api.team(org.id),
    enabled: org.is_admin,
    staleTime: 60_000,
  })

  const projectTesters = projectTestersQuery.data || []

  const canPublish = org.is_admin || currentProject?.roles.includes("ba")
  const canReviewRule = org.is_admin || currentProject?.roles.some(r => r === "ba" || r === "owner")
  const canAssign = org.is_admin || currentProject?.roles.some(r => r === "pm" || r === "ba")

  async function handleGenerateChecklist() {
    setBusy(true)
    try {
      await api.generateChecklist(releaseId!)
      toast.success("Checklist generated from approved requirements baseline")
      await queryClient.invalidateQueries({ queryKey: ["release", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["checklist", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handlePublishChecklist() {
    setBusy(true)
    try {
      await api.publishChecklist(releaseId!)
      toast.success("Checklist published and release activated")
      await queryClient.invalidateQueries({ queryKey: ["release", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["checklist", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleAssignTester(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!selectedItem || !selectedTester) return
    setBusy(true)
    try {
      await api.assignTester(releaseId!, {
        item_id: selectedItem.id,
        tester_id: selectedTester,
        is_required: true,
      })
      toast.success("Tester assigned to scenario")
      setShowAssignModal(false)
      setSelectedItem(null)
      setSelectedTester("")
      await queryClient.invalidateQueries({ queryKey: ["assignments", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleUnassignTester(assignmentId: string) {
    if (!window.confirm("Remove this tester assignment?")) return
    setBusy(true)
    try {
      await api.deleteAssignment(releaseId!, assignmentId)
      toast.success("Assignment removed")
      await queryClient.invalidateQueries({ queryKey: ["assignments", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleReassign(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!reassigningAssignment || !reassignTesterId) return
    setBusy(true)
    try {
      await api.reassignTester(releaseId!, reassigningAssignment.id, reassignTesterId)
      toast.success("Tester reassigned")
      setReassigningAssignment(null)
      setReassignTesterId("")
      await queryClient.invalidateQueries({ queryKey: ["assignments", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleActivateRule(itemId: string, decision: string = 'approved') {
    setBusy(true)
    setRuleError(null)
    try {
      await api.activateChecklistRule(releaseId!, itemId, {
        decision,
        expected_digest: reviewingRuleItem.review_digest,
        note: ruleNote,
        confirm_instrumentation: instrumentationConfirmed,
        confirm_assurance_reduction: confirmAssuranceReduction,
      })
      toast.success(`Verification rule ${decision}`)
      setReviewingRuleItem(null)
      await queryClient.invalidateQueries({ queryKey: ["checklist", releaseId] })
      await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
    } catch (err) {
      setRuleError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const proposedAssurance = reviewingRuleItem?.proposed_assurance_level || reviewingRuleItem?.verification_rule?.proposed_assurance_level || reviewingRuleItem?.min_assurance_level || "L4"
  const policyMinAssurance = reviewingRuleItem?.policy_min_assurance_level || (reviewingRuleItem?.is_mandatory ? "L2" : "L1")
  const isReducedDraft = !!reviewingRuleItem && (ASSURANCE_RANK[selectedAssurance] || 0) < (ASSURANCE_RANK[proposedAssurance] || 4)
  const isReducedSaved = !!reviewingRuleItem && (ASSURANCE_RANK[reviewingRuleItem.min_assurance_level] || 0) < (ASSURANCE_RANK[proposedAssurance] || 4)
  const savedRuleJson = reviewingRuleItem ? JSON.stringify(reviewingRuleItem.verification_rule, null, 2) : ""
  const hasUnsavedRuleEdits = !!reviewingRuleItem && (
    ruleDraft !== savedRuleJson ||
    selectedAssurance !== (reviewingRuleItem.min_assurance_level || "L4") ||
    (isReducedDraft && assuranceJustification.trim() !== (reviewingRuleItem.verification_rule?.assurance_justification || "").trim())
  )

  const items = checklist?.items || []

  return (
    <div className="release-command-center">
      <div className="page-heading">
        <div>
          <Link className="eyebrow" to="/app/projects/$projectId" params={{ projectId: currentProject?.id || cycle?.project_id || "" }}>
            Projects / {currentProject?.key} / Releases
          </Link>
          <h1>Release Command Center · {cycle?.build_id}</h1>
          <p>Environment: <b>{cycle?.environment}</b> · Source: {cycle?.source} · Status: <b>{statusLabels[cycle?.status] || cycle?.status}</b></p>
        </div>
        <div className="header-actions">
          {canAssign && cycle?.status === "awaiting_requirements" && items.length === 0 && (
            <button className="button" onClick={handleGenerateChecklist} disabled={busy}>
              <CheckSquare size={16} /> Generate Checklist from Approved BRD
            </button>
          )}
          {canPublish && checklist?.version && !checklist.version.is_published && (
            <button className="button" onClick={handlePublishChecklist} disabled={busy}>
              <CheckCircle2 size={16} /> Publish Checklist
            </button>
          )}
          {canPublish && checklist?.version?.is_published && !['approved','superseded','rejected'].includes(cycle?.status) && (
            <button className="button secondary" disabled={busy} onClick={async () => {
              setBusy(true)
              try { await api.reviseChecklist(releaseId!); await checklistQuery.refetch(); toast.success('Separate draft checklist created; rules require review') }
              catch (err) { toast.error(errorMessage(err)) }
              finally { setBusy(false) }
            }}>Create checklist revision</button>
          )}
          <Link className="button secondary" to="/app/projects/$projectId/requirements" params={{ projectId: currentProject?.id || cycle?.project_id || "" }}>
            Requirement Studio
          </Link>
        </div>
      </div>

      {/* Signature Readiness Hero */}
      {metrics && (
        <section className={`panel readiness-hero ${metrics.is_ready_for_approval ? "ready" : "blocked"}`}>
          <div className="readiness-header">
            <div>
              <span className="eyebrow">Release Readiness Gate</span>
              <h2>{metrics.is_ready_for_approval ? "Ready for Human Sign-Off" : "Release Blocked"}</h2>
            </div>
            <span className={`badge ${metrics.is_ready_for_approval ? "positive" : "danger"}`}>
              {metrics.is_ready_for_approval ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
              {metrics.is_ready_for_approval ? "All Criteria Satisfied" : "Blocking Issues Pending"}
            </span>
          </div>

          {metrics.blocking_reasons && metrics.blocking_reasons.length > 0 && (
            <div className="blocking-causes">
              <b>Blocking Conditions:</b>
              <ul>
                {metrics.blocking_reasons.map((r: string, idx: number) => (
                  <li key={idx}><AlertTriangle size={14} /> {r}</li>
                ))}
              </ul>
            </div>
          )}

          {/* 4 Primary Metrics with Numerators and Denominators */}
          <div className="command-metrics-grid">
            <div className="metric-card">
              <span className="metric-num">
                {metrics.criteria_coverage.covered}<span>/{metrics.criteria_coverage.total_mandatory}</span>
              </span>
              <span className="metric-label">Requirement Coverage</span>
              <small>Mandatory criteria mapped</small>
            </div>
            <div className="metric-card">
              <span className="metric-num">
                {metrics.tester_completion.passed}<span>/{metrics.tester_completion.total_required}</span>
              </span>
              <span className="metric-label">Tester Confirmation</span>
              <small>{metrics.tester_completion.pass_percentage.toFixed(0)}% required passed</small>
            </div>
            <div className="metric-card">
              <span className="metric-num">
                {items.filter((i: any) => i.min_assurance_level === "L4").length}
              </span>
              <span className="metric-label">L4 Outcome Rules</span>
              <small>Backed by backend events</small>
            </div>
            <div className="metric-card">
              <span className={`metric-num ${metrics.unresolved_issues_count > 0 ? "text-danger" : ""}`}>
                {metrics.unresolved_issues_count}
              </span>
              <span className="metric-label">Unresolved Defects</span>
              <small>Failed test reports</small>
            </div>
          </div>
        </section>
      )}

      {/* Lifecycle strip */}
      <div className="lifecycle-strip panel">
        <span className={`step ${cycle?.status === "awaiting_requirements" ? "current" : "done"}`}>
          <CheckCircle2 size={15} /> {cycle?.status === "awaiting_requirements" ? "BRD Pending / Ready to Bind" : "BRD Approved"}
        </span>
        <ArrowRight size={14} />
        <span className="step done"><GitBranch size={15} /> Build Deployed ({cycle?.build_id})</span>
        <ArrowRight size={14} />
        <span className={`step ${checklist?.version?.is_published ? "done" : "current"}`}>
          <CheckSquare size={15} /> Checklist {checklist?.version?.is_published ? "Published" : "Draft"}
        </span>
        <ArrowRight size={14} />
        <span className={`step ${metrics?.tester_completion?.passed === metrics?.tester_completion?.total_required && metrics?.tester_completion?.total_required > 0 ? "done" : "pending"}`}>
          <Play size={15} /> Human Testing
        </span>
        <ArrowRight size={14} />
        <span className={`step ${metrics?.is_ready_for_approval ? "ready" : "pending"}`}>
          <ShieldCheck size={15} /> Owner Sign-Off
        </span>
      </div>

      {/* Checklist and Assignments Table */}
      <section className="panel checklist-section">
        <div className="section-title">
          <h2>Test Checklist & Scenarios ({items.length})</h2>
          <span className="badge neutral">
            {checklist?.version?.is_published ? "Published v" + checklist.version.version_number : "Draft Review"}
          </span>
        </div>

        {items.length === 0 ? (
          <Empty title="No checklist items generated">
            <p>
              {cycle?.status === "awaiting_requirements"
                ? "If an approved requirements baseline exists in Requirement Studio, generate the draft UAT checklist now."
                : "Approve a requirements document in Requirement Studio to generate traceable scenarios."}
            </p>
            {canAssign && cycle?.status === "awaiting_requirements" && (
              <button className="button" onClick={handleGenerateChecklist} disabled={busy} style={{ marginTop: "0.75rem" }}>
                <CheckSquare size={16} /> Generate Checklist from Approved BRD
              </button>
            )}
          </Empty>
        ) : (
          <div className="checklist-table-wrapper">
            <table className="checklist-table">
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Scenario & Purpose</th>
                  <th>Mandatory</th>
                  <th>Policy</th>
                  <th>Assigned Testers</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item: any) => {
                  const itemAssignments = assignments.filter((a: any) => a.item_id === item.id)
                  return (
                    <tr key={item.id}>
                      <td className="mono font-bold" style={{ whiteSpace: "nowrap" }}>
                        <span className="badge neutral mono" style={{ whiteSpace: "nowrap" }}>
                          {item.criterion_key}
                        </span>
                      </td>
                      <td>
                        <strong>{item.title}</strong>
                        <p className="scenario-purpose">{item.purpose}</p>
                      </td>
                      <td>
                        {item.is_mandatory ? (
                          <span className="badge warning">Mandatory</span>
                        ) : (
                          <span className="badge neutral">Optional</span>
                        )}
                      </td>
                      <td>
                        <div style={{ display: "flex", flexDirection: "column", gap: "0.25rem", alignItems: "flex-start" }}>
                          <span
                            className={`badge ${item.min_assurance_level === "L4" ? "positive" : "neutral"}`}
                            title={assuranceTierDescriptions[item.min_assurance_level] || item.min_assurance_level}
                          >
                            {item.min_assurance_level}
                          </span>
                          {item.is_assurance_reduced && (
                            <span className="badge warning" style={{ fontSize: "0.68rem" }}>
                              ↓ Proposed {item.proposed_assurance_level}
                            </span>
                          )}
                          {item.verification_rule?.is_heuristic_rule && (
                            <span className={`badge ${item.verification_rule?.activated ? "positive" : "warning"}`} style={{ fontSize: "0.68rem" }}>
                              {item.verification_rule?.activated ? "✓ BA Approved Rule" : "⏳ Pending BA Review"}
                            </span>
                          )}
                        </div>
                      </td>
                      <td>
                        {itemAssignments.length === 0 ? (
                          <span className="badge neutral" style={{ background: "rgba(239, 68, 68, 0.1)", color: "var(--danger)", border: "1px solid rgba(239, 68, 68, 0.25)", fontWeight: 600 }}>
                            Unassigned
                          </span>
                        ) : (
                          <div className="assignment-pills">
                            {itemAssignments.map((a: any) => {
                              const member = teamQuery.data?.find((m: any) => m.id === a.tester_id)
                              const readableStatus = assignmentStatusLabels[a.status] || a.status
                              return (
                                <span
                                  key={a.id}
                                  className={`badge ${a.status === "passed" ? "positive" : a.status === "failed" ? "danger" : a.status === "blocked" ? "warning" : "neutral"}`}
                                  style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", padding: "0.25rem 0.55rem" }}
                                >
                                  <span><strong>{member?.full_name || member?.email?.split("@")[0] || "Tester"}</strong> : {readableStatus}</span>
                                  {canAssign && (
                                    <span style={{ display: "inline-flex", gap: "4px", marginLeft: "4px" }}>
                                      <button
                                        type="button"
                                        title="Reassign tester"
                                        onClick={() => { setReassigningAssignment(a); setReassignTesterId(a.tester_id) }}
                                        style={{ background: "var(--foreground)", border: "none", borderRadius: "3px", cursor: "pointer", padding: "2px 6px", color: "var(--background)", fontSize: "0.75rem", fontWeight: 600 }}
                                      >
                                        Reassign
                                      </button>
                                      <button
                                        type="button"
                                        title="Unassign tester"
                                        onClick={() => handleUnassignTester(a.id)}
                                        style={{ background: "#991b1b", border: "none", borderRadius: "3px", cursor: "pointer", padding: "2px 6px", color: "#ffffff", fontSize: "0.75rem", fontWeight: 600 }}
                                      >
                                        Remove
                                      </button>
                                    </span>
                                  )}
                                </span>
                              )
                            })}
                          </div>
                        )}
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                          {item.verification_rule && (
                            <button
                              className="button compact"
                              style={{ fontSize: "0.75rem", padding: "0.2rem 0.5rem" }}
                              onClick={() => {
                                toast.dismiss()
                                setReviewingRuleItem(item)
                                setRuleDraft(JSON.stringify(item.verification_rule, null, 2))
                                setSelectedAssurance(item.min_assurance_level || "L4")
                                setAssuranceJustification(item.verification_rule?.assurance_justification || "")
                                setConfirmAssuranceReduction(false)
                                setRuleNote("")
                                setInstrumentationConfirmed(false)
                                setRuleError(null)
                              }}
                              disabled={busy}
                            >
                              Review Rule
                            </button>
                          )}
                          {canAssign && (
                            <button
                              className="button secondary compact"
                              onClick={() => { setSelectedItem(item); setShowAssignModal(true) }}
                            >
                              Assign
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Assign Tester Dialog (UI-062, UI-063, UI-064, UI-065, UI-066) */}
      <Dialog open={showAssignModal} onOpenChange={setShowAssignModal}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>Assign Tester · {selectedItem?.criterion_key}</DialogTitle>
            <DialogDescription>
              Assign an eligible project tester to execute this scenario against the verified staging environment.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleAssignTester} className="form-grid">
            <label className="full-width">
              Scenario
              <input value={selectedItem ? `${selectedItem.criterion_key} · ${selectedItem.title}` : ""} readOnly />
            </label>

            <div className="notice neutral full-width" style={{ fontSize: "0.8rem", margin: "0.25rem 0" }}>
              <ShieldCheck size={16} />
              <span>
                <strong>Evidence Policy:</strong> Minimum tier required for this test is <b>{selectedItem?.min_assurance_level || "L3"}</b> ({assuranceTierDescriptions[selectedItem?.min_assurance_level || "L3"]}).
              </span>
            </div>

            <label className="full-width">
              Qualified Project Tester
              <select value={selectedTester} onChange={e => setSelectedTester(e.target.value)} required>
                <option value="">Select an authorized project tester</option>
                {projectTesters.map((m: any) => (
                  <option key={m.id} value={m.id}>
                    {m.full_name || m.email} · Assigned Role: Business Tester
                  </option>
                ))}
              </select>
            </label>

            <label>
              Assignment Priority
              <select name="priority" defaultValue="high">
                <option value="high">High (Mandatory Release Blocker)</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </label>

            <label>
              Target Completion Date
              <input name="deadline" type="date" defaultValue={new Date(Date.now() + 86400000 * 3).toISOString().slice(0, 10)} />
            </label>

            <label className="full-width">
              Additional Instructions / Focus Areas
              <textarea name="instructions" rows={2} placeholder="Note specific browser, viewport, or boundary conditions to verify..." />
            </label>

            {projectTesters.length === 0 && (
              <div className="notice warning full-width" style={{ fontSize: "0.8rem" }}>
                No members have been assigned the <b>Tester</b> role in this project. Assign the Tester role in Settings → Team or Project Access.
              </div>
            )}
            <DialogFooter style={{ display: "flex", justifyContent: "flex-end", gap: "0.5rem", marginTop: "1rem" }}>
              <button type="button" className="button secondary" onClick={() => setShowAssignModal(false)}>Cancel</button>
              <button type="submit" className="button" style={{ minWidth: 170 }} disabled={busy || !selectedTester}>
                {busy ? "Assigning…" : "Confirm Assignment"}
              </button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Reassign Tester Dialog (UI-068) */}
      <Dialog open={!!reassigningAssignment} onOpenChange={open => !open && setReassigningAssignment(null)}>
        <DialogContent className="app-dialog">
          <DialogHeader>
            <DialogTitle>Reassign Tester</DialogTitle>
            <DialogDescription>Select a different project tester to take ownership of this scenario.</DialogDescription>
          </DialogHeader>
          <form onSubmit={handleReassign} className="form-grid">
            <label className="full-width">
              Select New Project Tester
              <select value={reassignTesterId} onChange={e => setReassignTesterId(e.target.value)} required>
                <option value="">Choose a tester</option>
                {projectTesters.map((m: any) => (
                  <option key={m.id} value={m.id}>{m.full_name || m.email} (Tester)</option>
                ))}
              </select>
            </label>
            <DialogFooter>
              <button type="button" className="button secondary" onClick={() => setReassigningAssignment(null)}>Cancel</button>
              <button type="submit" className="button" disabled={busy || !reassignTesterId}>Confirm Reassignment</button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Verification Rule Review Modal (FUNC-006, UI-060, UI-061) */}
      <Dialog open={!!reviewingRuleItem} onOpenChange={open => !open && setReviewingRuleItem(null)}>
        <DialogContent className="app-dialog" style={{ width: 'min(700px, calc(100vw - 2rem))', maxWidth: 'calc(100vw - 2rem)' }}>
          <DialogHeader>
            <DialogTitle>Verification Rule Review · {reviewingRuleItem?.criterion_key}</DialogTitle>
            <DialogDescription>
              Inspect and approve this verification rule before publishing the checklist. Heuristic rules must be validated by a Business Analyst.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3" style={{ fontSize: "0.85rem", minWidth: 0, maxWidth: "100%", overflowWrap: "anywhere" }}>
            <div><strong>Source requirement:</strong><p>{reviewingRuleItem?.source_requirement?.criterion_text || 'Approved source snapshot unavailable; review cannot establish traceability.'}</p>
              <small>{reviewingRuleItem?.source_requirement?.source_location}</small></div>
            <div className="p-3 bg-slate-50 dark:bg-slate-900 rounded border" style={{ minWidth: 0, maxWidth: "100%" }}>
              <strong>Scenario Title:</strong> {reviewingRuleItem?.title}
              <p className="muted" style={{ margin: "0.25rem 0 0 0" }}>{reviewingRuleItem?.purpose}</p>
            </div>
            <div className="p-3 bg-slate-50 dark:bg-slate-900 rounded border" style={{ minWidth: 0, maxWidth: "100%" }}>
              <strong>Expected Business Outcome:</strong>
              <p style={{ margin: "0.25rem 0 0 0" }}>{reviewingRuleItem?.expected_outcome}</p>
            </div>
            <div className="p-3 bg-slate-50 dark:bg-slate-900 rounded border" style={{ minWidth: 0, maxWidth: "100%" }}>
              <strong>Preconditions:</strong><p>{reviewingRuleItem?.preconditions}</p>
              <strong>Execution instructions:</strong><ol>{reviewingRuleItem?.steps?.map((step: string, index: number) => <li key={index}>{step}</li>)}</ol>
              <strong>Numerical and negative boundaries:</strong><p>{reviewingRuleItem?.boundary_case}</p>
            </div>
            <div className="p-3 bg-slate-50 dark:bg-slate-900 rounded border" style={{ minWidth: 0, maxWidth: "100%" }}>
              <strong>Assurance Tier & Rule Specification:</strong>
              <div style={{ marginTop: "0.35rem", display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
                <span className="badge neutral font-mono">{reviewingRuleItem?.min_assurance_level || "L3"}</span>
                {reviewingRuleItem?.is_mandatory ? (
                  <span className="badge warning">Mandatory</span>
                ) : (
                  <span className="badge neutral">Optional</span>
                )}
                <span className="badge neutral font-mono">Proposed: {proposedAssurance}</span>
                <span className="badge neutral font-mono">Policy Min: {policyMinAssurance}</span>
                <span className="mono text-xs">{reviewingRuleItem?.verification_rule?.rule_id || "rule-auto"}</span>
              </div>
              {canReviewRule && !checklist?.version?.is_published && (
                <div style={{ marginTop: "0.6rem", display: "grid", gap: "0.5rem", minWidth: 0, maxWidth: "100%" }}>
                  <label style={{ display: "grid", gap: "0.25rem", minWidth: 0, maxWidth: "100%" }}>
                    <span>Target Assurance Tier</span>
                    <select
                      aria-label="Assurance tier"
                      value={selectedAssurance}
                      disabled={busy}
                      style={{ width: "100%", maxWidth: "100%", minWidth: 0 }}
                      onChange={e => {
                        setSelectedAssurance(e.target.value)
                        setConfirmAssuranceReduction(false)
                        setInstrumentationConfirmed(false)
                        setRuleError(null)
                      }}
                    >
                      {ASSURANCE_OPTIONS.map(tier => {
                        const belowPolicy = (ASSURANCE_RANK[tier] || 0) < (ASSURANCE_RANK[policyMinAssurance] || 1)
                        return (
                          <option key={tier} value={tier} disabled={belowPolicy}>
                            {tier} — {tier === "L4" ? "Authenticated Backend Outcome" : tier === "L3" ? "Consented Execution Session" : tier === "L2" ? "Content Integrity Digest" : "Self-Reported Attestation"}
                            {belowPolicy ? ` (Blocked by org policy min ${policyMinAssurance})` : ""}
                          </option>
                        )
                      })}
                    </select>
                  </label>
                  {isReducedDraft && (
                    <label style={{ display: "grid", gap: "0.25rem", minWidth: 0, maxWidth: "100%" }}>
                      <span>Assurance Reduction Justification (required when lowering from {proposedAssurance} to {selectedAssurance})</span>
                      <textarea
                        aria-label="Assurance reduction justification"
                        rows={2}
                        maxLength={2000}
                        style={{ width: "100%", maxWidth: "100%", minWidth: 0 }}
                        placeholder={`Explain why ${selectedAssurance} replaces proposed ${proposedAssurance} while preserving coverage and human review (min 10 chars)...`}
                        value={assuranceJustification}
                        disabled={busy}
                        onChange={e => setAssuranceJustification(e.target.value)}
                      />
                    </label>
                  )}
                </div>
              )}
              {selectedAssurance === "L4" && (
                <>
                  <p><strong>Required backend events:</strong> {reviewingRuleItem?.verification_rule?.trusted_event || 'Not configured'}</p>
                  <p><strong>Required event attributes:</strong> {(reviewingRuleItem?.verification_rule?.required_attributes || []).join(', ') || 'Not configured'}</p>
                  <p><strong>Deterministic predicate:</strong> <code style={{ overflowWrap: 'anywhere' }}>{reviewingRuleItem?.verification_rule?.predicate || 'No backend predicate configured'}</code></p>
                </>
              )}
              {selectedAssurance === "L3" && (
                <>
                  <p><strong>Required browser interaction event:</strong> {reviewingRuleItem?.verification_rule?.event || 'Not configured'}</p>
                  <p><strong>Human & recording policy:</strong> Requires consented rrweb DOM replay, relevant non-generic interaction(s), and explicit human tester pass attestation.</p>
                </>
              )}
              {selectedAssurance === "L2" && (
                <p><strong>Required artifact evidence:</strong> {reviewingRuleItem?.verification_rule?.artifact || 'Not configured'}</p>
              )}
              {selectedAssurance === "L1" && (
                <p><strong>Self-report policy:</strong> {String(Boolean(reviewingRuleItem?.verification_rule?.self_report))}</p>
              )}
              <p><strong>Version:</strong> {reviewingRuleItem?.verification_rule?.version || 1} · <strong>Decision:</strong> {reviewingRuleItem?.verification_rule?.review_status || 'Pending review'}</p>
              <p><strong>Reviewer:</strong> {reviewingRuleItem?.verification_rule?.reviewed_by || 'Not yet reviewed'}</p>
              <p><strong>Current decision by:</strong> {me?.full_name || me?.email}</p>
              <label style={{ display: 'grid', gap: '.4rem' }}>Rule logic, boundary cases and provenance
                <textarea aria-label="Rule specification JSON" rows={12} value={ruleDraft} onChange={e => setRuleDraft(e.target.value)}
                  readOnly={!canReviewRule || checklist?.version?.is_published} style={{ width: '100%', minWidth: 0, fontFamily: 'monospace' }} />
              </label>
              {canReviewRule && !checklist?.version?.is_published && <button className="button secondary compact" disabled={busy} onClick={async () => {
                setBusy(true); setRuleError(null)
                try {
                  if (isReducedDraft && assuranceJustification.trim().length < 10) {
                    throw new Error(`Assurance reduction justification must be at least 10 characters when lowering from ${proposedAssurance} to ${selectedAssurance}.`)
                  }
                  const rule = JSON.parse(ruleDraft)
                  await api.saveChecklistRule(releaseId!, reviewingRuleItem.id, {
                    expected_digest: reviewingRuleItem.review_digest,
                    rule,
                    min_assurance_level: selectedAssurance,
                    assurance_justification: isReducedDraft ? assuranceJustification.trim() : null,
                  })
                  const result = await checklistQuery.refetch()
                  const updated = result.data.items.find((item: any) => item.id === reviewingRuleItem.id)
                  setReviewingRuleItem(updated)
                  setRuleDraft(JSON.stringify(updated.verification_rule, null, 2))
                  setSelectedAssurance(updated.min_assurance_level || "L4")
                  setAssuranceJustification(updated.verification_rule?.assurance_justification || "")
                  setInstrumentationConfirmed(false)
                  setConfirmAssuranceReduction(false)
                  await queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] })
                  toast.success('Draft saved; assurance tier and rule require reviewer approval')
                } catch (err) { setRuleError(errorMessage(err)) }
                finally { setBusy(false) }
              }}>Save rule draft</button>}
            </div>
            {reviewingRuleItem?.review_errors?.length > 0 && <div className="notice warning"><div><b>Approval prerequisites:</b><ul>{reviewingRuleItem.review_errors.map((reason: string) => <li key={reason}>{reason}</li>)}</ul></div></div>}
            {canReviewRule && !checklist?.version?.is_published && <>
              <label style={{ display: 'grid' }}>Review decision note<textarea value={ruleNote} maxLength={2000} onChange={e => setRuleNote(e.target.value)} /></label>
              {reviewingRuleItem?.min_assurance_level === 'L4' && <label style={{ display: 'flex', gap: '.5rem', alignItems: 'flex-start' }}>
                <input type="checkbox" disabled={busy || hasUnsavedRuleEdits}
                  checked={instrumentationConfirmed} onChange={e => setInstrumentationConfirmed(e.target.checked)} />
                I have verified that the named backend events and required attributes are implemented for this project. This confirms configuration; actual execution evidence is still required.
              </label>}
              {isReducedSaved && <label style={{ display: 'flex', gap: '.5rem', alignItems: 'flex-start' }}>
                <input type="checkbox" disabled={busy || hasUnsavedRuleEdits}
                  checked={confirmAssuranceReduction} onChange={e => setConfirmAssuranceReduction(e.target.checked)} />
                I confirm the assurance reduction from {proposedAssurance} to {reviewingRuleItem?.min_assurance_level} is justified and understand it does not waive mandatory coverage, failed tests, or open defects.
              </label>}
            </>}
            {ruleError && <div role="alert" className="notice error">{ruleError}</div>}
            {checklist?.version?.is_published && <div className="notice neutral">Published content is immutable. Create a draft checklist revision to change its rules or assurance tiers.</div>}
          </div>
          <DialogFooter>
            <button type="button" className="button secondary" onClick={() => setReviewingRuleItem(null)}>Cancel</button>
            {canReviewRule && !checklist?.version?.is_published && <button className="button secondary" disabled={busy} onClick={() => handleActivateRule(reviewingRuleItem.id, 'rejected')}>Reject Rule</button>}
            {canReviewRule && !checklist?.version?.is_published && <button
              type="button"
              className="button"
              disabled={
                busy ||
                hasUnsavedRuleEdits ||
                (reviewingRuleItem?.min_assurance_level === 'L4' && !instrumentationConfirmed) ||
                (isReducedSaved && !confirmAssuranceReduction)
              }
              onClick={() => handleActivateRule(reviewingRuleItem.id)}
            >
              Approve & Activate Rule
            </button>}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

export { TesterWorkspace } from "./tester"
