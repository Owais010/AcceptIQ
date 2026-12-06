import { useState, useEffect, type FormEvent } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { Link, useNavigate } from "@tanstack/react-router"
import { CheckCircle2, Eye, EyeOff, Info, LockKeyhole, ShieldCheck, Users } from "lucide-react"
import { Brand, ThemeToggle } from "@/components/brand"
import { api, errorMessage } from "@/lib/api"
import { clearPrivateSessionState, useOptionalAuth } from "@/lib/auth"
import { ReleasePreview } from "./public"

const roleLabels: Record<string, string> = {
  ba: "Business Analyst",
  pm: "Project Manager",
  tester: "Business Tester",
  owner: "Business Owner",
  observer: "QA Observer",
}

export function AuthPage({ mode = "login" }: { mode?: "login" | "signup" | "recovery" | "reset" | "invite" }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { isAuthenticated } = useOptionalAuth()
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [passwordValue, setPasswordValue] = useState("")
  const [inviteDetails, setInviteDetails] = useState<{
    email: string
    organization_name: string
    project_name: string
    project_key: string
    roles: string[]
    expires_at: string
  } | null>(null)
  const [token] = useState(() => {
    const hashParams = new URLSearchParams(location.hash.slice(1))
    const fromHash = hashParams.get("token")
    if (fromHash) return fromHash
    if ((mode === "reset" && hashParams.get("type") === "recovery") || (mode === "invite" && (hashParams.get("type") === "invite" || hashParams.get("access_token")))) {
      const supaToken = hashParams.get("access_token")
      if (supaToken) return supaToken
    }
    const fromSearch = new URLSearchParams(location.search).get("token")
    if (fromSearch) return fromSearch
    if (location.pathname.startsWith("/invite/")) {
      const seg = location.pathname.split("/invite/")[1]
      if (seg) return decodeURIComponent(seg)
    }
    return ""
  })

  useEffect(() => {
    if ((mode === "login" || mode === "signup") && isAuthenticated) {
      void navigate({ to: "/app", replace: true })
    }
  }, [mode, isAuthenticated, navigate])

  useEffect(() => {
    if (mode === "invite" && token) {
      api.getInvitationDetails(token)
        .then(setInviteDetails)
        .catch(() => {
          // Fallback if token lookup fails or offline
        })
    }
  }, [mode, token])

  const title = {
    login: "Welcome back.",
    signup: "Create your workspace.",
    recovery: "Find your way back.",
    reset: "A fresh start.",
    invite: inviteDetails ? `Join ${inviteDetails.organization_name}` : "Your team is waiting.",
  }[mode]

  const description = {
    login: "Sign in to your AcceptIQ workspace.",
    signup: "Start evaluating software delivery with verifiable evidence.",
    recovery: "Enter your workspace email to request a recovery link.",
    invite: inviteDetails 
      ? `You have been invited to collaborate on ${inviteDetails.project_name} (${inviteDetails.project_key}).`
      : "Create your password, or enter your existing account password to join.",
    reset: "Choose a strong password. Your existing sessions will be revoked.",
  }[mode]

  const minLen = (mode === "reset" || mode === "invite") ? 12 : 8
  const hasLength = passwordValue.length >= minLen
  const hasLetters = /[a-zA-Z]/.test(passwordValue)
  const hasNumbers = /[0-9]/.test(passwordValue)
  const passwordValid = hasLength && hasLetters && hasNumbers

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError("")
    const form = new FormData(event.currentTarget)
    const email = String(form.get("email") || inviteDetails?.email || "")
    const password = String(form.get("password") || "")
    const full_name = String(form.get("full_name") || "")
    const organization_name = String(form.get("organization_name") || "")

    if (mode !== "login" && mode !== "recovery") {
      if (!passwordValid) {
        setError(`Password must be at least ${minLen} characters long and contain both letters and numbers.`)
        return
      }
    }

    setBusy(true)

    try {
      if (mode === "login") {
        await api.login({ email, password })
        clearPrivateSessionState(queryClient)
        await navigate({ to: "/app", replace: true })
      } else if (mode === "signup") {
        const res = await api.signup({ email, password, full_name, organization_name })
        if (res.status === "email_confirmation_required") {
          setMessage(res.message || "Please check your email to confirm your account.")
        } else {
          clearPrivateSessionState(queryClient)
          await navigate({ to: "/app", replace: true })
        }
      } else if (mode === "recovery") {
        const result = await api.recovery(email)
        setMessage(String(result.message))
      } else {
        const body = { token, password, full_name }
        const result = mode === "reset" ? await api.reset(body) : await api.accept(body)
        setMessage(String(result.message))
        history.replaceState(null, "", location.pathname)
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <aside className="auth-proof">
        <Brand />
        <div>
          <span className="eyebrow">The confidence behind the release</span>
          <h1>
            Every requirement.
            <br />
            Every result.
            <br />
            <em>One clear picture.</em>
          </h1>
          <ReleasePreview />
        </div>
        <p className="auth-proof-foot">
          <ShieldCheck size={20} /> Testing stays human. Approval stays accountable.
        </p>
      </aside>
      <main className="auth-main" id="main">
        <div className="auth-top">
          <Link to="/">Back to home</Link>
          <ThemeToggle />
        </div>
        <div className="auth-form">
          <span className="auth-lock">
            <LockKeyhole />
          </span>
          <h2>{title}</h2>
          <p>{description}</p>

          {/* Invitation Context Card */}
          {mode === "invite" && inviteDetails && !message && (
            <div className="invitation-context-card" style={{ background: "var(--card)", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)", padding: "1rem", marginBottom: "1.25rem", textAlign: "left" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.5rem" }}>
                <Users size={16} color="var(--primary)" />
                <span style={{ fontSize: "0.85rem", fontWeight: 600 }}>{inviteDetails.organization_name}</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "0.35rem", fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                <div>Project: <strong style={{ color: "var(--foreground)" }}>{inviteDetails.project_name} [{inviteDetails.project_key}]</strong></div>
                <div>Invited Email: <span className="mono" style={{ color: "var(--foreground)" }}>{inviteDetails.email}</span></div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", marginTop: "0.2rem" }}>
                  <span>Assigned Role:</span>
                  {inviteDetails.roles.map(r => (
                    <span key={r} className="badge neutral" style={{ fontSize: "0.75rem", padding: "0.1rem 0.5rem" }}>
                      {roleLabels[r] || r}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          )}

          {message ? (
            <div className="auth-confirmation" style={{ textAlign: "center", padding: "1rem 0" }}>
              <div style={{ width: 52, height: 52, borderRadius: "50%", background: "rgba(16, 185, 129, 0.12)", display: "flex", alignItems: "center", justifyContent: "center", margin: "0 auto 1.25rem", color: "#10b981" }}>
                <CheckCircle2 size={32} />
              </div>
              <h3 style={{ fontSize: "1.25rem", fontWeight: 700, marginBottom: "0.5rem" }}>
                {mode === "invite" ? "Invitation Accepted!" : mode === "reset" ? "Password Updated!" : "Check your inbox"}
              </h3>
              <p style={{ color: "var(--foreground)", fontSize: "0.95rem", lineHeight: 1.5, marginBottom: "1.25rem" }}>
                {mode === "invite" 
                  ? "Welcome to your new workspace. Your account has been provisioned and you are ready to sign in."
                  : message}
              </p>
              <Link className="button wide" to="/login">
                {mode === "invite" ? "Sign in to your workspace" : "Continue to Sign In"}
              </Link>
              {mode !== "invite" && mode !== "reset" && (
                <button type="button" className="button secondary wide" onClick={() => setMessage("")} style={{ marginTop: "0.75rem" }}>
                  Back to Registration
                </button>
              )}
            </div>
          ) : (
            <form onSubmit={submit}>
              {mode === "signup" && (
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.8rem", color: "var(--muted-foreground)", background: "var(--muted)", padding: "0.6rem 0.75rem", borderRadius: "var(--radius)", marginBottom: "1rem" }}>
                  <Info size={16} color="var(--primary)" style={{ flexShrink: 0 }} />
                  <span>We will send an email confirmation link to activate your new workspace.</span>
                </div>
              )}
              {(mode === "signup" || mode === "invite") && (
                <label>
                  Full name
                  <input name="full_name" autoComplete="name" placeholder="Alex Morgan" required maxLength={120} />
                </label>
              )}
              {mode === "signup" && (
                <label>
                  Workspace name (optional)
                  <input name="organization_name" placeholder="Acme Corp" maxLength={120} />
                </label>
              )}
              {(mode === "login" || mode === "signup" || mode === "recovery") && (
                <label>
                  Email address
                  <input
                    name="email"
                    type="email"
                    autoComplete="email"
                    placeholder="you@company.com"
                    required
                  />
                </label>
              )}
              {mode === "invite" && !inviteDetails && (
                <label>
                  Invited email address
                  <input
                    name="email"
                    type="email"
                    autoComplete="email"
                    placeholder="you@company.com"
                    required
                  />
                </label>
              )}
              {mode !== "recovery" && (
                <label>
                  Password
                  <div className="password-field">
                    <input
                      name="password"
                      type={show ? "text" : "password"}
                      autoComplete={mode === "login" ? "current-password" : "new-password"}
                      minLength={mode === "login" ? 1 : minLen}
                      maxLength={128}
                      value={passwordValue}
                      onChange={e => setPasswordValue(e.target.value)}
                      required
                    />
                    <button
                      type="button"
                      aria-label={show ? "Hide password" : "Show password"}
                      onClick={() => setShow(!show)}
                    >
                      {show ? <EyeOff size={18} /> : <Eye size={18} />}
                    </button>
                  </div>
                  {mode !== "login" && (
                    <div className="password-requirements" style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", marginTop: "0.35rem", display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                      <span style={{ color: hasLength ? "var(--success)" : "inherit" }}>
                        {hasLength ? "✓" : "•"} Must be at least {minLen} characters in length
                      </span>
                      <span style={{ color: (hasLetters && hasNumbers) ? "var(--success)" : "inherit" }}>
                        {(hasLetters && hasNumbers) ? "✓" : "•"} Must contain a combination of letters and numbers
                      </span>
                    </div>
                  )}
                </label>
              )}
              {error && (
                <div className="notice error" role="alert">
                  {error}
                </div>
              )}
              {(mode === "reset" || mode === "invite") && !token && (
                <div className="notice warning">Open the complete link from your invitation email to continue.</div>
              )}
              <button
                type="submit"
                className="button wide"
                disabled={busy || ((mode === "reset" || mode === "invite") && !token)}
              >
                {busy
                  ? "Please wait…"
                  : mode === "login"
                  ? "Sign in"
                  : mode === "signup"
                  ? "Create workspace"
                  : mode === "recovery"
                  ? "Request recovery link"
                  : mode === "reset"
                  ? "Update password"
                  : "Accept invitation & join"}
              </button>
            </form>
          )}
          {mode === "login" && (
            <Link className="auth-recovery" to="/forgot-password">
              Forgot your password?
            </Link>
          )}
          <div className="auth-meta">
            {mode === "login" ? (
              <>
                New to AcceptIQ? <Link to="/signup">Create a workspace</Link>
              </>
            ) : mode === "signup" ? (
              <>
                Already registered? <Link to="/login">Sign in</Link>
              </>
            ) : (
              <Link to="/login">Back to sign in</Link>
            )}
          </div>
          <p className="fineprint">
            A private workspace for business acceptance.
            <br />
            <Link to="/privacy">Privacy</Link> · <Link to="/terms">Terms</Link>
          </p>
        </div>
      </main>
    </div>
  )
}
