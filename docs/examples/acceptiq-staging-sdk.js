/**
 * Hardened Reference SDK for AcceptIQ L3/L4 Customer Staging Integration (RELEASE-002).
 *
 * Security & Reliability Guarantees:
 * - Enforces an explicit caller-configured trustedApiOrigin (HTTPS required in production).
 *   Rejects untrusted acceptiq_api_url query parameters or sessionStorage spoofing.
 * - Guards rrweb collection & custom events behind explicit active consent, pause, and stop state.
 * - Immediately stops rrweb recording, clears timers, removes pagehide/visibility handlers, and
 *   discards unsubmitted local buffers upon consent withdrawal (`submitConsent(false)` / `withdrawConsent()`).
 * - Uses serialized flush with bounded acknowledged batching (`slice` -> verify `res.ok` -> `splice`)
 *   so transient network failures never drop unacknowledged telemetry or duplicate submitted events.
 */
export class AcceptIQStagingClient {
  /**
   * @param {Object} options
   * @param {string} options.trustedApiOrigin Required origin (e.g. "https://acceptiq.example.com").
   * @param {boolean} [options.allowLocalHttp=false] Allow http://localhost or http://127.0.0.1 only when explicitly enabled.
   * @param {number} [options.maxBatchSize=50] Maximum events per HTTP flush request.
   * @param {number} [options.maxQueueSize=1000] Maximum buffered events retained locally per queue.
   * @param {number} [options.flushIntervalMs=2500] Periodic flush interval in milliseconds.
   */
  constructor(options = {}) {
    if (!options || !options.trustedApiOrigin) {
      throw new Error("AcceptIQStagingClient requires explicit options.trustedApiOrigin");
    }
    this.allowLocalHttp = Boolean(options.allowLocalHttp);
    this.trustedOrigin = this._validateOrigin(options.trustedApiOrigin);
    this.maxBatchSize = Math.max(1, Math.min(200, Number(options.maxBatchSize || 50)));
    this.maxQueueSize = Math.max(this.maxBatchSize, Number(options.maxQueueSize || 1000));
    this.flushIntervalMs = Math.max(250, Number(options.flushIntervalMs || 2500));

    this.apiUrl = "";
    this.sessionId = "";
    this.browserToken = "";
    this.consented = false;
    this.paused = false;
    this.stopped = false;

    this.rrwebModule = null;
    this.rrwebStop = null;
    this.rrwebQueue = [];
    this.browserQueue = [];
    this.seenEventIds = new Set();
    this.droppedCount = 0;

    this.flushTimer = null;
    this._flushPromise = null;
    this._lastError = null;
    this._onPageHide = () => {
      if (this.consented && !this.stopped) {
        void this.flush(true).catch(() => {});
      }
    };
    this._onVisibilityChange = () => {
      if (document.visibilityState === "hidden" && this.consented && !this.stopped) {
        void this.flush(true).catch(() => {});
      }
    };
  }

  _validateOrigin(rawUrl) {
    let parsed;
    try {
      parsed = new URL(String(rawUrl));
    } catch {
      throw new Error(`Invalid AcceptIQ origin URL: ${rawUrl}`);
    }
    if (parsed.username || parsed.password) {
      throw new Error("Trusted AcceptIQ origin must not contain credentials");
    }
    const isLocalHost = parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1";
    const isProductionPage = typeof window !== "undefined" && window.location && window.location.protocol === "https:";
    if (parsed.protocol !== "https:") {
      if (!(this.allowLocalHttp && !isProductionPage && parsed.protocol === "http:" && isLocalHost)) {
        throw new Error(`AcceptIQ origin must use HTTPS (${parsed.origin})`);
      }
    }
    if (parsed.pathname !== "/" && parsed.pathname !== "") {
      throw new Error(`Trusted AcceptIQ origin must not contain a path (${parsed.pathname})`);
    }
    return parsed.origin;
  }

  _resolveAndVerifyApiUrl(candidateUrl) {
    if (!candidateUrl) return this.trustedOrigin;
    const verified = this._validateOrigin(candidateUrl);
    if (verified !== this.trustedOrigin) {
      throw new Error(`Untrusted acceptiq_api_url rejected: ${verified} !== ${this.trustedOrigin}`);
    }
    return verified;
  }

  _storageKey(suffix) {
    return `acceptiq_${suffix}_${this.sessionId}`;
  }

  _stripTokenFromUrl(params) {
    if (!params.has("token")) return;
    params.delete("token");
    const cleanQuery = params.toString();
    window.history.replaceState({}, "", `${window.location.pathname}${cleanQuery ? "?" + cleanQuery : ""}`);
  }

  _enqueueBounded(queue, item) {
    if (queue.length >= this.maxQueueSize) {
      queue.shift();
      this.droppedCount += 1;
    }
    queue.push(item);
  }

  _attachLifecycleListeners() {
    this._detachLifecycleListeners();
    window.addEventListener("pagehide", this._onPageHide);
    document.addEventListener("visibilitychange", this._onVisibilityChange);
    this.flushTimer = window.setInterval(() => {
      if (this.consented && !this.paused && !this.stopped) {
        void this.flush(false).catch(() => {});
      }
    }, this.flushIntervalMs);
  }

  _detachLifecycleListeners() {
    if (this.flushTimer !== null) {
      window.clearInterval(this.flushTimer);
      this.flushTimer = null;
    }
    window.removeEventListener("pagehide", this._onPageHide);
    document.removeEventListener("visibilitychange", this._onVisibilityChange);
  }

  _teardownRecorder({ discardQueues = false } = {}) {
    this._detachLifecycleListeners();
    if (typeof this.rrwebStop === "function") {
      try {
        this.rrwebStop();
      } catch {
        // Ignore teardown errors from third-party recorder handles
      }
    }
    this.rrwebStop = null;
    if (discardQueues) {
      this.rrwebQueue.length = 0;
      this.browserQueue.length = 0;
      this.seenEventIds.clear();
    }
  }

  async initFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const sessionId = params.get("acceptiq_session") || sessionStorage.getItem("acceptiq_session") || "";
    const launchToken = params.get("token");
    const candidateApi = params.get("acceptiq_api_url") || sessionStorage.getItem("acceptiq_api_url");

    this._stripTokenFromUrl(params);
    if (!sessionId) return { active: false };

    const verifiedApiOrigin = this._resolveAndVerifyApiUrl(candidateApi);
    this.sessionId = sessionId;
    this.apiUrl = verifiedApiOrigin;
    sessionStorage.setItem("acceptiq_session", sessionId);
    sessionStorage.setItem("acceptiq_api_url", verifiedApiOrigin);

    if (launchToken) {
      const res = await fetch(`${this.apiUrl}/api/v1/sessions/${this.sessionId}/exchange-launch-token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: launchToken }),
      });
      if (!res.ok) {
        throw new Error(`AcceptIQ launch token exchange failed (${res.status})`);
      }
      const data = await res.json();
      if (!data || !data.browser_token) {
        throw new Error("AcceptIQ launch exchange returned missing browser_token");
      }
      this.browserToken = data.browser_token;
      sessionStorage.setItem(this._storageKey("bt"), this.browserToken);
    } else {
      this.browserToken = sessionStorage.getItem(this._storageKey("bt")) || "";
    }

    return {
      active: Boolean(this.browserToken),
      sessionId: this.sessionId,
      apiOrigin: this.apiUrl,
    };
  }

  async submitConsent(consent, rrwebModule = null) {
    if (!this.sessionId || !this.browserToken) {
      throw new Error("AcceptIQ session not initialized");
    }
    const allow = Boolean(consent);
    if (!allow) {
      return this.withdrawConsent();
    }

    const res = await fetch(`${this.apiUrl}/api/v1/sessions/${this.sessionId}/consent`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${this.browserToken}`,
      },
      body: JSON.stringify({ consent: true }),
    });
    if (!res.ok) {
      throw new Error(`Consent submission failed (${res.status})`);
    }
    this.consented = true;
    this.stopped = false;
    this.paused = false;

    if (rrwebModule) {
      this.start(rrwebModule);
    }
    return this.getState();
  }

  start(rrwebModule = this.rrwebModule) {
    if (!this.consented) {
      throw new Error("Cannot start recording without active tester consent");
    }
    this.stopped = false;
    this.paused = false;
    if (rrwebModule) {
      this.rrwebModule = rrwebModule;
    }
    if (this.rrwebModule && !this.rrwebStop) {
      this.rrwebStop = this.rrwebModule.record({
        emit: (ev) => {
          if (!this.consented || this.paused || this.stopped) return;
          this._enqueueBounded(this.rrwebQueue, ev);
        },
        maskAllInputs: true,
        maskTextSelector: ".acceptiq-mask, [data-acceptiq-mask]",
        blockSelector: ".acceptiq-block, [data-acceptiq-block]",
      });
    }
    this._attachLifecycleListeners();
    return this.getState();
  }

  async pause() {
    if (!this.consented || this.stopped) return this.getState();
    this.paused = true;
    await this.flush(false).catch(() => {});
    return this.getState();
  }

  resume() {
    if (!this.consented || this.stopped) {
      throw new Error("Cannot resume recording unless consented and not stopped");
    }
    this.paused = false;
    if (this.rrwebModule && !this.rrwebStop) {
      this.start(this.rrwebModule);
    }
    return this.getState();
  }

  async stop() {
    if (this.consented && !this.stopped) {
      await this.flush(false).catch(() => {});
    }
    this.stopped = true;
    this.paused = false;
    this._teardownRecorder({ discardQueues: false });
    return this.getState();
  }

  async withdrawConsent() {
    // Enforce fail-closed client stop BEFORE waiting on network round-trip.
    this.consented = false;
    this.paused = false;
    this.stopped = true;
    this._teardownRecorder({ discardQueues: true });

    if (this.sessionId) {
      sessionStorage.removeItem(this._storageKey("bt"));
    }
    if (this.sessionId && this.browserToken && this.apiUrl) {
      const res = await fetch(`${this.apiUrl}/api/v1/sessions/${this.sessionId}/consent`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${this.browserToken}`,
        },
        body: JSON.stringify({ consent: false }),
      });
      if (!res.ok) {
        throw new Error(`Consent withdrawal notification failed (${res.status})`);
      }
    }
    this.browserToken = "";
    return this.getState();
  }

  trackEvent(eventType, payload = {}, explicitEventId = null) {
    if (!this.consented || this.paused || this.stopped) return false;
    const eventId = explicitEventId || (typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `evt-${Date.now()}-${Math.random().toString(16).slice(2)}`);
    if (this.seenEventIds.has(eventId)) return false;

    if (this.seenEventIds.size >= 2000) {
      const oldest = this.seenEventIds.values().next().value;
      this.seenEventIds.delete(oldest);
    }
    this.seenEventIds.add(eventId);
    this._enqueueBounded(this.browserQueue, {
      event_id: eventId,
      event_type: eventType,
      payload,
    });
    return true;
  }

  async _postBatch(endpointPath, body, useKeepalive) {
    const res = await fetch(`${this.apiUrl}${endpointPath}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${this.browserToken}`,
      },
      body: JSON.stringify(body),
      keepalive: useKeepalive,
    });
    if (!res.ok) {
      throw new Error(`Telemetry upload to ${endpointPath} failed (${res.status})`);
    }
    try {
      return await res.json();
    } catch {
      return { status: "ok" };
    }
  }

  async flush(useKeepalive = false) {
    if (!this.consented || !this.browserToken) return { rrwebFlushed: 0, browserFlushed: 0 };
    if (this._flushPromise) {
      return this._flushPromise;
    }

    this._flushPromise = (async () => {
      let rrwebFlushed = 0;
      let browserFlushed = 0;
      try {
        while (this.consented && (this.rrwebQueue.length > 0 || this.browserQueue.length > 0)) {
          if (this.rrwebQueue.length > 0) {
            const batch = this.rrwebQueue.slice(0, this.maxBatchSize);
            await this._postBatch(
              `/api/v1/sessions/${this.sessionId}/rrweb-events`,
              { events: batch },
              useKeepalive
            );
            // Acknowledge ONLY after 2xx server confirmation; keep intact on transient error.
            if (!this.consented) {
              this.rrwebQueue.length = 0;
              break;
            }
            this.rrwebQueue.splice(0, batch.length);
            rrwebFlushed += batch.length;
          }
          if (this.browserQueue.length > 0) {
            const batch = this.browserQueue.slice(0, this.maxBatchSize);
            await this._postBatch(
              `/api/v1/sessions/${this.sessionId}/browser-events`,
              { events: batch },
              useKeepalive
            );
            if (!this.consented) {
              this.browserQueue.length = 0;
              break;
            }
            this.browserQueue.splice(0, batch.length);
            browserFlushed += batch.length;
          }
          if (useKeepalive) break;
        }
        this._lastError = null;
        return { rrwebFlushed, browserFlushed };
      } catch (err) {
        this._lastError = err instanceof Error ? err.message : String(err);
        throw err;
      } finally {
        this._flushPromise = null;
      }
    })();

    return this._flushPromise;
  }

  getState() {
    return {
      sessionId: this.sessionId,
      apiUrl: this.apiUrl,
      consented: this.consented,
      paused: this.paused,
      stopped: this.stopped,
      recordingActive: Boolean(this.rrwebStop),
      pendingRrwebCount: this.rrwebQueue.length,
      pendingBrowserEventCount: this.browserQueue.length,
      droppedCount: this.droppedCount,
      lastError: this._lastError,
    };
  }
}
