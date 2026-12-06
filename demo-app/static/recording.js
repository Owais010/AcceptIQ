/* Consented recording using the locally bundled, pinned rrweb recorder. */
class AcceptIQRecorder {
  constructor({ sessionId, apiUrl, token, onState }) {
    this.sessionId = sessionId;
    this.apiUrl = apiUrl;
    this.token = token;
    this.onState = onState;
    this.buffer = [];
    this.total = 0;
    this.state = 'idle';
    this.stopCapture = null;
    this.timer = null;
    this.initialFlushTimer = null;
    this.inflight = null;
    this.consent = false;
    this.generation = 0;
  }

  notify(state, message) {
    this.state = state;
    this.onState({ state, message, total: this.total, pending: this.buffer.length });
  }

  async request(path, body, options = {}) {
    if (!this.token()) throw new Error('Session token exchange is required. Relaunch from AcceptIQ.');
    const payload = JSON.stringify(body);
    const useKeepalive = Boolean(options.keepalive && payload.length < 60000);
    const response = await fetch(`${this.apiUrl}/api/v1/sessions/${this.sessionId}/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${this.token()}` },
      body: payload,
      keepalive: useKeepalive,
    });
    if (!response.ok) throw new Error(`Evidence request rejected (HTTP ${response.status}).`);
    return response;
  }

  async grant() {
    if (this.consent) {
      if (!this.stopCapture) this.capture();
      return;
    }
    if (!window.rrweb?.record) throw new Error('Recording library unavailable. Recording has not started.');
    await this.request('consent', { consent: true });
    this.consent = true;
    this.capture();
  }

  capture() {
    if (!this.consent || this.stopCapture) return;
    this.notify('recording', 'Recording active');
    const generation = ++this.generation;
    this.stopCapture = window.rrweb.record({
      emit: event => {
        if (generation !== this.generation || this.state !== 'recording') return;
        this.buffer.push(event);
        this.total += 1;
        this.notify(this.state, 'Recording active');
      },
      maskAllInputs: true,
      maskTextSelector: '.rr-mask, [data-private]',
      blockSelector: '#activeRecordBanner, #consentBanner, #consentDeniedBanner, .rr-block, [data-sensitive]',
      recordCanvas: false,
      collectFonts: false,
      inlineImages: false,
    });
    // Persist initial Meta + FullSnapshot quickly so short sessions (<6s) never lose replay batches.
    this.initialFlushTimer = setTimeout(() => {
      this.initialFlushTimer = null;
      if (generation === this.generation && this.state === 'recording' && this.buffer.length >= 2) {
        this.flush().catch(error => this.notify(this.state, error.message));
      }
    }, 900);
    this.timer = setInterval(() => this.flush().catch(error => this.notify(this.state, error.message)), 6000);
  }

  pause() {
    this.halt();
    this.notify('paused', 'Recording paused');
  }

  resume() {
    if (this.state !== 'paused') return;
    // Keep unsent events and total count; resume must not erase evidence.
    this.capture();
  }

  halt() {
    this.generation += 1;
    if (this.stopCapture) this.stopCapture();
    this.stopCapture = null;
    if (this.initialFlushTimer) clearTimeout(this.initialFlushTimer);
    this.initialFlushTimer = null;
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  async flush(options = {}) {
    if (this.inflight) return this.inflight;
    if (!this.consent || !this.buffer.length) return;
    const batch = this.buffer.splice(0, 1000);
    this.inflight = (async () => {
      try {
        await this.request('rrweb-events', { events: batch }, options);
        if (this.state === 'recording') this.notify(this.state, 'Recording active; evidence batch saved');
      } catch (error) {
        this.buffer.unshift(...batch);
        this.notify(this.state, `${error.message} ${this.buffer.length} events retained for retry.`);
        throw error;
      } finally { this.inflight = null; }
    })();
    return this.inflight;
  }

  async stop() {
    this.halt();
    this.notify('stopped', 'Recording stopped; saving remaining evidence');
    if (this.inflight) await this.inflight;
    while (this.buffer.length) await this.flush();
    this.notify('stopped', 'Recording stopped; evidence saved. Return to AcceptIQ to submit and review.');
  }

  async withdraw() {
    this.halt();
    this.notify('withdrawn', 'Recording stopped; withdrawing consent');
    // An already transmitted batch remains historical evidence. Never claim it was deleted.
    if (this.inflight) { try { await this.inflight; } catch (_) {} }
    this.buffer = [];
    await this.request('consent', { consent: false });
    this.consent = false;
    this.notify('withdrawn', 'Consent withdrawn. Previously saved evidence remains subject to retention policy.');
  }
}
window.AcceptIQRecorder = AcceptIQRecorder;
