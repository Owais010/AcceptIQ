import { useState, useEffect } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useParams, Link } from "@tanstack/react-router"
import {
  CheckCircle2, AlertTriangle, ShieldCheck,
  CheckSquare, ArrowRight, Play, XCircle, Ban,
  RotateCcw, Eye, ShieldAlert, Sparkles,
  Layers, Info, FileText, AlertCircle, ArrowLeft
} from "lucide-react"
import { toast } from "sonner"
import { api, errorMessage } from "@/lib/api"
import { useWorkspace, Empty } from "./workspace"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"

export function TesterWorkspace() {
  const queryClient = useQueryClient()
  const { org } = useWorkspace()
  const params = useParams({ strict: false }) as { assignmentId?: string }
  const [selectedAssignmentId, setSelectedAssignmentId] = useState<string | null>(params.assignmentId || null)

  // Sync route param with state
  useEffect(() => {
    if (params.assignmentId) {
      setSelectedAssignmentId(params.assignmentId)
    }
  }, [params.assignmentId])

  // Filter tabs for queue
  const [filter, setFilter] = useState<"all" | "pending" | "passed" | "failed" | "blocked">("all")
  const [searchTerm, setSearchTerm] = useState("")

  // Dialog states
  const [failureDialogAssignment, setFailureDialogAssignment] = useState<any | null>(null)
  const [failureTitle, setFailureTitle] = useState("")
  const [failureSeverity, setFailureSeverity] = useState("critical")
  const [failureDescription, setFailureDescription] = useState("")
  const [failureReproSteps, setFailureReproSteps] = useState("")
  const [failureActual, setFailureActual] = useState("")
  const [failureExpected, setFailureExpected] = useState("")

  const [blockerDialogAssignment, setBlockerDialogAssignment] = useState<any | null>(null)
  const [blockerCategory, setBlockerCategory] = useState("environment_down")
  const [blockerDescription, setBlockerDescription] = useState("")

  const [attestationDialogAssignment, setAttestationDialogAssignment] = useState<any | null>(null)
  const [attestationNote, setAttestationNote] = useState("")

  // Step checklists state persisted per assignment
  const [checkedSteps, setCheckedSteps] = useState<Record<string, Record<number, boolean>>>({})
  const [busy, setBusy] = useState(false)

  // My tests queue query
  const myTestsQuery = useQuery({
    queryKey: ["my-tests", org?.id],
    queryFn: () => api.getMyTests(org?.id),
    staleTime: 30_000,
    enabled: !!org,
  })

  // Selected assignment workspace query
  const workspaceQuery = useQuery({
    queryKey: ["assignment-workspace", selectedAssignmentId],
    queryFn: () => api.getAssignmentWorkspace(selectedAssignmentId!),
    enabled: !!selectedAssignmentId,
    staleTime: 10_000,
    refetchInterval: (query) => {
      const ws = query.state.data as any
      return ws?.active_session?.status === "active" ? 5000 : false
    },
    refetchIntervalInBackground: false,
  })

  const tests = myTestsQuery.data || []

  function toggleStep(assignmentId: string, stepIdx: number) {
    setCheckedSteps(prev => ({
      ...prev,
      [assignmentId]: {
        ...(prev[assignmentId] || {}),
        [stepIdx]: !prev[assignmentId]?.[stepIdx]
      }
    }))
  }

  // Launch Staging: starts execution session and opens staging in new tab
  async function handleLaunchStaging(assignmentId: string, stagingOrigin?: string) {
    setBusy(true)
    try {
      const res = await api.startSession(assignmentId)
      toast.success("Execution session started. Single-use launch token issued.")
      // Update view to this assignment
      setSelectedAssignmentId(assignmentId)
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", assignmentId] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })

      // Open staging URL
      const origin = stagingOrigin || "http://localhost:4173"
      const url = res.launch_url || `${origin}/?acceptiq_session=${res.session.id}&token=${res.token}&acceptiq_api_url=${encodeURIComponent(window.location.origin)}`
      window.open(url, "_blank", "noopener,noreferrer")
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  // Handle confirming pass with human attestation
  async function handleConfirmPass(assignmentId: string, sessionId?: string) {
    setBusy(true)
    try {
      const current = await api.getAssignmentWorkspace(assignmentId)
      if (!sessionId || !current.pass_eligibility?.allowed || current.active_session?.id !== sessionId) {
        throw new Error(current.pass_eligibility?.reason || "Execution changed. Reload the workspace before attesting.")
      }
      if (current.item.min_assurance_level === "L1" && current.active_session.status === "active") {
        await api.submitSessionEvaluation(sessionId, "passed", attestationNote || "Human tester attested and confirmed pass.")
      }
      await api.updateAssignmentStatus(assignmentId, "passed", attestationNote || "Verified and confirmed by human tester.")
      toast.success("Scenario passed and human attestation recorded!")
      setAttestationDialogAssignment(null)
      setAttestationNote("")
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", assignmentId] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleSubmitEvidence(assignmentId: string, sessionId: string) {
    setBusy(true)
    try {
      const result = await api.submitSessionEvaluation(sessionId, "pending")
      toast.info(`Evidence submitted: ${result.verification_status}. ${result.reason}`)
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", assignmentId] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  // Handle reporting failure with automated defect creation
  async function handleSubmitFailure() {
    if (!failureDialogAssignment) return
    setBusy(true)
    try {
      const res = await api.reportAssignmentFailure(failureDialogAssignment.assignment.id, {
        title: failureTitle,
        description: failureDescription,
        severity: failureSeverity,
        repro_steps: failureReproSteps,
        actual_behavior: failureActual,
        expected_behavior: failureExpected,
        session_id: failureDialogAssignment.active_session?.id,
      })
      toast.success(`Defect saved: ${res.issue?.external_key || res.issue?.id || "Issue created"}. Check Issue Center for synchronization status.`)
      setFailureDialogAssignment(null)
      setFailureTitle("")
      setFailureDescription("")
      setFailureReproSteps("")
      setFailureActual("")
      setFailureExpected("")
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", failureDialogAssignment.assignment.id] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  // Handle blocking assignment
  async function handleSubmitBlocker() {
    if (!blockerDialogAssignment) return
    setBusy(true)
    try {
      await api.blockAssignment(blockerDialogAssignment.assignment.id, blockerCategory, blockerDescription)
      toast.success("Assignment marked as blocked and audit trail updated.")
      setBlockerDialogAssignment(null)
      setBlockerCategory("environment_down")
      setBlockerDescription("")
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", blockerDialogAssignment.assignment.id] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  // Reset scenario for re-execution
  async function handleResetAssignment(assignmentId: string) {
    setBusy(true)
    try {
      await api.updateAssignmentStatus(assignmentId, "in_progress", "Reset for fresh execution session.")
      toast.success("Scenario reset for re-execution.")
      await queryClient.invalidateQueries({ queryKey: ["assignment-workspace", assignmentId] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  // Compute 12 distinct execution states
  function getUnifiedExecutionState(assignment: any, session: any) {
    if (assignment.status === "blocked") return { label: "Blocked", color: "warning", desc: "Blocked by environment or prerequisite issue" }
    if (assignment.status === "passed") return { label: "Passed (Attested)", color: "positive", desc: "Human attested & evidence verified" }
    if (assignment.status === "failed") return { label: "Failed (Defect)", color: "danger", desc: "Defect logged and execution failed" }

    if (session) {
      if (session.status === "active") {
        if (session.consent_granted === false) return { label: "Consent Denied", color: "warning", desc: "Tester denied recording consent" }
        if (session.consent_granted === true) return { label: "Recording Active", color: "accent", desc: "DOM recording and live telemetry streaming" }
        return { label: "Session Active", color: "accent", desc: "Execution session running; awaiting consent" }
      }
      if (session.status === "submitted" || session.status === "completed") {
        if (session.verification_status === "verified") return { label: "Evaluation Verified", color: "positive", desc: "Evidence satisfied backend verification rules" }
        if (session.verification_status === "inconsistent") return { label: "Evaluation Inconsistent", color: "danger", desc: "Evidence contradicts expected requirement outcome" }
        if (session.verification_status === "insufficient") return { label: "Insufficient Evidence", color: "warning", desc: "Missing required assurance level events" }
        return { label: "Evidence Submitted", color: "neutral", desc: "Telemetry submitted for rule verification" }
      }
    }

    if (assignment.status === "ready_for_execution") return { label: "Ready for Execution", color: "neutral", desc: "Checklist published; ready to launch" }
    return { label: "Assigned", color: "neutral", desc: "Scenario assigned to tester" }
  }

  // Filter test items
  const filteredTests = tests.filter(({ assignment, item, release, project }: any) => {
    // Tab filter
    if (filter === "pending" && (assignment.status === "passed" || assignment.status === "failed" || assignment.status === "blocked")) return false
    if (filter === "passed" && assignment.status !== "passed") return false
    if (filter === "failed" && assignment.status !== "failed") return false
    if (filter === "blocked" && assignment.status !== "blocked") return false

    // Search filter
    if (searchTerm) {
      const q = searchTerm.toLowerCase()
      const matchKey = item.criterion_key?.toLowerCase().includes(q)
      const matchTitle = item.title?.toLowerCase().includes(q)
      const matchProj = project?.name?.toLowerCase().includes(q)
      const matchBuild = release?.build_id?.toLowerCase().includes(q)
      if (!matchKey && !matchTitle && !matchProj && !matchBuild) return false
    }
    return true
  })

  // Counts for pills
  const counts = {
    all: tests.length,
    pending: tests.filter((t: any) => !["passed", "failed", "blocked"].includes(t.assignment.status)).length,
    passed: tests.filter((t: any) => t.assignment.status === "passed").length,
    failed: tests.filter((t: any) => t.assignment.status === "failed").length,
    blocked: tests.filter((t: any) => t.assignment.status === "blocked").length,
  }

  // ==========================================
  // DETAILED ASSIGNMENT VIEW
  // ==========================================
  if (selectedAssignmentId && workspaceQuery.data) {
    const ws = workspaceQuery.data
    const { assignment, item, release, project, source_requirement, issues } = ws
    const active_session = ws.active_session || ws.sessions?.[0] || null
    const stepsMap = checkedSteps[assignment.id] || {}
    const checkedCount = item.steps ? item.steps.filter((_: any, idx: number) => stepsMap[idx]).length : 0
    const totalSteps = item.steps ? item.steps.length : 0

    const executionState = getUnifiedExecutionState(assignment, active_session)
    const verificationStatus = active_session?.verification_status || "no_evidence"
    const isVerificationInconsistent = verificationStatus === "inconsistent"
    const passGate = ws.pass_eligibility
    const canAttest = passGate?.allowed === true

    return (
      <div className="tester-workspace-detail space-y-6">
        {/* Navigation Breadcrumb */}
        <div className="detail-top-nav">
          <Link
            to="/app/tester-workspace"
            className="button secondary compact"
            onClick={() => setSelectedAssignmentId(null)}
          >
            <ArrowLeft size={14} /> Back to My Queue
          </Link>
          <span className="breadcrumb-trail text-muted">
            Tester Queue / {project?.name} ({release?.build_id}) / <b>{item.criterion_key}</b>
          </span>
        </div>

        {/* Header Hero */}
        <div className="detail-header panel">
          <div className="detail-header-left">
            <div className="badge-row">
              <span className="mono badge neutral font-bold">{item.criterion_key}</span>
              <span className={`badge ${executionState.color}`}>
                {executionState.label}
              </span>
              <span className="badge neutral font-mono">
                {item.min_assurance_level || "L3"} Required
              </span>
              <span className="badge neutral">
                Build: {release?.build_id} ({release?.environment || "staging"})
              </span>
            </div>
            <h1 className="detail-title">{item.title}</h1>
            <p className="detail-purpose">{item.purpose}</p>
          </div>

          <div className="detail-header-right">
            <button
              className="button positive"
              onClick={() => handleLaunchStaging(assignment.id, project?.staging_origin)}
              disabled={busy}
            >
              <Play size={16} /> Launch Staging App
            </button>
          </div>
        </div>

        {/* 2-Column Responsive Execution Layout */}
        <div className="tester-two-col-layout">
          {/* LEFT COLUMN: Specification, BRD Grounding & Checklist */}
          <div className="tester-left-col space-y-5">
            {/* Grounded Source Requirement from BRD */}
            <div className="panel specification-card">
              <div className="panel-title-row">
                <FileText size={18} className="text-primary" />
                <h3>Grounded Source Requirement</h3>
              </div>
              {source_requirement ? (
                <div className="brd-quote-box">
                  <div className="brd-quote-header">
                    <span className="badge neutral">{source_requirement.category || "Functional"}</span>
                    <span className="badge neutral">{source_requirement.is_mandatory ? "Mandatory" : "Optional"}</span>
                    {source_requirement.source_location && (
                      <span className="text-muted text-xs">Section {source_requirement.source_location}</span>
                    )}
                  </div>
                  <blockquote className="brd-quote-text">
                    "{source_requirement.source_excerpt || source_requirement.criterion_text || item.expected_outcome}"
                  </blockquote>
                  {source_requirement.summary && (
                    <p className="brd-summary-text text-sm text-muted mt-2">{source_requirement.summary}</p>
                  )}
                </div>
              ) : (
                <div className="brd-quote-box">
                  <p className="text-sm"><b>Expected Business Outcome:</b> {item.expected_outcome}</p>
                </div>
              )}
            </div>

            {/* Test Preconditions and Boundary Conditions */}
            <div className="panel preconditions-card">
              <div className="panel-title-row">
                <Layers size={18} className="text-primary" />
                <h3>Preconditions & Boundary Test Matrix</h3>
              </div>
              <div className="preconditions-body space-y-3">
                <div className="boundary-grid">
                  <div className="boundary-card positive-boundary">
                    <b>Scenario Preconditions</b>
                    <p className="text-xs">{item.preconditions || "Preconditions have not been specified."}</p>
                  </div>
                  <div className="boundary-card negative-boundary">
                    <b>Boundary Conditions</b>
                    <p className="text-xs">{item.boundary_case || "Boundary conditions have not been specified."}</p>
                  </div>
                </div>

                <div className="staging-endpoint-box">
                  <span className="text-xs text-muted">Staging Target URL:</span>
                  <div className="mono text-xs staging-url">
                    {project?.staging_origin || "No staging environment configured"}
                  </div>
                </div>
              </div>
            </div>

            {/* Interactive Execution Checklist */}
            <div className="panel checklist-card">
              <div className="panel-title-row justify-between">
                <div className="flex items-center gap-2">
                  <CheckSquare size={18} className="text-primary" />
                  <h3>Interactive Execution Checklist</h3>
                </div>
                <span className="text-xs text-muted font-mono">
                  {checkedCount} / {totalSteps} Completed
                </span>
              </div>

              <div className="steps-container space-y-2 mt-3">
                {item.steps?.map((step: string, sIdx: number) => {
                  const isChecked = !!stepsMap[sIdx]
                  return (
                    <label
                      key={sIdx}
                      className={`checklist-step-row ${isChecked ? "completed" : ""}`}
                    >
                      <input
                        type="checkbox"
                        checked={isChecked}
                        onChange={() => toggleStep(assignment.id, sIdx)}
                      />
                      <span className="step-text">{step}</span>
                    </label>
                  )
                })}
              </div>

              <div className="expected-callout mt-4">
                <b>Expected Acceptance Behavior:</b>
                <p className="text-xs mt-1">{item.expected_outcome}</p>
              </div>
            </div>
          </div>

          {/* RIGHT COLUMN: Active Session, Evidence Verification & Human Gate */}
          <div className="tester-right-col space-y-5">
            {/* Live Session Controller Card */}
            <div className={`panel session-controller-card ${active_session ? "session-active" : ""}`}>
              <div className="panel-title-row justify-between">
                <div className="flex items-center gap-2">
                  <span className={`live-pulse-dot ${active_session ? "active" : ""}`} />
                  <h3>{active_session ? `Execution Session: ${active_session.status}` : "Staging Launch Control"}</h3>
                </div>
                {active_session && (
                  <span className="badge neutral compact">{active_session.status}</span>
                )}
              </div>

              {active_session ? (
                <div className="active-session-details space-y-3 mt-2">
                  <div className="session-id-row">
                    <span className="text-xs text-muted">Session ID:</span>
                    <span className="mono text-xs font-bold">{active_session.id}</span>
                  </div>

                  <div className="token-status-banner">
                    <div className="flex items-center gap-2">
                      <ShieldCheck size={16} className="text-primary" />
                      <span className="text-xs">
                        Single-Use Launch Token: <b>{active_session.launch_token_consumed_at ? "Exchanged & Consumed" : "Not exchanged"}</b>
                      </span>
                    </div>
                  </div>

                  <div className="session-action-buttons">
                    {item.min_assurance_level !== "L1" && active_session.status === "active" && (
                      <button className="button secondary compact" disabled={busy}
                        onClick={() => handleSubmitEvidence(assignment.id, active_session.id)}>
                        Submit Evidence for Verification
                      </button>
                    )}
                    <button
                      className="button secondary compact"
                      onClick={() => handleLaunchStaging(assignment.id, project?.staging_origin)}
                      disabled={busy}
                    >
                      <Play size={13} /> Reopen Staging App
                    </button>
                    <Link
                      to="/app/evidence/$sessionId"
                      params={{ sessionId: active_session.id }}
                      className="button secondary compact"
                    >
                      <Eye size={13} /> Open Evidence Inspector
                    </Link>
                  </div>
                </div>
              ) : (
                <div className="no-session-prompt mt-2 space-y-3">
                  <p className="text-xs text-muted">
                    No active session. Launching staging issues a single-use launch token, initiates DOM telemetry recording, and correlates authenticated backend outcomes.
                  </p>
                  <button
                    className="button positive full-width"
                    onClick={() => handleLaunchStaging(assignment.id, project?.staging_origin)}
                    disabled={busy}
                  >
                    <Play size={15} /> Start Execution Session & Launch Staging
                  </button>
                </div>
              )}
            </div>

            {/* Evidence Verification Engine Card */}
            <div className="panel evidence-verification-card">
              <div className="panel-title-row justify-between">
                <div className="flex items-center gap-2">
                  <ShieldAlert size={18} className="text-primary" />
                  <h3>Automated Evidence Verification</h3>
                </div>
                <span className={`badge ${
                  verificationStatus === "verified" ? "positive" :
                  verificationStatus === "inconsistent" ? "danger" :
                  verificationStatus === "insufficient" ? "warning" : "neutral"
                }`}>
                  {verificationStatus.toUpperCase()}
                </span>
              </div>

              {/* Real-Time Telemetry Counters */}
              <div className="telemetry-counter-grid mt-3">
                <div className="counter-item">
                  <span className="counter-val">{ws.active_session_events?.filter((e: any) => e.source === "browser_rrweb" || e.event_type === "rrweb.batch_recorded").length || 0}</span>
                  <span className="counter-lbl">Recording Batches</span>
                </div>
                <div className="counter-item">
                  <span className="counter-val">{ws.active_session_events?.filter((e: any) => e.trust_tier === "browser_untrusted" && e.source !== "browser_rrweb" && e.event_type !== "rrweb.batch_recorded").length || 0}</span>
                  <span className="counter-lbl">Browser Events</span>
                </div>
                <div className="counter-item">
                  <span className="counter-val">{ws.active_session_artifacts?.length || 0}</span>
                  <span className="counter-lbl">Artifacts</span>
                </div>
                <div className="counter-item">
                  <span className="counter-val">{ws.active_session_events?.filter((e: any) => e.trust_tier === "authenticated_backend").length || 0}</span>
                  <span className="counter-lbl">Backend Outcomes</span>
                </div>
              </div>

              {/* Verification Assessment Banner */}
              <div className="verification-assessment-box mt-4">
                {verificationStatus === "verified" && (
                  <div className="notice positive">
                    <CheckCircle2 size={16} />
                    <div>
                      <b>Evidence Assessment ({active_session?.achieved_assurance_level}):</b>
                      <p className="text-xs mt-0.5">
                        {active_session?.verification_reason}
                      </p>
                    </div>
                  </div>
                )}

                {verificationStatus === "inconsistent" && (
                  <div className="notice danger">
                    <AlertTriangle size={16} />
                    <div>
                      <b>Contradiction / Defect Detected:</b>
                      <p className="text-xs mt-0.5">
                        {active_session?.verification_reason || "Observed outcome contradicts expected business requirement."}
                      </p>
                    </div>
                  </div>
                )}

                {verificationStatus === "insufficient" && (
                  <div className="notice warning">
                    <AlertTriangle size={16} />
                    <div>
                      <b>Insufficient Evidence:</b>
                      <p className="text-xs mt-0.5">
                        {active_session?.verification_reason || `Required ${item.min_assurance_level} backend outcome has not been received.`}
                      </p>
                    </div>
                  </div>
                )}

                {verificationStatus === "no_evidence" && (
                  <div className="notice neutral">
                    <Info size={16} />
                    <div>
                      <b>No Evidence Recorded:</b>
                      <p className="text-xs mt-0.5">
                        {active_session?.verification_reason || `Complete this scenario using its required ${item.min_assurance_level} evidence policy.`}
                      </p>
                    </div>
                  </div>
                )}
              </div>
            </div>

            {/* Human Decision & Attestation Panel (Decoupled Authority) */}
            <div className="panel human-decision-card">
              <div className="panel-title-row">
                <Sparkles size={18} className="text-primary" />
                <h3>Human Decision & Sign-Off Gate</h3>
              </div>
              <p className="text-xs text-muted mt-1">
                Record your own observed result. A pass requires the configured evidence policy; evidence assessment does not replace your judgment.
              </p>

              {isVerificationInconsistent && (
                <div className="notice warning mt-3">
                  <AlertCircle size={14} />
                  <span className="text-xs">
                    <b>Pass Sign-Off Blocked:</b> Contradictory evidence detected. File a defect report or re-execute on a corrected build.
                  </span>
                </div>
              )}

              {!canAttest && <p className="text-xs mt-3" role="status">{passGate?.reason || "Checking pass eligibility…"}</p>}

              <div className="decision-actions-grid mt-4">
                {/* Confirm Pass & Attest Button */}
                <button
                  className="button positive"
                  onClick={() => setAttestationDialogAssignment(ws)}
                  disabled={busy || !canAttest || assignment.status === "passed"}
                  title={passGate?.reason}
                >
                  <CheckCircle2 size={16} /> Confirm Pass & Attest
                </button>

                {/* Report Defect / Failure Button */}
                <button
                  className="button danger"
                  onClick={() => {
                    setFailureDialogAssignment(ws)
                    setFailureTitle(`[${item.criterion_key}] ${item.title}`)
                    setFailureDescription("")
                    setFailureActual(active_session?.verification_reason || "")
                    setFailureExpected(item.expected_outcome || "")
                    setFailureReproSteps((item.steps || []).map((step: string, index: number) => `${index + 1}. ${step}`).join("\n"))
                  }}
                  disabled={busy || (assignment.status === "failed" && (issues?.length || 0) > 0)}
                >
                  <XCircle size={16} /> Report Defect
                </button>

                {/* Report Blocker Button */}
                <button
                  className="button secondary warning"
                  onClick={() => setBlockerDialogAssignment(ws)}
                  disabled={busy || assignment.status === "blocked"}
                >
                  <Ban size={16} /> Report Blocker
                </button>

                {/* Reset / Retest Scenario */}
                <button
                  className="button secondary"
                  onClick={() => handleResetAssignment(assignment.id)}
                  disabled={busy}
                >
                  <RotateCcw size={14} /> Reset for Retest
                </button>
              </div>
            </div>

            {/* Past Execution Sessions and Issues Summary */}
            {issues && issues.length > 0 && (
              <div className="panel issues-card">
                <div className="panel-title-row">
                  <AlertTriangle size={16} className="text-danger" />
                  <h4>Linked Defects & Issues ({issues.length})</h4>
                </div>
                <div className="issues-list space-y-2 mt-2">
                  {issues.map((iss: any) => (
                    <div key={iss.id} className="issue-row">
                      <span className="mono badge danger compact">{iss.key}</span>
                      <span className="text-xs font-semibold">{iss.title}</span>
                      <span className="badge neutral compact ml-auto">{iss.status}</span>
                      {iss.jira_issue_id && (
                        <span className="badge neutral compact font-mono">Jira: {iss.jira_issue_id}</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* ======================================================= */}
        {/* MODALS */}
        {/* ======================================================= */}

        {/* 1. Confirm Pass & Human Attestation Dialog */}
        <Dialog open={!!attestationDialogAssignment} onOpenChange={open => !open && setAttestationDialogAssignment(null)}>
          <DialogContent className="app-dialog">
            <DialogHeader>
              <DialogTitle>Attest and Confirm Scenario Pass</DialogTitle>
              <DialogDescription>
                Confirm that you personally executed this scenario on build {release?.build_id} and verified the business outcome.
              </DialogDescription>
            </DialogHeader>
            <div className="form-grid">
              <div className="notice positive">
                <ShieldCheck size={16} />
                <span className="text-xs">
                  {passGate?.reason || "Pass eligibility is unavailable. Reload the workspace."}
                </span>
              </div>
              <label className="full-width">
                Tester Attestation Notes
                <textarea
                  value={attestationNote}
                  onChange={e => setAttestationNote(e.target.value)}
                  rows={3}
                  placeholder="Describe what you personally observed on this build."
                />
              </label>
              <DialogFooter>
                <button className="button secondary" onClick={() => setAttestationDialogAssignment(null)}>Cancel</button>
                <button
                  className="button positive"
                  onClick={() => handleConfirmPass(assignment.id, active_session?.id)}
                  disabled={busy || !canAttest}
                >
                  Sign & Attest Pass
                </button>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>

        {/* 2. Report Defect / Failure Dialog */}
        <Dialog open={!!failureDialogAssignment} onOpenChange={open => !open && setFailureDialogAssignment(null)}>
          <DialogContent className="app-dialog modal-lg">
            <DialogHeader>
              <DialogTitle>Report Defect / Test Failure</DialogTitle>
              <DialogDescription>
                Records test failure, creates a defect linked to release {release?.build_id}, and synchronizes with the Jira sandbox.
              </DialogDescription>
            </DialogHeader>
            <div className="form-grid">
              <label className="full-width">
                Defect Title
                <input
                  type="text"
                  value={failureTitle}
                  onChange={e => setFailureTitle(e.target.value)}
                  required
                />
              </label>

              <label>
                Severity
                <select
                  value={failureSeverity}
                  onChange={e => setFailureSeverity(e.target.value)}
                >
                  <option value="blocker">Blocker (Prevents sign-off)</option>
                  <option value="critical">Critical (Core business logic defect)</option>
                  <option value="major">Major (Significant boundary failure)</option>
                  <option value="minor">Minor (Cosmetic / Low impact)</option>
                </select>
              </label>

              <label className="full-width">
                Observed Summary & Impact
                <textarea
                  value={failureDescription}
                  onChange={e => setFailureDescription(e.target.value)}
                  rows={2}
                  required
                />
              </label>

              <label className="full-width">
                Reproduction Steps
                <textarea
                  value={failureReproSteps}
                  onChange={e => setFailureReproSteps(e.target.value)}
                  rows={3}
                />
              </label>

              <div className="form-two-col">
                <label>
                  Actual Observed Outcome
                  <textarea
                    value={failureActual}
                    onChange={e => setFailureActual(e.target.value)}
                    rows={2}
                  />
                </label>
                <label>
                  Expected Business Outcome
                  <textarea
                    value={failureExpected}
                    onChange={e => setFailureExpected(e.target.value)}
                    rows={2}
                  />
                </label>
              </div>

              <DialogFooter>
                <button className="button secondary" onClick={() => setFailureDialogAssignment(null)}>Cancel</button>
                <button
                  className="button danger"
                  onClick={handleSubmitFailure}
                  disabled={busy || !failureTitle.trim() || !failureDescription.trim()}
                >
                  Submit Defect & Mark Failed
                </button>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>

        {/* 3. Report Blocker Dialog */}
        <Dialog open={!!blockerDialogAssignment} onOpenChange={open => !open && setBlockerDialogAssignment(null)}>
          <DialogContent className="app-dialog">
            <DialogHeader>
              <DialogTitle>Report Execution Blocker</DialogTitle>
              <DialogDescription>
                Specify the environmental or prerequisite barrier preventing execution on staging.
              </DialogDescription>
            </DialogHeader>
            <div className="form-grid">
              <label>
                Blocker Category
                <select
                  value={blockerCategory}
                  onChange={e => setBlockerCategory(e.target.value)}
                >
                  <option value="environment_down">Environment Down / 502 Bad Gateway</option>
                  <option value="credentials_missing">Test Credentials Missing / Expired</option>
                  <option value="data_unavailable">Required Test Data Unavailable</option>
                  <option value="prerequisite_incomplete">Prerequisite Service Incomplete</option>
                  <option value="other">Other Environmental Issue</option>
                </select>
              </label>

              <label className="full-width">
                Blocker Description & Details
                <textarea
                  value={blockerDescription}
                  onChange={e => setBlockerDescription(e.target.value)}
                  rows={3}
                  placeholder="Payment gateway sandbox unreachable; cannot complete checkout steps..."
                  required
                />
              </label>

              <DialogFooter>
                <button className="button secondary" onClick={() => setBlockerDialogAssignment(null)}>Cancel</button>
                <button
                  className="button warning"
                  onClick={handleSubmitBlocker}
                  disabled={busy || !blockerDescription.trim()}
                >
                  Mark Scenario Blocked
                </button>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>
      </div>
    )
  }

  // ==========================================
  // QUEUE VIEW (MY ASSIGNED TESTS)
  // ==========================================
  return (
    <div className="tester-workspace space-y-6">
      {/* Top Header */}
      <div className="page-heading">
        <div>
          <span className="eyebrow">Workspace / Tester Queue</span>
          <h1>My Assigned Tests</h1>
          <p>Execute your assigned scenarios on staging, stream DOM evidence, and confirm business outcomes.</p>
        </div>
      </div>

      {/* Filter and Search Bar */}
      <div className="queue-filter-bar panel">
        <div className="filter-pills">
          <button
            className={`pill-btn ${filter === "all" ? "active" : ""}`}
            onClick={() => setFilter("all")}
          >
            All <span className="pill-count">{counts.all}</span>
          </button>
          <button
            className={`pill-btn ${filter === "pending" ? "active" : ""}`}
            onClick={() => setFilter("pending")}
          >
            Pending / In Progress <span className="pill-count">{counts.pending}</span>
          </button>
          <button
            className={`pill-btn ${filter === "passed" ? "active" : ""}`}
            onClick={() => setFilter("passed")}
          >
            Passed <span className="pill-count">{counts.passed}</span>
          </button>
          <button
            className={`pill-btn ${filter === "failed" ? "active" : ""}`}
            onClick={() => setFilter("failed")}
          >
            Failed <span className="pill-count">{counts.failed}</span>
          </button>
          <button
            className={`pill-btn ${filter === "blocked" ? "active" : ""}`}
            onClick={() => setFilter("blocked")}
          >
            Blocked <span className="pill-count">{counts.blocked}</span>
          </button>
        </div>

        <div className="search-input-wrap">
          <input
            type="text"
            placeholder="Search scenario key, title, project..."
            value={searchTerm}
            onChange={e => setSearchTerm(e.target.value)}
            className="search-input"
          />
        </div>
      </div>

      {/* Grid of Test Cards */}
      {filteredTests.length === 0 ? (
        <Empty title="No tests match your filter">
          <p>When project managers assign scenarios to your account, they will appear here.</p>
        </Empty>
      ) : (
        <div className="tester-grid">
          {filteredTests.map(({ assignment, item, release, project }: any) => {
            const stepsMap = checkedSteps[assignment.id] || {}
            return (
              <div className="test-card panel" key={assignment.id}>
                <div className="test-card-top">
                  <span className="mono badge neutral font-bold">{item.criterion_key}</span>
                  <span className="badge neutral">{project?.name} ({release?.build_id})</span>
                  <span className="badge neutral font-mono">{item.min_assurance_level || "L3"}</span>
                  <span className={`badge ${
                    assignment.status === "passed" ? "positive" :
                    assignment.status === "failed" ? "danger" :
                    assignment.status === "blocked" ? "warning" : "neutral"
                  }`}>
                    {assignment.status}
                  </span>
                </div>

                <h3>{item.title}</h3>
                <p className="scenario-purpose">{item.purpose}</p>

                <div className="test-instructions">
                  <b>Execution Checklist:</b>
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem", marginTop: "0.35rem" }}>
                    {item.steps?.map((step: string, sIdx: number) => (
                      <label key={sIdx} style={{ display: "flex", alignItems: "flex-start", gap: "0.5rem", fontSize: "0.85rem", cursor: "pointer" }}>
                        <input
                          type="checkbox"
                          checked={!!stepsMap[sIdx]}
                          onChange={() => toggleStep(assignment.id, sIdx)}
                          style={{ marginTop: "3px" }}
                        />
                        <span style={{ textDecoration: stepsMap[sIdx] ? "line-through" : "none", opacity: stepsMap[sIdx] ? 0.7 : 1 }}>
                          {step}
                        </span>
                      </label>
                    ))}
                  </div>
                </div>

                <div className="expected-box">
                  <b>Expected Business Outcome:</b>
                  <p>{item.expected_outcome}</p>
                </div>

                <div className="test-actions">
                  <Link
                    to="/app/tester-workspace/$assignmentId"
                    params={{ assignmentId: assignment.id }}
                    className="button secondary compact"
                    onClick={() => setSelectedAssignmentId(assignment.id)}
                  >
                    Open Workspace <ArrowRight size={13} />
                  </Link>

                  <button
                    className="button compact positive"
                    onClick={() => handleLaunchStaging(assignment.id, project?.staging_origin)}
                    disabled={busy}
                  >
                    <Play size={13} /> Launch Staging
                  </button>
                </div>

                {assignment.notes && (
                  <div className="notice warning" style={{ marginTop: "0.5rem", fontSize: "0.8rem" }}>
                    <small><b>Notes:</b> {assignment.notes}</small>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
