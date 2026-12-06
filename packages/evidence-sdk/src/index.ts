/**
 * AcceptIQ Evidence SDK
 * Consented, masked session recording and trusted event emitter for staging applications.
 */

export interface SDKOptions {
  acceptiqUrl?: string;
  sessionId?: string;
  token?: string;
  maskAllInputs?: boolean;
}

export class AcceptIQEvidenceSDK {
  private acceptiqUrl: string;
  private sessionId: string;
  private token: string;
  private browserToken: string = "";
  private maskAllInputs: boolean;
  private isRecording: boolean = false;
  private buffer: Array<{ event_type: string; payload: any; event_id?: string }> = [];
  private flushTimer: any = null;

  constructor(options: SDKOptions = {}) {
    this.acceptiqUrl = options.acceptiqUrl || "http://127.0.0.1:8000";
    this.sessionId = options.sessionId || this.extractParam("acceptiq_session");
    this.token = options.token || this.extractParam("token");
    this.maskAllInputs = options.maskAllInputs !== false;
  }

  private extractParam(name: string): string {
    if (typeof window === "undefined") return "";
    const params = new URLSearchParams(window.location.search);
    return params.get(name) || "";
  }

  public getSessionId(): string {
    return this.sessionId;
  }

  public getToken(): string {
    return this.token;
  }

  public getBrowserToken(): string {
    return this.browserToken;
  }

  public async exchangeLaunchToken(): Promise<boolean> {
    if (!this.sessionId || !this.token) return false;
    try {
      const res = await fetch(`${this.acceptiqUrl}/api/v1/sessions/${this.sessionId}/exchange-launch-token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: this.token }),
      });
      if (!res.ok) {
        console.warn("[AcceptIQ SDK] Failed to exchange launch token:", res.status);
        return false;
      }
      const data = await res.json();
      this.browserToken = data.browser_token;
      return true;
    } catch (err) {
      console.warn("[AcceptIQ SDK] Error exchanging launch token:", err);
      return false;
    }
  }

  public async startSession(consentGiven: boolean = true): Promise<void> {
    if (!this.sessionId) {
      console.warn("[AcceptIQ SDK] No sessionId provided; session not bound.");
      return;
    }

    if (this.token && !this.browserToken) {
      await this.exchangeLaunchToken();
    }

    if (consentGiven) {
      try {
        const headers: Record<string, string> = { "Content-Type": "application/json" };
        if (this.browserToken) {
          headers["Authorization"] = `Bearer ${this.browserToken}`;
        }
        await fetch(`${this.acceptiqUrl}/api/v1/sessions/${this.sessionId}/consent`, {
          method: "POST",
          headers,
          body: JSON.stringify({ consent: true }),
        });
      } catch (err) {
        console.warn("[AcceptIQ SDK] Could not record consent:", err);
      }
    }
    this.isRecording = true;
    this.startAutoFlush();
    this.track("session.started", {
      url: typeof window !== "undefined" ? window.location.href : "",
      userAgent: typeof navigator !== "undefined" ? navigator.userAgent : "",
      masked: this.maskAllInputs,
    });
  }
  }

  public track(eventType: string, payload: any): void {
    if (!this.isRecording || !this.sessionId) return;
    const sanitizedPayload = this.sanitize(payload);
    this.buffer.push({
      event_type: eventType,
      payload: sanitizedPayload,
      event_id: `evt-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    });
    if (this.buffer.length >= 10) {
      this.flush();
    }
  }

  public async stopSession(): Promise<void> {
    this.track("session.stopped", { timestamp: new Date().toISOString() });
    await this.flush();
    this.isRecording = false;
    if (this.flushTimer) {
      clearInterval(this.flushTimer);
      this.flushTimer = null;
    }
  }

  private startAutoFlush(): void {
    if (this.flushTimer) clearInterval(this.flushTimer);
    this.flushTimer = setInterval(() => this.flush(), 3000);
  }

  public async flush(): Promise<void> {
    if (this.buffer.length === 0 || !this.sessionId) return;
    const items = [...this.buffer];
    this.buffer = [];
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (this.browserToken) {
        headers["Authorization"] = `Bearer ${this.browserToken}`;
      }
      await fetch(`${this.acceptiqUrl}/api/v1/sessions/${this.sessionId}/browser-events`, {
        method: "POST",
        headers,
        body: JSON.stringify({ events: items }),
      });
    } catch (err) {
      console.warn("[AcceptIQ SDK] Failed to flush events batch:", err);
    }
  }

  private sanitize(data: any): any {
    if (!data || typeof data !== "object") return data;
    const copy = Array.isArray(data) ? [...data] : { ...data };
    for (const key of Object.keys(copy)) {
      const lower = key.toLowerCase();
      if (lower.includes("password") || lower.includes("card") || lower.includes("token") || lower.includes("secret")) {
        copy[key] = "••••••••";
      } else if (typeof copy[key] === "object") {
        copy[key] = this.sanitize(copy[key]);
      }
    }
    return copy;
  }
}

export function initAcceptIQSDK(options?: SDKOptions): AcceptIQEvidenceSDK {
  const sdk = new AcceptIQEvidenceSDK(options);
  return sdk;
}
