import { useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useParams, Link } from "@tanstack/react-router"
import { api, errorMessage } from "../lib/api"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { Label } from "../components/ui/label"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "../components/ui/card"
import { Alert, AlertTitle, AlertDescription } from "../components/ui/alert"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter, DialogTrigger } from "../components/ui/dialog"

function isSafeExternalUrl(rawUrl: string | null | undefined): boolean {
  if (!rawUrl) return false
  try {
    const parsed = new URL(rawUrl.trim())
    return (parsed.protocol === "https:" || parsed.protocol === "http:") && !parsed.username && !parsed.password
  } catch {
    return false
  }
}

export function JiraIssueCenter() {
  const { releaseId } = useParams({ strict: false }) as { releaseId: string }
  const queryClient = useQueryClient()
  const [actionError, setActionError] = useState<string | null>(null)
  
  // New issue form state
  const [openModal, setOpenModal] = useState(false)
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const [severity, setSeverity] = useState("major")
  const [submitting, setSubmitting] = useState(false)
  
  // Syncing state
  const [syncingId, setSyncingId] = useState<string | null>(null)
  const [reviewIssue, setReviewIssue] = useState<string | null>(null)
  const [retests, setRetests] = useState<Awaited<ReturnType<typeof api.retestOptions>>>([])
  const [selectedRetest, setSelectedRetest] = useState('')
  const [reviewError, setReviewError] = useState('')

  const releaseQuery = useQuery({
    queryKey: ["release", releaseId],
    queryFn: () => api.getRelease(releaseId),
    enabled: !!releaseId,
    staleTime: 30_000,
  })
  const issuesQuery = useQuery({
    queryKey: ["release-issues", releaseId],
    queryFn: () => api.listReleaseIssues(releaseId),
    enabled: !!releaseId,
    staleTime: 30_000,
  })
  const remindersQuery = useQuery({
    queryKey: ["release-reminders", releaseId],
    queryFn: () => api.listReminders(releaseId),
    enabled: !!releaseId,
    staleTime: 30_000,
  })

  const release = releaseQuery.data
  const issues: any[] = issuesQuery.data || []
  const reminders: any[] = remindersQuery.data || []
  const loading = releaseQuery.isPending || issuesQuery.isPending
  const queryErr = releaseQuery.error || issuesQuery.error || remindersQuery.error
  const error = actionError || (queryErr ? errorMessage(queryErr) : null)

  const loadData = async () => {
    setActionError(null)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["release", releaseId] }),
      queryClient.invalidateQueries({ queryKey: ["release-issues", releaseId] }),
      queryClient.invalidateQueries({ queryKey: ["release-reminders", releaseId] }),
    ])
  }

  async function openRetests(id: string) {
    setReviewIssue(id); setReviewError(''); setRetests([]); setSelectedRetest(''); setSubmitting(true)
    try { setRetests(await api.retestOptions(id)) }
    catch (err) { setReviewError(errorMessage(err)) }
    finally { setSubmitting(false) }
  }
  async function resolveRetest() {
    const choice = retests.find(r => r.session_id === selectedRetest)
    if (!reviewIssue || !choice) return
    setSubmitting(true)
    try {
      await api.resolveRetestedIssue(reviewIssue, choice.assignment_id, choice.session_id)
      setReviewIssue(null); await loadData()
    } catch (err) { setReviewError(errorMessage(err)) }
    finally { setSubmitting(false) }
  }
  const [reminderStatus, setReminderStatus] = useState<string | null>(null)

  const handleCreateIssue = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return

    try {
      setSubmitting(true)
      setActionError(null)
      await api.reportIssue(releaseId, {
        title,
        description,
        severity
      })
      setTitle("")
      setDescription("")
      setSeverity("major")
      setOpenModal(false)
      await loadData()
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const handleSyncIssue = async (issueId: string) => {
    try {
      setSyncingId(issueId)
      setActionError(null)
      await api.syncIssue(issueId)
      await loadData()
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setSyncingId(null)
    }
  }

  const handleTriggerReminders = async () => {
    try {
      setActionError(null)
      setReminderStatus("Evaluating deadlines...")
      const res = await api.triggerReminders(releaseId)
      setReminderStatus(`Dispatched ${res.dispatched_count} reminder(s) to Mailpit inbox.`)
      await loadData()
    } catch (err) {
      setActionError(errorMessage(err))
      setReminderStatus(null)
    }
  }

  const getSeverityBadge = (sev: string) => {
    switch (sev.toLowerCase()) {
      case "critical":
        return <Badge className="bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30">Critical</Badge>
      case "major":
        return <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30">Major</Badge>
      case "minor":
        return <Badge className="bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30">Minor</Badge>
      default:
        return <Badge variant="outline">{sev}</Badge>
    }
  }

  const getSyncStatusBadge = (status: string) => {
    switch (status) {
      case "synced":
        return <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30">Synced</Badge>
      case "syncing":
        return <Badge className="bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30">Syncing...</Badge>
      case "sync_failed":
        return <Badge className="bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30">Sync Failed</Badge>
      default:
        return <Badge variant="outline">Pending Outbox</Badge>
    }
  }

  if (loading && !release) {
    return (
      <div className="p-8 flex items-center justify-center min-h-[400px]">
        <div className="flex flex-col items-center gap-2">
          <div className="w-8 h-8 border-4 border-indigo-600 border-t-transparent rounded-full animate-spin" />
          <p className="text-sm text-slate-500">Loading Jira Issue Center...</p>
        </div>
      </div>
    )
  }

  return (
    <div className="container max-w-7xl mx-auto py-8 px-4 space-y-6">
      {/* Top Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b pb-4">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight">Jira Issue Center</h1>
            <Badge variant="outline" className="font-mono">{release?.build_id}</Badge>
          </div>
          <p className="text-sm text-slate-700 dark:text-slate-300 mt-1">
            Reconcile defects, track bidirectional Jira synchronization, and manage UAT reminders.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Link to="/app/releases/$releaseId" params={{ releaseId }}>
            <Button variant="outline" size="sm">Release Command Center</Button>
          </Link>
          <Dialog open={openModal} onOpenChange={setOpenModal}>
            <DialogTrigger asChild>
              <Button size="sm" className="bg-indigo-600 hover:bg-indigo-700 text-white">
                + Report Defect
              </Button>
            </DialogTrigger>
            <DialogContent className="sm:max-w-[500px]">
              <form onSubmit={handleCreateIssue}>
                <DialogHeader>
                  <DialogTitle>Report Defect to Jira</DialogTitle>
                  <DialogDescription>
                    Creates a tracked issue in AcceptIQ and enqueues a durable background sync to Jira.
                  </DialogDescription>
                </DialogHeader>

                <div className="space-y-4 py-4">
                  <div className="space-y-1">
                    <Label htmlFor="title">Issue Title / Summary</Label>
                    <Input
                      id="title"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder="e.g. Free shipping not applied on cart > 1000 INR"
                      required
                    />
                  </div>

                  <div className="space-y-1">
                    <Label htmlFor="severity">Severity</Label>
                    <select
                      id="severity"
                      value={severity}
                      onChange={(e) => setSeverity(e.target.value)}
                      className="w-full px-3 py-2 text-sm border rounded-md bg-background"
                    >
                      <option value="critical">Critical (Blocks release sign-off)</option>
                      <option value="major">Major (High impact regression)</option>
                      <option value="minor">Minor (Low priority UI/cosmetic)</option>
                      <option value="trivial">Trivial</option>
                    </select>
                  </div>

                  <div className="space-y-1">
                    <Label htmlFor="description">Steps to Reproduce / Details</Label>
                    <textarea
                      id="description"
                      rows={4}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      className="w-full px-3 py-2 text-sm border rounded-md bg-background resize-none"
                      placeholder="1. Add 2 items to cart totaling 1,200 INR&#10;2. Proceed to checkout&#10;3. Observed: 49 INR shipping charged"
                    />
                  </div>
                </div>

                <DialogFooter>
                  <Button type="button" variant="outline" onClick={() => setOpenModal(false)}>Cancel</Button>
                  <Button type="submit" disabled={submitting} className="bg-indigo-600 hover:bg-indigo-700 text-white">
                    {submitting ? "Saving..." : "Queue Jira Sync"}
                  </Button>
                </DialogFooter>
              </form>
            </DialogContent>
          </Dialog>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertTitle>Operation Error</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {/* Main Grid: Issues List (8 cols) & Reminders / Settings (4 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Issues List */}
        <div className="lg:col-span-8 space-y-4">
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-lg">Tracked Defects & Outbox Queue</CardTitle>
                  <CardDescription>
                    All issues logged against this release cycle with synchronization state.
                  </CardDescription>
                </div>
                <Badge variant="secondary">{issues.length} Issues</Badge>
              </div>
            </CardHeader>
            <CardContent>
              {issues.length === 0 ? (
                <div className="text-center py-12 border border-dashed rounded-lg space-y-2">
                  <p className="text-sm font-medium text-slate-600 dark:text-slate-600 dark:text-slate-400">No defects filed for this release.</p>
                  <p className="text-xs text-slate-500">Defects filed from execution evidence or manually will appear here.</p>
                </div>
              ) : (
                <div className="divide-y border rounded-lg">
                  {issues.map((iss) => (
                    <div key={iss.id} className="p-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
                      <div className="space-y-1.5 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          {iss.external_key ? (
                            isSafeExternalUrl(iss.external_url) ? (
                              <a
                                href={iss.external_url!}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="font-mono text-xs font-bold text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1"
                              >
                                <span>{iss.external_key}</span>
                                <span className="text-[10px]">↗</span>
                              </a>
                            ) : (
                              <span className="font-mono text-xs font-bold text-slate-700 dark:text-slate-300">
                                {iss.external_key}
                              </span>
                            )
                          ) : (
                            <span className="font-mono text-xs text-slate-600 dark:text-slate-400">QUEUED</span>
                          )}
                          {getSeverityBadge(iss.severity)}
                          {getSyncStatusBadge(iss.status)}
                          {iss.sync_metadata?.is_simulated && (
                            <Badge variant="outline" className="text-xs text-amber-800 dark:text-amber-300 border-amber-500 dark:border-amber-700">
                              Sandbox Adapter
                            </Badge>
                          )}
                        </div>

                        <p className="text-sm font-semibold">{iss.title}</p>
                        {iss.sync_metadata?.retest?.retest_build_id && <p>Retested on {iss.sync_metadata.retest.retest_build_id} · {iss.status}</p>}
                        {iss.description && (
                          <p className="text-xs text-slate-500 line-clamp-2">{iss.description}</p>
                        )}

                        {iss.last_sync_error && (
                          <p className="text-xs text-rose-500 font-mono mt-1">
                            Error: {iss.last_sync_error}
                          </p>
                        )}
                      </div>

                      <div className="flex items-center gap-2">
                        {iss.item_id && !['closed','resolved'].includes(iss.status) &&
                          <Button variant="outline" size="sm" onClick={() => openRetests(iss.id)}>Review retest</Button>}
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={syncingId === iss.id}
                          onClick={() => handleSyncIssue(iss.id)}
                        >
                          {syncingId === iss.id ? "Syncing..." : iss.status === "synced" ? "Re-sync" : "Sync Jira"}
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
          <Dialog open={!!reviewIssue} onOpenChange={open => {if (!open) setReviewIssue(null)}}>
            <DialogContent><DialogHeader><DialogTitle>Resolve defect after retest</DialogTitle>
              <DialogDescription>Select the verified execution on the corrected build.</DialogDescription></DialogHeader>
              {reviewError ? <p role="alert">{reviewError}</p> : submitting ? <p>Checking retest…</p> :
                retests.length ? <label>Verified retest<select value={selectedRetest} onChange={e => setSelectedRetest(e.target.value)}>
                  <option value="">Choose an execution</option>
                  {retests.map(r => <option key={r.session_id} value={r.session_id}>{r.build_id} · {r.criterion} · {r.session_id.slice(0,8)}</option>)}
                </select></label> : <p>No eligible verified retest is available for this criterion.</p>}
              <DialogFooter><Button disabled={submitting || !selectedRetest} onClick={resolveRetest}>Resolve defect</Button></DialogFooter>
            </DialogContent>
          </Dialog>
        </div>

        {/* Sidebar: Reminders & SLA */}
        <div className="lg:col-span-4 space-y-6">
          {/* Deadline Reminder Manager */}
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-lg">Deadline Reminders</CardTitle>
              <CardDescription>
                Automated notification tiers (72h, 24h, 4h, overdue) dispatched to assigned testers.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="p-3 bg-slate-50 dark:bg-slate-900/60 rounded border space-y-1">
                <span className="text-xs text-slate-600 dark:text-slate-400">Release Deadline</span>
                <p className="text-sm font-semibold">
                  {release?.deadline ? new Date(release.deadline).toLocaleString() : "No deadline set"}
                </p>
              </div>

              {reminderStatus && (
                <Alert className="bg-indigo-500/10 border-indigo-500/30 text-indigo-900 dark:text-indigo-200">
                  <AlertDescription className="text-xs">{reminderStatus}</AlertDescription>
                </Alert>
              )}

              <Button
                variant="outline"
                size="sm"
                className="w-full"
                onClick={handleTriggerReminders}
              >
                Evaluate & Dispatch Reminders
              </Button>

              <div className="space-y-2 border-t pt-3">
                <h4 className="text-xs font-semibold uppercase text-slate-600 dark:text-slate-400 tracking-wider">
                  Dispatch Log ({reminders.length})
                </h4>
                {reminders.length === 0 ? (
                  <p className="text-xs text-slate-500 italic">No reminders triggered yet.</p>
                ) : (
                  <div className="space-y-2">
                    {reminders.map((rem) => (
                      <div key={rem.id} className="p-2 border rounded text-xs flex items-center justify-between">
                        <Badge variant="outline">{rem.tier.toUpperCase()}</Badge>
                        <span className="text-slate-600 dark:text-slate-400 font-mono text-[11px]">
                          {new Date(rem.dispatched_at).toLocaleTimeString()}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Integration Sandbox Status */}
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-lg">Integration Sandbox</CardTitle>
              <CardDescription>
                Zero-credential fixture adapter status for development and testing.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs text-slate-500">
              <p>
                <strong className="text-slate-700 dark:text-slate-300">Jira Adapter:</strong>{" "}
                <span className="font-mono text-amber-800 dark:text-amber-300">SandboxJiraAdapter (Active)</span>
              </p>
              <p>
                <strong className="text-slate-700 dark:text-slate-300">Mail Service:</strong>{" "}
                <span className="font-mono text-indigo-600">Mailpit (127.0.0.1:1025)</span>
              </p>
              <p className="text-[11px] text-slate-600 dark:text-slate-400 pt-2 border-t">
                Live external writes are disabled in local sandbox mode. When enterprise credentials are provided via environment variables, live Jira REST API v3 syncing activates automatically.
              </p>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
