import { useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useParams, Link } from "@tanstack/react-router"
import { api, errorMessage } from "../lib/api"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Label } from "../components/ui/label"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "../components/ui/card"
import { Alert, AlertTitle, AlertDescription } from "../components/ui/alert"

export function SignOffCenter() {
  const { releaseId } = useParams({ strict: false }) as { releaseId: string }
  const queryClient = useQueryClient()
  const [actionError, setActionError] = useState<string | null>(null)
  
  // Forms
  const [statement, setStatement] = useState("I formally approve this release for production deployment. All acceptance criteria and verified evidence have been reviewed and accepted.")
  const [rejectionReason, setRejectionReason] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [actionTab, setActionTab] = useState<"approve" | "reject">("approve")

  const releaseQuery = useQuery({
    queryKey: ["release", releaseId],
    queryFn: () => api.getRelease(releaseId),
    enabled: !!releaseId,
    staleTime: 30_000,
  })
  const readinessQuery = useQuery({
    queryKey: ["readiness", releaseId],
    queryFn: () => api.getReadiness(releaseId),
    enabled: !!releaseId,
    staleTime: 15_000,
  })
  const approvalQuery = useQuery({
    queryKey: ["approval", releaseId],
    queryFn: () => api.getApproval(releaseId),
    enabled: !!releaseId,
    staleTime: 30_000,
  })

  const release = releaseQuery.data
  const readiness = readinessQuery.data
  const approval = approvalQuery.data
  const loading = releaseQuery.isPending || readinessQuery.isPending
  const queryErr = releaseQuery.error || readinessQuery.error || approvalQuery.error
  const error = actionError || (queryErr ? errorMessage(queryErr) : null)

  const loadData = async () => {
    setActionError(null)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["release", releaseId] }),
      queryClient.invalidateQueries({ queryKey: ["readiness", releaseId] }),
      queryClient.invalidateQueries({ queryKey: ["approval", releaseId] }),
      queryClient.invalidateQueries({ queryKey: ["metrics", releaseId] }),
    ])
  }

  const handleSignOff = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!statement.trim()) return

    try {
      setSubmitting(true)
      setActionError(null)
      await api.submitSignOff(releaseId, statement)
      await loadData()
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const handleReject = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rejectionReason.trim()) return

    try {
      setSubmitting(true)
      setActionError(null)
      await api.submitRejection(releaseId, rejectionReason)
      await loadData()
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  if (loading && !release) {
    return (
      <div className="p-8 flex items-center justify-center min-h-[400px]">
        <div className="flex flex-col items-center gap-2">
          <div className="w-8 h-8 border-4 border-indigo-600 border-t-transparent rounded-full animate-spin" />
          <p className="text-sm text-slate-500">Loading Sign-Off Center...</p>
        </div>
      </div>
    )
  }

  const isApproved = release?.status === "approved" || approval?.action === "approved"
  const isRejected = release?.status === "rejected" || approval?.action === "rejected"
  const isReady = readiness?.is_ready ?? false
  const blockers = readiness?.blockers ?? []
  const metrics = readiness?.metrics ?? {}

  return (
    <div className="container max-w-6xl mx-auto py-8 px-4 space-y-6">
      {/* Top Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b pb-4">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight">Sign-Off Center</h1>
            <Badge variant="outline" className="font-mono">{release?.build_id}</Badge>
            {isApproved && (
              <Badge className="bg-emerald-100 text-emerald-900 dark:bg-emerald-950/80 dark:text-emerald-100 border-emerald-500/50">
                Approved for Release
              </Badge>
            )}
            {isRejected && (
              <Badge className="bg-rose-100 text-rose-900 dark:bg-rose-950/80 dark:text-rose-100 border-rose-500/50">
                Release Rejected
              </Badge>
            )}
            {!isApproved && !isRejected && (
              <Badge variant={isReady ? "default" : "secondary"}>
                {isReady ? "Gates Passed • Ready for Sign-Off" : "Blocked by Gates"}
              </Badge>
            )}
            {(release?.is_demo_fixture || approval?.is_demo_fixture) && (
              <Badge className="bg-amber-500/20 text-amber-800 dark:text-amber-300 border-amber-500/40 font-mono text-xs font-bold tracking-wide">
                [DEMONSTRATION FIXTURE — ILLUSTRATIVE DATA]
              </Badge>
            )}
          </div>
          <p className="text-sm text-slate-700 dark:text-slate-300 mt-1">
            Deterministic readiness verification, business owner approval boundary, and tamper-evident audit certification.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Link to="/app/releases/$releaseId" params={{ releaseId }}>
            <Button variant="outline" size="sm">Return to Release</Button>
          </Link>
          <Link to="/app/releases/$releaseId/issues" params={{ releaseId }}>
            <Button variant="outline" size="sm">Jira Issue Center</Button>
          </Link>
        </div>
      </div>

      {/* Demo Fixture Alert Banner */}
      {(release?.is_demo_fixture || approval?.is_demo_fixture) && (
        <Alert className="bg-amber-500/10 border-amber-500/30 text-amber-900 dark:text-amber-200">
          <AlertTitle className="font-semibold flex items-center gap-2">
            <span>Synthetic Demonstration Provenance</span>
          </AlertTitle>
          <AlertDescription className="text-xs">
            This release cycle and approval certificate belong to an isolated demonstration fixture. Approvals and audit records are synthetic and intended solely for platform evaluation.
          </AlertDescription>
        </Alert>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertTitle>Action Error</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {/* Signed Certificate Card (if approved) */}
      {isApproved && approval && (
        <Card className="border-emerald-500/30 bg-emerald-50/40 dark:bg-emerald-950/20">
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="text-xl text-emerald-950 dark:text-emerald-100 flex items-center gap-2">
                  <span>✓</span> Official Release Approval Certificate
                </CardTitle>
                <CardDescription className="text-emerald-800 dark:text-emerald-300">
                  Authorized by business owner. Integrity anchored via canonical audit digest.
                </CardDescription>
              </div>
              <Badge className="bg-emerald-700 text-white font-mono">VERIFIED INTEGRITY DIGEST</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="p-4 bg-white dark:bg-slate-900 rounded-lg border border-emerald-200 dark:border-emerald-900 space-y-3">
              <p className="text-sm italic text-slate-800 dark:text-slate-200">
                "{approval.statement}"
              </p>
              <div className="flex flex-wrap items-center justify-between text-xs text-slate-600 dark:text-slate-300 pt-2 border-t gap-2">
                <span>Authorized at: {new Date(approval.created_at).toUTCString()}</span>
                <span className="font-mono break-all text-xs">
                  SHA-256 Integrity Digest: <strong className="text-slate-900 dark:text-slate-100 break-all">{approval.canonical_digest}</strong>
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-2">
              <a
                href={`/api/v1/releases/${releaseId}/audit-report.pdf`}
                target="_blank"
                rel="noreferrer"
              >
                <Button className="bg-emerald-700 hover:bg-emerald-800 text-white font-semibold">
                  Download PDF Audit Report
                </Button>
              </a>
              <a
                href={`/api/v1/releases/${releaseId}/audit-report.json`}
                target="_blank"
                rel="noreferrer"
              >
                <Button variant="outline">
                  Download Canonical JSON Audit
                </Button>
              </a>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Rejection Notice (if rejected) */}
      {isRejected && approval && (
        <Alert variant="destructive">
          <AlertTitle className="font-bold">Release Rejected by Business Owner</AlertTitle>
          <AlertDescription className="mt-1">
            Reason: "{approval.statement}"
            <br />
            The release has been returned to review. Please address the defects or regressions and register a new build.
          </AlertDescription>
        </Alert>
      )}

      {/* Readiness Gates Grid */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Card className="p-4">
          <span className="text-xs text-slate-600 dark:text-slate-400">Mandatory Items Passed</span>
          <p className="text-2xl font-bold mt-1">
            {metrics.passed_mandatory ?? 0} / {metrics.mandatory_count ?? 0}
          </p>
          <span className="text-[11px] text-slate-600 dark:text-slate-400">Must be 100% to pass</span>
        </Card>

        <Card className="p-4">
          <span className="text-xs text-slate-600 dark:text-slate-400">Open Critical / Major Defects</span>
          <p className={`text-2xl font-bold mt-1 ${(metrics.critical_major_open ?? 0) > 0 ? "text-rose-600" : "text-emerald-600"}`}>
            {metrics.critical_major_open ?? 0}
          </p>
          <span className="text-[11px] text-slate-600 dark:text-slate-400">Must be 0 to pass</span>
        </Card>

        <Card className="p-4">
          <span className="text-xs text-slate-600 dark:text-slate-400">Total Checklist Items</span>
          <p className="text-2xl font-bold mt-1">
            {metrics.passed_total ?? 0} / {metrics.total_items ?? 0}
          </p>
          <span className="text-[11px] text-slate-600 dark:text-slate-400">Across all priority tiers</span>
        </Card>

        <Card className={`p-4 border ${isReady ? "border-emerald-500/40 bg-emerald-50/20" : "border-rose-500/40 bg-rose-50/20"}`}>
          <span className="text-xs text-slate-600 dark:text-slate-400">Readiness Gate</span>
          <p className={`text-xl font-bold mt-1 ${isReady ? "text-emerald-600" : "text-rose-600"}`}>
            {isReady ? "READY" : "BLOCKED"}
          </p>
          <span className="text-[11px] text-slate-600 dark:text-slate-400">{blockers.length} active blocker(s)</span>
        </Card>
      </div>

      {/* Blockers List (if any) */}
      {!isReady && blockers.length > 0 && (
        <Card className="border-rose-300 dark:border-rose-900">
          <CardHeader className="pb-3">
            <CardTitle className="text-base text-rose-700 dark:text-rose-400 flex items-center gap-2">
              <span>✕</span> Blocking Violations Preventing Sign-Off ({blockers.length})
            </CardTitle>
            <CardDescription>
              AcceptIQ deterministic policies require all items below to be resolved before sign-off can be authorized.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2 text-xs">
              {blockers.map((b: string, idx: number) => (
                <li key={idx} className="p-2.5 bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900 rounded text-rose-900 dark:text-rose-200 font-medium flex items-start gap-2">
                  <span className="text-rose-600 font-bold">•</span>
                  <span>{b}</span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {/* Human Business Owner Approval Action Panel */}
      {!isApproved && !isRejected && (
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-lg">Business Owner Authorization Boundary</CardTitle>
                <CardDescription>
                  Human business owner approval is strictly required. No AI or automated test can authorize a release.
                </CardDescription>
              </div>
              <div className="flex items-center gap-1 border p-1 rounded-md text-xs">
                <button
                  type="button"
                  disabled={!isReady}
                  onClick={() => setActionTab("approve")}
                  title={!isReady ? "Approve Release is disabled while readiness gate is blocked" : undefined}
                  className={`px-3 py-1 rounded font-medium transition ${
                    !isReady
                      ? "opacity-50 cursor-not-allowed bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-400"
                      : actionTab === "approve"
                      ? "bg-indigo-600 text-white"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Approve Release {!isReady && "(Blocked)"}
                </button>
                <button
                  type="button"
                  onClick={() => setActionTab("reject")}
                  className={`px-3 py-1 rounded font-medium transition ${actionTab === "reject" ? "bg-rose-600 text-white" : "text-slate-600 hover:text-slate-900"}`}
                >
                  Reject Release
                </button>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            {actionTab === "approve" ? (
              <form onSubmit={handleSignOff} className="space-y-4">
                {!isReady && (
                  <div className="p-3 bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-800 rounded-lg text-rose-900 dark:text-rose-200 text-xs space-y-2">
                    <div className="flex items-center gap-2 font-bold text-rose-800 dark:text-rose-300">
                      <span>✕</span>
                      <span>Approve Release is Disabled — Readiness Blocked ({blockers.length} Active Blocker{blockers.length === 1 ? "" : "s"})</span>
                    </div>
                    <p className="text-rose-700 dark:text-rose-300">
                      Release approval cannot be authorized until all mandatory criteria pass and all blocking issues are resolved:
                    </p>
                    <ul className="list-disc pl-5 space-y-1 font-medium">
                      {blockers.map((b: string, i: number) => (
                        <li key={i}>{b}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="space-y-1.5">
                  <Label htmlFor="statement">Formal Approval Statement / Attestation</Label>
                  <textarea
                    id="statement"
                    rows={3}
                    value={statement}
                    onChange={(e) => setStatement(e.target.value)}
                    disabled={!isReady || submitting}
                    className="w-full px-3 py-2 text-sm border rounded-md bg-background resize-none disabled:opacity-50 disabled:bg-slate-50 dark:disabled:bg-slate-900"
                    placeholder={isReady ? "Enter approval statement..." : "Approval disabled until readiness blockers are resolved"}
                    required
                  />
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    This statement will be permanently recorded in the canonical audit report with your business owner authorization and SHA-256 digest.
                  </p>
                </div>

                <div className="pt-2">
                  <Button
                    type="submit"
                    disabled={submitting || !isReady}
                    className="bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {submitting ? "Signing & Generating Certificate..." : isReady ? "Confirm & Authorize Release" : "Sign-Off Blocked by Readiness Gate"}
                  </Button>
                </div>
              </form>
            ) : (
              <form onSubmit={handleReject} className="space-y-4">
                <div className="space-y-1.5">
                  <Label htmlFor="rejectionReason">Rejection Reason</Label>
                  <textarea
                    id="rejectionReason"
                    rows={3}
                    value={rejectionReason}
                    onChange={(e) => setRejectionReason(e.target.value)}
                    className="w-full px-3 py-2 text-sm border rounded-md bg-background resize-none"
                    placeholder="Describe reasons for rejecting this release..."
                    required
                  />
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    Rejection returns the release to review and alerts the QA lead and developers.
                  </p>
                </div>

                <div className="pt-2">
                  <Button
                    type="submit"
                    disabled={submitting || !rejectionReason.trim()}
                    variant="destructive"
                  >
                    {submitting ? "Rejecting..." : "Reject Release"}
                  </Button>
                </div>
              </form>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  )
}
