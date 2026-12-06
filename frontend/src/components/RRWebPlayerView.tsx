import { useEffect, useRef, useState } from "react"
import { Badge } from "./ui/badge"
import { ShieldCheck } from "lucide-react"
import "rrweb-player/dist/style.css"

interface RRWebPlayerViewProps {
  sessionId: string
}

export function RRWebPlayerView({ sessionId }: RRWebPlayerViewProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [events, setEvents] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const playerInstanceRef = useRef<any>(null)

  useEffect(() => {
    let isMounted = true
    const fetchEvents = async () => {
      try {
        setLoading(true)
        setEvents([])
        setError(null)
        const res = await fetch(`/api/v1/sessions/${sessionId}/rrweb-events`)
        if (!res.ok) {
          throw new Error(`Failed to load replay events (HTTP ${res.status})`)
        }
        const data = await res.json()
        if (isMounted) {
          setEvents(data.events || [])
        }
      } catch (err: any) {
        if (isMounted) setError(err.message || "Could not load session recording.")
      } finally {
        if (isMounted) setLoading(false)
      }
    }

    if (sessionId) {
      fetchEvents()
    }
    return () => {
      isMounted = false
    }
  }, [sessionId])

  // Mount RRWebPlayer if available
  useEffect(() => {
    if (loading || !containerRef.current || events.length < 2) return

    let cancelled = false
    import("rrweb-player").then((module) => {
      if (cancelled || !containerRef.current) return
      const RRWebPlayer = module.default || module
      try {
        containerRef.current.innerHTML = ""
        playerInstanceRef.current = new (RRWebPlayer as any)({
          target: containerRef.current,
          props: {
            events,
            width: Math.max(240, Math.min(680, containerRef.current.clientWidth - 16)),
            height: 380,
            autoPlay: false,
            speed: 1,
            UNSAFE_replayCanvas: false,
          },
        })
      } catch (e) {
        setError("The saved recording could not be replayed. Inspect its evidence timeline for details.")
      }
    }).catch(() => {
      setError("Replay player unavailable. Retry loading this session.")
    })

    return () => {
      cancelled = true
      playerInstanceRef.current?.$destroy?.()
      playerInstanceRef.current = null
      if (containerRef.current) {
        containerRef.current.innerHTML = ""
      }
    }
  }, [events, loading])

  return (
    <div className="space-y-4">
      {/* Privacy and Verification Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-slate-50 dark:bg-slate-900/60 rounded-lg border border-slate-200 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-emerald-600" />
          <span className="text-sm font-semibold">Consented Session Replay</span>
          <Badge className="bg-emerald-100 text-emerald-900 dark:bg-emerald-950/80 dark:text-emerald-100 border-emerald-500/50 text-xs font-semibold">
            Recorded browser evidence
          </Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs">Masked values cannot be recovered in replay.</span>
          <Badge variant="outline" className="font-mono text-xs">
            {events.length} recorded events
          </Badge>
        </div>
      </div>
      {error && <p role="alert">{error}</p>}

      {/* Main Player Display */}
      {loading ? (
        <div className="flex flex-col items-center justify-center p-12 border rounded-lg bg-slate-50 dark:bg-slate-900/40 min-h-[300px]">
          <div className="w-6 h-6 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin mb-2" />
          <p className="text-xs text-slate-500">Loading rrweb session recordings...</p>
        </div>
      ) : events.length === 0 ? (
        <div className="text-center p-8 border border-dashed rounded-lg bg-slate-50/50 dark:bg-slate-900/20 space-y-3">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
            No playable rrweb recording stream recorded yet for this session.
          </p>
          <p className="text-xs text-slate-500 max-w-md mx-auto">
            When a tester initiates a consented UAT session with ShopFlow, browser DOM mutations and interactions are recorded with automatic input masking and streamed securely here.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {/* Native RRWeb Player Mount Container */}
          <div
            ref={containerRef}
            className="w-full flex items-center justify-center bg-slate-950 rounded-lg overflow-hidden border border-slate-800 p-2 min-h-[340px]"
          />

          {/* Event Stream Scrub Timeline */}
          <div className="border rounded-lg p-3 bg-slate-50 dark:bg-slate-900/50 space-y-2">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span className="font-medium">Recorded Event Timeline</span>
              <span>Total Events: {events.length}</span>
            </div>
            <div className="max-h-40 overflow-y-auto space-y-1 font-mono text-[11px]">
              {events.slice(0, 20).map((evt, idx) => (
                <div key={idx} className="flex items-center justify-between p-1.5 rounded hover:bg-slate-100 dark:hover:bg-slate-800/60">
                  <div className="flex items-center gap-2">
                    <span className="w-5 text-slate-400">{idx + 1}.</span>
                    <span className="font-semibold text-indigo-600 dark:text-indigo-400">
                      Type {evt.type === 2 ? "FullSnapshot" : evt.type === 3 ? "IncrementalMutation" : evt.type === 4 ? "MetaView" : `Event-${evt.type}`}
                    </span>
                    <span className="text-slate-500 truncate max-w-xs">
                      {JSON.stringify(evt.data || {}).slice(0, 60)}...
                    </span>
                  </div>
                  <span className="text-slate-400">
                    {evt.timestamp ? new Date(evt.timestamp).toLocaleTimeString() : "--:--:--"}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
