import { Link } from "@tanstack/react-router"
import { Moon, Sun } from "lucide-react"
import { useTheme } from "./theme-provider"
import { useOptionalAuth } from "@/lib/auth"

export function Mark() {
  return <svg width="32" height="36" viewBox="0 0 32 36" fill="none" aria-hidden="true"><path d="M16 2 29 7v10c0 8-7 13-13 17C10 30 3 25 3 17V7L16 2Z" fill="currentColor"/><path d="m9 17 5 5 10-11" stroke="white" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"/><circle cx="24" cy="11" r="3" fill="#83A9FF"/></svg>
}
export function Brand({ to, onClick }: { to?: string; onClick?: () => void } = {}) {
  const { isAuthenticated } = useOptionalAuth()
  const destination = to ?? (isAuthenticated ? "/app" : "/")
  return (
    <Link to={destination as any} onClick={onClick} className="brand" aria-label={destination === "/app" ? "AcceptIQ workspace" : "AcceptIQ home"}>
      <Mark />
      <span>Accept<span className="brand-iq">IQ</span></span>
    </Link>
  )
}
export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  return <button className="icon-button" aria-label={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} mode`} onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}>{resolvedTheme === "dark" ? <Sun size={19}/> : <Moon size={19}/>}</button>
}
