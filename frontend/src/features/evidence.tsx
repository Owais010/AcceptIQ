import { useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useParams, Link } from "@tanstack/react-router"
import { api, errorMessage } from "../lib/api"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "../components/ui/card"
import { Alert, AlertTitle, AlertDescription } from "../components/ui/alert"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs"
import { RRWebPlayerView } from "../components/RRWebPlayerView"

export function EvidenceInspector() {
  const { sessionId } = useParams({ strict: false }) as { sessionId: string }
  const queryClient = useQueryClient()
  const [evaluating, setEvaluating] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<"replay" | "timeline" | "artifacts" | "raw">("replay")

  const sessionQuery = useQuery({
    queryKey: ["session", sessionId],
    queryFn: () => api.get<any>(`/sessions/${sessionId}`),
    enabled: !!sessionId,
    staleTime: 30_000,
  })

  const data = sessionQuery.data
  const loading = sessionQuery.isPending
  const error = actionError || (sessionQuery.error ? errorMessage(sessionQuery.error) : null)

  const loadSession = async () => {
    setActionError(null)
    await sessionQuery.refetch()
  }

  const handleSubmitEvaluation = async () => {
    try {
      setEvaluating(true)
      setActionError(null)
      await api.post(`/sessions/${sessionId}/submit`, {})
      await queryClient.invalidateQueries({ queryKey: ["session", sessionId] })
      await queryClient.invalidateQueries({ queryKey: ["my-tests"] })
    } catch (err: any) {
      setActionError(err.message || "Failed to submit and evaluate session.")
    } finally {
      setEvaluating(false)
    }
  }

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (!files || files.length === 0) return

    const file = files[0]
    try {
      setUploading(true)
      setActionError(null)
      if (file.size > 4 * 1024 * 1024) {
        const signedRes = await api.post(`/sessions/${sessionId}/artifacts/signed-upload`, {
          filename: file.name,
          content_type: file.type || "application/octet-stream",
        })
        const signed = signedRes.data
        const putRes = await fetch(signed.upload_url, {
          method: "PUT",
          headers: { "Content-Type": file.type || "application/octet-stream" },
          body: file,
        })
        if (!putRes.ok) {
          throw new Error(`Direct storage upload failed (${putRes.status})`)
        }
        await api.post(`/sessions/${sessionId}/artifacts/complete-upload`, {
          filename: file.name,
          content_type: file.type || "application/octet-stream",
          storage_path: signed.storage_path,
        })
      } else {
        const formData = new FormData()
        formData.append("file", file)
        await api.post(`/sessions/${sessionId}/artifacts`, formData)
      }
      await loadSession()
    } catch (err: any) {
      setActionError(err.message || "Failed to upload artifact.")
    } finally {
      setUploading(false)
    }
  }

  if (loading && !data) {
    return (
      <div className="p-8 flex items-center justify-center min-h-[400px]">
        <div className="flex flex-col items-center gap-2">
          <div className="w-8 h-8 border-4 border-indigo-600 border-t-transparent rounded-full animate-spin" />
          <p className="text-sm text-slate-500">Loading evidence record...</p>
        </div>
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="p-8 max-w-2xl mx-auto">
        <Alert variant="destructive">
          <AlertTitle>Evidence Not Found</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
        <div className="mt-4">
          <Link to="/app/my-tests">
            <Button variant="outline">Back to My Tests</Button>
          </Link>
        </div>
      </div>
    )
  }

  const session = data?.session || {}
  const assignment = data?.assignment || {}
  const item = data?.item || {}
  const events = data?.events || []
  const artifacts = data?.artifacts || []

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "verified":
        return <Badge className="bg-emerald-100 text-emerald-900 dark:bg-emerald-950/80 dark:text-emerald-100 border-emerald-500/50">Verified</Badge>
      case "inconsistent":
        return <Badge className="bg-rose-100 text-rose-900 dark:bg-rose-950/80 dark:text-rose-100 border-rose-500/50">Contradictory / Defect</Badge>
      case "insufficient":
        return <Badge className="bg-amber-100 text-amber-900 dark:bg-amber-950/80 dark:text-amber-100 border-amber-500/50">Insufficient Evidence</Badge>
      case "no_evidence":
        return <Badge className="bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200 border-slate-500/30">No Evidence</Badge>
      default:
        return <Badge variant="outline">{status}</Badge>
    }
  }

  const getAssuranceBadge = (level: string) => {
    switch (level) {
      case "L4":
        return <Badge className="bg-purple-100 text-purple-900 dark:bg-purple-950/80 dark:text-purple-100 border-purple-500/50 font-mono font-semibold">L4 Trusted Backend</Badge>
      case "L3":
        return <Badge className="bg-blue-100 text-blue-900 dark:bg-blue-950/80 dark:text-blue-100 border-blue-500/50 font-mono font-semibold">L3 Consented Session</Badge>
      case "L2":
        return <Badge className="bg-cyan-100 text-cyan-900 dark:bg-cyan-950/80 dark:text-cyan-100 border-cyan-500/50 font-mono font-semibold">L2 Artifact Support</Badge>
      case "L1":
        return <Badge className="bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200 border-slate-500/30 font-mono font-semibold">L1 Self-Reported</Badge>
      default:
        return <Badge variant="outline">None</Badge>
    }
  }

  return (
    <div className="container max-w-7xl mx-auto py-8 px-4 space-y-6">
      {/* Top Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b pb-4">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight">Evidence Inspector</h1>
            {getStatusBadge(session.verification_status)}
            {getAssuranceBadge(session.achieved_assurance_level)}
            {session.is_demo_fixture && (
              <Badge className="bg-amber-500/20 text-amber-800 dark:text-amber-300 border-amber-500/40 font-mono text-xs font-bold tracking-wide">
                [DEMONSTRATION FIXTURE — ILLUSTRATIVE DATA]
              </Badge>
            )}
          </div>
          <p className="text-sm text-slate-600 dark:text-slate-300 mt-1">
            Session ID: <span className="font-mono text-xs break-all">{session.id}</span> • Build: <span className="font-mono text-xs font-semibold">{session.build_id}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {session.release_id && (
            <Link to="/app/releases/$releaseId" params={{ releaseId: session.release_id }}>
              <Button variant="outline" size="sm">Return to Release</Button>
            </Link>
          )}
          {data?.can_upload_artifacts && <Button
            size="sm"
            onClick={handleSubmitEvaluation}
            disabled={evaluating}
            className="bg-indigo-600 hover:bg-indigo-700 text-white"
          >
            {evaluating ? "Submitting..." : "Submit evidence for verification"}
          </Button>}
        </div>
      </div>

      {/* Demo Fixture Alert Banner */}
      {session.is_demo_fixture && (
        <Alert className="bg-amber-500/10 border-amber-500/30 text-amber-900 dark:text-amber-200">
          <AlertTitle className="font-semibold flex items-center gap-2">
            <span>Synthetic Demonstration Provenance</span>
          </AlertTitle>
          <AlertDescription className="text-xs">
            This evidence record belongs to an isolated demonstration fixture. Recorded sessions, events, and artifacts are synthetic and intended solely for platform evaluation.
          </AlertDescription>
        </Alert>
      )}

      {/* Two Column Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Side: Timeline and Events (7 cols) */}
        <div className="lg:col-span-7 space-y-6">
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-lg">Execution Evidence Feed</CardTitle>
                  <CardDescription>
                    Contextual browser actions, DOM events, and authenticated backend events.
                  </CardDescription>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={session.consent_given ? "default" : "secondary"}>
                    {session.consent_given ? "✓ Consented Session" : "No Consent"}
                  </Badge>
                </div>
              </div>
            </CardHeader>
            <CardContent>
              <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as any)}>
                <TabsList className="mb-4 flex flex-wrap h-auto gap-1">
                  <TabsTrigger value="replay">Session Replay</TabsTrigger>
                  <TabsTrigger value="timeline">Events ({events.length})</TabsTrigger>
                  <TabsTrigger value="artifacts">Artifacts ({artifacts.length})</TabsTrigger>
                  <TabsTrigger value="raw">Raw Inspection</TabsTrigger>
                </TabsList>

                <TabsContent value="replay">
                  <RRWebPlayerView sessionId={sessionId} />
                </TabsContent>

                <TabsContent value="timeline" className="space-y-4">
                  {events.length === 0 ? (
                    <div className="text-center py-10 border border-dashed rounded-lg">
                      <p className="text-sm text-slate-500">No events captured for this session yet.</p>
                      <p className="text-xs text-slate-400 mt-1">Events stream automatically from the staging app or SDK.</p>
                    </div>
                  ) : (
                    <div className="relative border-l border-slate-200 dark:border-slate-800 ml-4 pl-4 space-y-6">
                      {events.map((evt: any) => {
                        const isBackend = evt.trust_tier === "authenticated_backend"
                        return (
                          <div key={evt.id} className="relative group">
                            {/* Dot on timeline */}
                            <div className={`absolute -left-[23px] top-1.5 w-3 h-3 rounded-full border-2 bg-white dark:bg-slate-900 ${isBackend ? "border-purple-600 bg-purple-100" : "border-blue-500"}`} />
                            
                            <div className="bg-slate-50 dark:bg-slate-900/60 p-3.5 rounded-lg border border-slate-200 dark:border-slate-800 space-y-2">
                              <div className="flex items-center justify-between">
                                <div className="flex items-center gap-2">
                                  <span className="font-semibold text-sm">{evt.event_type}</span>
                                  <Badge variant="outline" className={`text-xs ${isBackend ? "text-purple-600 border-purple-300" : "text-blue-600 border-blue-300"}`}>
                                    {evt.trust_tier}
                                  </Badge>
                                </div>
                                <span className="text-xs text-slate-400 font-mono">
                                  {new Date(evt.occurred_at).toLocaleTimeString()}
                                </span>
                              </div>

                              {/* Payload Preview */}
                              <div className="bg-slate-100 dark:bg-slate-950 p-2.5 rounded text-xs font-mono overflow-x-auto text-slate-700 dark:text-slate-300">
                                <pre>{JSON.stringify(evt.payload, null, 2)}</pre>
                              </div>

                              <div className="flex items-center justify-between text-[11px] text-slate-400">
                                <span>Source: {evt.source}</span>
                                <span className="font-mono">Hash: {evt.hash?.slice(0, 16)}...</span>
                              </div>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </TabsContent>

                <TabsContent value="artifacts" className="space-y-4">
                  {error && <p role="alert">{error}</p>}
                  {data?.can_upload_artifacts && <div className="flex items-center justify-between p-3 bg-slate-50 dark:bg-slate-900/50 rounded-lg border">
                    <div>
                      <p className="text-sm font-medium">Attach Supporting Evidence</p>
                      <p className="text-xs text-slate-500">Screenshots, network HARs, or session dumps</p>
                    </div>
                    <div>
                      <input
                        type="file"
                        id="artifact-upload"
                        className="hidden"
                        onChange={handleFileUpload}
                        disabled={uploading}
                      />
                      <label htmlFor="artifact-upload">
                        <Button variant="outline" size="sm" asChild disabled={uploading}>
                          <span>{uploading ? "Uploading..." : "Upload File"}</span>
                        </Button>
                      </label>
                    </div>
                  </div>}

                  {artifacts.length === 0 ? (
                    <div className="text-center py-8 text-sm text-slate-500">
                      No artifacts uploaded for this session.
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-3">
                      {artifacts.map((art: any) => (
                        <div key={art.id} className="min-w-0 p-3 border rounded-lg space-y-2">
                          <div className="min-w-0 space-y-1 break-words">
                            <p className="text-sm font-medium">{art.filename}</p>
                            <p className="text-xs text-slate-400 font-mono break-all">
                              SHA256: {art.sha256}
                            </p>
                            <p className="text-xs text-slate-500">
                              {(art.file_size / 1024).toFixed(1)} KB • {art.content_type}
                            </p>
                          </div>
                          <div className="space-y-2">
                            {['image/png','image/jpeg','image/webp'].includes(art.content_type) &&
                              <details><summary>Preview screenshot</summary><img alt={art.filename} loading="lazy"
                                className="max-w-full" src={`/api/v1/artifacts/${art.id}/content?preview=true`}/></details>}
                            <a href={`/api/v1/artifacts/${art.id}/content`} download>Download artifact</a>
                            <p>{art.is_reviewed ? 'Reviewed' : 'Awaiting independent review'}</p>
                            {!art.is_reviewed && data?.can_review_artifacts && <Button size="sm" variant="outline" onClick={async () => {
                              try {
                                await api.post(`/artifacts/${art.id}/review`, {is_reviewed:true, review_notes:'Reviewed against the displayed requirement.'})
                                await loadSession()
                              } catch (err: any) { setActionError(err.response?.data?.detail || err.message) }
                            }}>Confirm independent review</Button>}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </TabsContent>

                <TabsContent value="raw">
                  <div className="bg-slate-950 text-slate-200 p-4 rounded-lg font-mono text-xs overflow-x-auto">
                    <pre>{JSON.stringify({ session, assignment, item, events, artifacts }, null, 2)}</pre>
                  </div>
                </TabsContent>
              </Tabs>
            </CardContent>
          </Card>
        </div>

        {/* Right Side: Verification Assessment & Rules (5 cols) */}
        <div className="lg:col-span-5 space-y-6">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-lg">Verification Assessment</CardTitle>
              <CardDescription>
                Deterministic evaluation against checklist item policy and rules.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              {/* Target Checklist Item */}
              <div className="p-3.5 bg-slate-50 dark:bg-slate-900/60 rounded-lg border space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-bold text-indigo-600 dark:text-indigo-400">
                    {item.criterion_key || "AC-ITEM"}
                  </span>
                  <Badge variant="outline">Policy: {item.min_assurance_level || "L3"}</Badge>
                </div>
                <p className="text-sm font-semibold">{item.title || "Checklist Item"}</p>
                <p className="text-xs text-slate-500">{item.expected_outcome || "Expected business outcome."}</p>
              </div>

              {/* Status Outcome Card */}
              {session.verification_status === "verified" && (
                <Alert className="bg-emerald-500/10 border-emerald-500/30 text-emerald-900 dark:text-emerald-200">
                  <AlertTitle className="font-bold flex items-center gap-2">
                    <span>✓</span> Verification Succeeded (Pass)
                  </AlertTitle>
                  <AlertDescription className="text-xs mt-1">
                    {session.verification_reason || "All deterministic criteria and assurance levels satisfied."}
                  </AlertDescription>
                </Alert>
              )}

              {session.verification_status === "inconsistent" && (
                <Alert className="bg-rose-500/10 border-rose-500/30 text-rose-900 dark:text-rose-200">
                  <AlertTitle className="font-bold flex items-center gap-2">
                    <span>⚠</span> Contradictory Outcome / Defect Detected
                  </AlertTitle>
                  <AlertDescription className="text-xs mt-1">
                    {session.verification_reason || "Observed backend attributes directly contradicted acceptance policy."}
                  </AlertDescription>
                </Alert>
              )}

              {session.verification_status === "insufficient" && (
                <Alert className="bg-amber-500/10 border-amber-500/30 text-amber-900 dark:text-amber-200">
                  <AlertTitle className="font-bold flex items-center gap-2">
                    <span>!</span> Insufficient Assurance Level
                  </AlertTitle>
                  <AlertDescription className="text-xs mt-1">
                    {session.verification_reason || "Evidence did not satisfy required policy assurance tier."}
                  </AlertDescription>
                </Alert>
              )}

              {/* Deterministic Rule Details */}
              <div className="space-y-2 border-t pt-4">
                <h4 className="text-xs font-bold uppercase text-slate-700 dark:text-slate-300 tracking-wider">Deterministic Rule Spec</h4>
                {item.verification_rule ? (
                  <div className="p-3 bg-slate-900 text-slate-100 rounded-md font-mono text-xs space-y-1.5">
                    <div>
                      <span className="text-purple-400">Trusted Event:</span>{" "}
                      <span>{item.verification_rule.trusted_event || "None"}</span>
                    </div>
                    <div>
                      <span className="text-emerald-400">Predicate:</span>{" "}
                      <span className="text-yellow-200">{item.verification_rule.predicate || "None"}</span>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-600 dark:text-slate-400 italic">No automated backend rule attached. Assessed via session/artifact policy.</p>
                )}
              </div>

              {/* Assurance Matrix Table */}
              <div className="space-y-2 border-t pt-4">
                <h4 className="text-xs font-bold uppercase text-slate-700 dark:text-slate-300 tracking-wider">Assurance Hierarchy</h4>
                <div className="space-y-1.5 text-xs">
                  <div className={`p-2 rounded flex items-center justify-between ${session.achieved_assurance_level === "L4" ? "bg-purple-500/15 font-semibold text-purple-700 dark:text-purple-300" : "text-slate-500"}`}>
                    <span>L4 — Authenticated Backend Outcome</span>
                    <span>{session.achieved_assurance_level === "L4" ? "Achieved" : "—"}</span>
                  </div>
                  <div className={`p-2 rounded flex items-center justify-between ${session.achieved_assurance_level === "L3" ? "bg-blue-500/15 font-semibold text-blue-700 dark:text-blue-300" : "text-slate-500"}`}>
                    <span>L3 — Consented Session Recording</span>
                    <span>{session.achieved_assurance_level === "L3" ? "Achieved" : "—"}</span>
                  </div>
                  <div className={`p-2 rounded flex items-center justify-between ${session.achieved_assurance_level === "L2" ? "bg-cyan-500/15 font-semibold text-cyan-700 dark:text-cyan-300" : "text-slate-500"}`}>
                    <span>L2 — Cryptographic Artifact Support</span>
                    <span>{session.achieved_assurance_level === "L2" ? "Achieved" : "—"}</span>
                  </div>
                  <div className={`p-2 rounded flex items-center justify-between ${session.achieved_assurance_level === "L1" ? "bg-slate-500/15 font-semibold text-slate-700 dark:text-slate-300" : "text-slate-500"}`}>
                    <span>L1 — Self-Reported Attestation</span>
                    <span>{session.achieved_assurance_level === "L1" ? "Achieved" : "—"}</span>
                  </div>
                </div>
              </div>

              {/* Privacy Notice */}
              <div className="p-3 bg-slate-50 dark:bg-slate-900/60 rounded border text-[11px] text-slate-500">
                <p className="font-semibold text-slate-700 dark:text-slate-300 mb-1">Recording privacy</p>
                Masking depends on the staging application's recorder configuration. Review captured evidence before sharing; browser replay does not establish backend outcome verification.
              </div>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
