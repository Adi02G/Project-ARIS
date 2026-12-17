(() => {
  const SESSION_STORAGE_KEY = "aris.browser.session_id";
  const CLIENT_TOKEN_STORAGE_KEY = "aris.browser.client_token";
  const API_KEY_STORAGE_KEY = "aris.browser.api_key";

  function generateCryptoHex(byteCount) {
    const bytes = new Uint8Array(byteCount);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function generateRandomId(prefix) {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return `${prefix}-${window.crypto.randomUUID()}`;
    }
    return `${prefix}-${generateCryptoHex(16)}`;
  }

  function getOrCreateBrowserSessionId() {
    const existing = window.sessionStorage.getItem(SESSION_STORAGE_KEY);
    if (existing && existing.trim()) {
      return existing.trim();
    }
    const created = generateRandomId("sess");
    window.sessionStorage.setItem(SESSION_STORAGE_KEY, created);
    return created;
  }

  let clientId = generateRandomId("web");
  const sessionId = getOrCreateBrowserSessionId();
  let activeAudioObjectUrl = null;
  let promptedForKey = false;
  let csrfToken = "";

  function readCookie(name) {
    const prefix = `${name}=`;
    const parts = (document.cookie || "").split(";");
    for (const part of parts) {
      const trimmed = part.trim();
      if (trimmed.startsWith(prefix)) {
        return decodeURIComponent(trimmed.slice(prefix.length));
      }
    }
    return "";
  }

  async function ensureCsrfToken(forceRefresh = false) {
    if (!forceRefresh) {
      const existing = csrfToken || readCookie("aris_csrf_token");
      if (existing) {
        csrfToken = existing;
        return csrfToken;
      }
    }
    try {
      const res = await fetch("/api/auth/csrf", { method: "GET", credentials: "same-origin" });
      if (res.ok) {
        const data = await res.json();
        if (data && data.csrf_token) {
          csrfToken = data.csrf_token;
        }
      }
    } catch (_) {
      /* handled cleanly when subsequent auth request retries */
    }
    return csrfToken;
  }

  function buildAuthHeaders(extra = {}) {
    const headers = { ...extra };
    const apiKey = window.sessionStorage.getItem(API_KEY_STORAGE_KEY);
    if (apiKey && apiKey.trim()) {
      headers["X-ARIS-API-Key"] = apiKey.trim();
    }
    const clientToken = window.sessionStorage.getItem(CLIENT_TOKEN_STORAGE_KEY);
    if (clientToken && clientToken.trim()) {
      headers["X-ARIS-Client-Token"] = clientToken.trim();
    }
    const activeCsrf = csrfToken || readCookie("aris_csrf_token");
    if (activeCsrf) {
      headers["X-ARIS-CSRF-Token"] = activeCsrf;
    }
    return headers;
  }

  function promptForApiKeyOnce() {
    if (promptedForKey) return false;
    promptedForKey = true;
    const entered = window.prompt("ARIS API Key required for protected backend access (stored in tab sessionStorage only):");
    if (entered && entered.trim()) {
      window.sessionStorage.setItem(API_KEY_STORAGE_KEY, entered.trim());
      return true;
    }
    return false;
  }

  const backendBadge = document.getElementById("backend-badge");
  const deviceBadge = document.getElementById("device-badge");
  const audioToggleBtn = document.getElementById("audio-toggle-btn");
  const faceStage = document.getElementById("face-stage");
  const browLeft = document.getElementById("brow-left");
  const browRight = document.getElementById("brow-right");
  const mouthEl = document.getElementById("aris-mouth");
  const stateLabel = document.getElementById("state-label");
  const expressionLabel = document.getElementById("expression-label");
  const devIdEl = document.getElementById("dev-id");
  const devRssiEl = document.getElementById("dev-rssi");
  const devBatteryEl = document.getElementById("dev-battery");
  const devReconnectsEl = document.getElementById("dev-reconnects");
  const chatLog = document.getElementById("chat-log");
  const emptyState = document.getElementById("empty-state");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const sendBtn = document.getElementById("send-btn");
  const micBtn = document.getElementById("mic-btn");
  const micBtnLabel = document.getElementById("mic-btn-label");
  const clearUiBtn = document.getElementById("clear-ui-btn");
  const audioPlayer = document.getElementById("aris-audio-player");
  const toastContainer = document.getElementById("toast-container");
  const mediaStatePill = document.getElementById("media-state-pill");
  const mediaThumb = document.getElementById("media-thumb");
  const mediaTitle = document.getElementById("media-title");
  const mediaArtist = document.getElementById("media-artist");
  const mediaPlayForm = document.getElementById("media-play-form");
  const mediaQueryInput = document.getElementById("media-query-input");
  const mediaPlayBtn = document.getElementById("media-play-btn");
  const mediaPauseBtn = document.getElementById("media-pause-btn");
  const mediaResumeBtn = document.getElementById("media-resume-btn");
  const mediaStopBtn = document.getElementById("media-stop-btn");
  const visionBtn = document.getElementById("vision-btn");
  const visionFileInput = document.getElementById("vision-file-input");
  const visionAttachmentBar = document.getElementById("vision-attachment-bar");
  const visionFileName = document.getElementById("vision-file-name");
  const visionClearBtn = document.getElementById("vision-clear-btn");

  let ws = null;
  let reconnectDelayMs = 1000;
  let browserAudioEnabled = true;
  let mediaEnabled = false;
  let pendingVisionFile = null;
  let isRecording = false;
  let mediaStream = null;
  let audioCtx = null;
  let scriptNode = null;
  let recordedChunks = [];
  let recordedSampleRate = 48000;
  const renderedKeys = new Set();

  const FACE_PATHS = {
    neutral: { bl: "M 52 38 Q 74 34 96 38", br: "M 144 38 Q 166 34 188 38", m: "M 96 112 Q 120 116 144 112" },
    listening: { bl: "M 52 33 Q 74 28 96 33", br: "M 144 33 Q 166 28 188 33", m: "M 104 112 Q 120 115 136 112" },
    thinking: { bl: "M 52 36 Q 74 30 96 36", br: "M 144 40 Q 166 38 188 34", m: "M 102 114 Q 120 110 138 114" },
    happy: { bl: "M 52 34 Q 74 24 96 34", br: "M 144 34 Q 166 24 188 34", m: "M 90 106 Q 120 130 150 106" },
    sad: { bl: "M 52 40 Q 74 34 96 32", br: "M 144 32 Q 166 34 188 40", m: "M 94 122 Q 120 104 146 122" },
    confused: { bl: "M 52 32 Q 74 26 96 34", br: "M 144 40 Q 166 42 188 36", m: "M 98 115 Q 112 108 124 115 T 144 113" },
    surprised: { bl: "M 52 28 Q 74 20 96 28", br: "M 144 28 Q 166 20 188 28", m: "M 110 110 A 10 12 0 1 0 130 110 A 10 12 0 1 0 110 110" },
    speaking: { bl: "M 52 36 Q 74 31 96 36", br: "M 144 36 Q 166 31 188 36", m: "M 96 110 Q 120 124 144 110" },
    error: { bl: "M 52 34 L 96 42", br: "M 144 42 L 188 34", m: "M 94 120 Q 120 102 146 120" },
    sleeping: { bl: "M 52 42 Q 74 44 96 42", br: "M 144 42 Q 166 44 188 42", m: "M 106 114 Q 120 116 134 114" },
  };

  function showToast(text, kind = "warn") {
    const el = document.createElement("div");
    el.className = `toast toast-${kind}`;
    el.textContent = text;
    toastContainer.appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }

  function setBackendPill(kind, label) {
    backendBadge.className = `pill pill-${kind}`;
    backendBadge.innerHTML = `<span class="pill-dot"></span><span>${label}</span>`;
  }

  function updateDeviceStatus(payload) {
    const devices = Array.isArray(payload.devices) ? payload.devices : [];
    const connected = Boolean(payload.connected) || devices.some((d) => d.connected);
    const active = devices.find((d) => d.connected) || devices[0];

    if (connected) {
      deviceBadge.className = "pill pill-ok";
      deviceBadge.innerHTML = `<span class="pill-dot"></span><span>ESP32-S3: Online</span>`;
    } else {
      deviceBadge.className = "pill pill-muted";
      deviceBadge.innerHTML = `<span class="pill-dot"></span><span>ESP32-S3: Offline</span>`;
    }

    if (active) {
      devIdEl.textContent = active.device_id || payload.device_id || "esp32-s3-1";
      devRssiEl.textContent = active.rssi != null ? `${active.rssi} dBm` : "—";
      devBatteryEl.textContent = active.battery_pct != null ? `${active.battery_pct}%` : "—";
      devReconnectsEl.textContent = String(active.reconnect_count ?? payload.reconnect_count ?? 0);
    }
  }

  function setFaceState(state, expression) {
    const st = (state || "IDLE").toUpperCase();
    const expr = (expression || "neutral").toLowerCase();
    stateLabel.textContent = st;
    expressionLabel.textContent = expr;

    faceStage.className = `face-stage state-${st.toLowerCase()} expr-${expr}`;
    const paths = FACE_PATHS[expr] || FACE_PATHS.neutral;
    browLeft.setAttribute("d", paths.bl);
    browRight.setAttribute("d", paths.br);
    mouthEl.setAttribute("d", paths.m);
  }

  function appendMessage(role, text, meta = {}) {
    if (!text) return;
    const dedupKey = meta.dedupKey;
    if (dedupKey) {
      if (renderedKeys.has(dedupKey)) return;
      renderedKeys.add(dedupKey);
    }

    if (emptyState) emptyState.style.display = "none";

    const box = document.createElement("div");
    box.className = `msg msg-${role}`;

    const header = document.createElement("div");
    header.className = "msg-meta";
    const origin = meta.source ? `${role === "user" ? "User" : "ARIS"} · ${meta.source}` : (role === "user" ? "You" : "ARIS");
    header.innerHTML = `<span>${origin}</span><span>${new Date().toLocaleTimeString()}</span>`;
    box.appendChild(header);

    const body = document.createElement("div");
    body.textContent = text;
    box.appendChild(body);

    if (meta.audioUrl) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "msg-audio-btn";
      btn.textContent = "▶ Play Voice";
      btn.addEventListener("click", () => playAudioUrl(meta.audioUrl, true));
      box.appendChild(btn);
    }

    chatLog.appendChild(box);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function updateMediaUI(media) {
    if (!mediaStatePill || !mediaTitle || !mediaArtist) return;
    const enabled = Boolean(media && media.enabled);
    mediaEnabled = enabled;
    const st = ((media && media.state) || "IDLE").toUpperCase();
    const track = media && media.track ? media.track : null;

    mediaStatePill.textContent = enabled ? st : "DISABLED";
    mediaStatePill.className = "media-state-pill" + (st === "PLAYING" ? " playing" : st === "PAUSED" ? " paused" : "");

    if (track && track.title) {
      mediaTitle.textContent = track.title;
      mediaArtist.textContent = track.artist_or_channel || "YouTube Audio";
      if (track.thumbnail_url && mediaThumb) {
        mediaThumb.src = track.thumbnail_url;
        mediaThumb.hidden = false;
      } else if (mediaThumb) {
        mediaThumb.hidden = true;
      }
    } else {
      mediaTitle.textContent = "No music playing";
      mediaArtist.textContent = enabled ? "Type \"play <song>\" or search below" : "Media playback disabled";
      if (mediaThumb) mediaThumb.hidden = true;
    }

    if (mediaPlayBtn) mediaPlayBtn.disabled = !enabled;
    if (mediaPauseBtn) mediaPauseBtn.disabled = !enabled || st !== "PLAYING";
    if (mediaResumeBtn) mediaResumeBtn.disabled = !enabled || st !== "PAUSED";
    if (mediaStopBtn) mediaStopBtn.disabled = !enabled || (st !== "PLAYING" && st !== "PAUSED");
  }

  async function sendMediaControl(action, query = "") {
    try {
      if (mediaPlayBtn) mediaPlayBtn.disabled = true;
      const body = { action };
      if (query) body.query = query;
      const res = await fetch("/api/media/control", {
        method: "POST",
        headers: buildAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Media command failed.", "err");
        return;
      }
      updateMediaUI(data);
      if (data.message) {
        showToast(data.message, data.success ? "ok" : "warn");
      }
    } catch (err) {
      showToast(`Media error: ${err.message}`, "err");
    } finally {
      if (mediaPlayBtn) mediaPlayBtn.disabled = !mediaEnabled;
    }
  }

  async function playAudioUrl(url, force = false) {
    if (!url || (!browserAudioEnabled && !force)) return;
    try {
      const res = await fetch(url, { headers: buildAuthHeaders() });
      if (!res.ok) {
        if (res.status === 401 || res.status === 403) {
          showToast("Audio playback requires valid authorization.", "err");
        }
        return;
      }
      const blob = await res.blob();
      if (activeAudioObjectUrl) {
        URL.revokeObjectURL(activeAudioObjectUrl);
      }
      activeAudioObjectUrl = URL.createObjectURL(blob);
      audioPlayer.src = activeAudioObjectUrl;
      await audioPlayer.play();
    } catch (err) {
      console.warn("Browser audio playback blocked:", err);
    }
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/api/status", { headers: buildAuthHeaders() });
      if (!res.ok) return;
      const data = await res.json();
      if (data.interaction_state) {
        setFaceState(data.interaction_state.state, data.interaction_state.expression);
      }
      if (data.esp32_devices) {
        updateDeviceStatus({
          connected: data.esp32_devices.connected_count > 0,
          devices: data.esp32_devices.devices,
        });
      }
      if (data.media) {
        updateMediaUI(data.media);
      }
    } catch (_) {
      /* handled by WebSocket reconnect */
    }
  }

  async function connectWebSocket() {
    setBackendPill("warn", "Backend: Connecting…");
    let ticketData = null;
    try {
      await ensureCsrfToken();
      let res = await fetch("/api/auth/ws-ticket", {
        method: "POST",
        credentials: "same-origin",
        headers: buildAuthHeaders(),
      });
      if (res.status === 403) {
        await ensureCsrfToken(true);
        res = await fetch("/api/auth/ws-ticket", {
          method: "POST",
          credentials: "same-origin",
          headers: buildAuthHeaders(),
        });
      }
      if (res.status === 401 && promptForApiKeyOnce()) {
        res = await fetch("/api/auth/ws-ticket", {
          method: "POST",
          credentials: "same-origin",
          headers: buildAuthHeaders(),
        });
      }
      if (!res.ok) {
        setBackendPill("err", res.status === 401 ? "Backend: Auth Required" : "Backend: Reconnecting…");
        const delay = reconnectDelayMs;
        reconnectDelayMs = Math.min(reconnectDelayMs * 1.5, 10000);
        setTimeout(connectWebSocket, delay);
        return;
      }
      ticketData = await res.json();
      if (ticketData.client_id) {
        clientId = ticketData.client_id;
      }
      if (ticketData.client_token) {
        window.sessionStorage.setItem(CLIENT_TOKEN_STORAGE_KEY, ticketData.client_token);
      }
    } catch (_) {
      setBackendPill("err", "Backend: Reconnecting…");
      const delay = reconnectDelayMs;
      reconnectDelayMs = Math.min(reconnectDelayMs * 1.5, 10000);
      setTimeout(connectWebSocket, delay);
      return;
    }

    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const url = `${proto}://${window.location.host}/ws/web?ticket=${encodeURIComponent(ticketData.ticket)}`;

    ws = new WebSocket(url);

    ws.onopen = () => {
      reconnectDelayMs = 1000;
      setBackendPill("ok", "Backend: Connected");
      showToast("Connected to ARIS backend.", "ok");
      refreshStatus();
    };

    ws.onmessage = (evt) => {
      let data;
      try {
        data = JSON.parse(evt.data);
      } catch {
        return;
      }

      if (data.type === "state_update") {
        setFaceState(data.state, data.expression);
      } else if (data.type === "media_update") {
        updateMediaUI(data);
      } else if (data.type === "device_status") {
        updateDeviceStatus(data);
        showToast(
          data.connected ? `ESP32-S3 connected (${data.device_id || "device"})` : "ESP32-S3 disconnected",
          data.connected ? "ok" : "warn"
        );
      } else if (data.type === "assistant_response") {
        setFaceState(data.state, data.expression);
        if (data.user_message) {
          const userKey = `u:${data.conversation_id || ""}:${data.user_message}`;
          appendMessage("user", data.user_message, { source: data.source || "sync", dedupKey: userKey });
        }
        const replyKey = `a:${data.conversation_id || ""}:${data.message}`;
        appendMessage("assistant", data.message, {
          source: data.source || "aris",
          audioUrl: data.audio_url,
          dedupKey: replyKey,
        });
        if (data.audio_url) {
          playAudioUrl(data.audio_url);
        }
      } else if (data.type === "error") {
        showToast(data.message || "ARIS processing error", "err");
      }
    };

    ws.onclose = () => {
      setBackendPill("err", `Backend: Reconnecting…`);
      const delay = reconnectDelayMs;
      reconnectDelayMs = Math.min(reconnectDelayMs * 1.5, 10000);
      setTimeout(connectWebSocket, delay);
    };

    ws.onerror = () => {
      setBackendPill("err", "Backend: Connection Error");
    };
  }

  async function sendTextChat(message) {
    const clean = message.trim();
    if (!clean) return;

    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "chat", message: clean, source: "web", session_id: sessionId, speak: true }));
      return;
    }

    // Fallback to REST /api/chat if WebSocket is momentarily disconnected
    try {
      sendBtn.disabled = true;
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: buildAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ message: clean, source: "web", session_id: sessionId, speak: true }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Chat request failed.", "err");
        return;
      }
      appendMessage("user", data.user_message, { source: "web" });
      appendMessage("assistant", data.response, { source: "web", audioUrl: data.audio_url });
      setFaceState(data.state, data.expression);
      if (data.audio_url) playAudioUrl(data.audio_url);
    } catch (err) {
      showToast(`Network error: ${err.message}`, "err");
    } finally {
      sendBtn.disabled = false;
    }
  }

  function encodeWav16k(floatChunks, inputRate) {
    let totalLen = 0;
    for (const c of floatChunks) totalLen += c.length;
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const c of floatChunks) {
      merged.set(c, offset);
      offset += c.length;
    }

    const targetRate = 16000;
    const ratio = inputRate / targetRate;
    const outLen = Math.max(1, Math.floor(merged.length / ratio));
    const pcm16 = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const idx = Math.min(merged.length - 1, Math.floor(i * ratio));
      const s = Math.max(-1, Math.min(1, merged[idx]));
      pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }

    const buffer = new ArrayBuffer(44 + pcm16.byteLength);
    const view = new DataView(buffer);
    const writeStr = (pos, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(pos + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + pcm16.byteLength, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, targetRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, pcm16.byteLength, true);
    new Int16Array(buffer, 44).set(pcm16);
    return new Blob([buffer], { type: "audio/wav" });
  }

  async function toggleMicRecording() {
    if (!isRecording) {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        showToast("Browser microphone API is unavailable on this page.", "err");
        return;
      }
      try {
        mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        recordedSampleRate = audioCtx.sampleRate || 48000;
        const source = audioCtx.createMediaStreamSource(mediaStream);
        scriptNode = audioCtx.createScriptProcessor(4096, 1, 1);
        recordedChunks = [];
        scriptNode.onaudioprocess = (e) => {
          if (isRecording) {
            recordedChunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
          }
        };
        source.connect(scriptNode);
        scriptNode.connect(audioCtx.destination);
        isRecording = true;
        micBtn.classList.add("recording");
        micBtn.setAttribute("aria-pressed", "true");
        micBtnLabel.textContent = "Stop";
        setFaceState("LISTENING", "listening");
      } catch (err) {
        showToast(`Microphone error: ${err.message}`, "err");
      }
      return;
    }

    isRecording = false;
    micBtn.classList.remove("recording");
    micBtn.setAttribute("aria-pressed", "false");
    micBtnLabel.textContent = "Speak";
    if (scriptNode) scriptNode.disconnect();
    if (audioCtx) await audioCtx.close();
    if (mediaStream) mediaStream.getTracks().forEach((t) => t.stop());

    if (!recordedChunks.length) {
      setFaceState("IDLE", "neutral");
      return;
    }

    const wavBlob = encodeWav16k(recordedChunks, recordedSampleRate);
    const form = new FormData();
    form.append("file", wavBlob, "browser_mic.wav");
    form.append("source", "web");
    form.append("session_id", sessionId);
    form.append("speak", "true");

    try {
      micBtn.disabled = true;
      setFaceState("THINKING", "thinking");
      const res = await fetch("/api/audio/turn", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: form,
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Voice processing failed.", "err");
        setFaceState("ERROR", "error");
        return;
      }
      if (data.transcript) appendMessage("user", data.transcript, { source: "web-mic" });
      appendMessage("assistant", data.response, { source: "web", audioUrl: data.audio_url });
      setFaceState(data.state, data.expression);
      if (data.audio_url) playAudioUrl(data.audio_url);
    } catch (err) {
      showToast(`Audio upload error: ${err.message}`, "err");
      setFaceState("ERROR", "error");
    } finally {
      micBtn.disabled = false;
    }
  }

  function clearPendingVisionFile() {
    pendingVisionFile = null;
    if (visionFileInput) visionFileInput.value = "";
    if (visionAttachmentBar) visionAttachmentBar.hidden = true;
    if (visionFileName) visionFileName.textContent = "";
  }

  async function sendVisionImage(file, promptText) {
    const cleanPrompt = (promptText || "").trim() || "Describe what you see in detail.";
    const form = new FormData();
    form.append("file", file, file.name || "image.jpg");
    form.append("prompt", cleanPrompt);
    form.append("source", "web");
    form.append("session_id", sessionId);
    form.append("speak", "true");

    try {
      sendBtn.disabled = true;
      if (visionBtn) visionBtn.disabled = true;
      setFaceState("THINKING", "thinking");
      const res = await fetch("/api/vision/analyze", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: form,
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Vision analysis failed.", "err");
        setFaceState("ERROR", "error");
        return;
      }
      appendMessage("user", data.user_message, { source: "web-vision" });
      appendMessage("assistant", data.response, { source: "web", audioUrl: data.audio_url });
      setFaceState(data.state, data.expression);
      if (data.audio_url) playAudioUrl(data.audio_url);
    } catch (err) {
      showToast(`Vision upload error: ${err.message}`, "err");
      setFaceState("ERROR", "error");
    } finally {
      clearPendingVisionFile();
      sendBtn.disabled = false;
      if (visionBtn) visionBtn.disabled = false;
    }
  }

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = chatInput.value;
    if (pendingVisionFile) {
      const fileToSend = pendingVisionFile;
      chatInput.value = "";
      sendVisionImage(fileToSend, val);
      return;
    }
    if (!val.trim()) return;
    chatInput.value = "";
    sendTextChat(val);
  });

  if (visionBtn && visionFileInput) {
    visionBtn.addEventListener("click", () => visionFileInput.click());
    visionFileInput.addEventListener("change", () => {
      const file = visionFileInput.files && visionFileInput.files[0];
      if (!file) {
        clearPendingVisionFile();
        return;
      }
      pendingVisionFile = file;
      if (visionFileName) visionFileName.textContent = `📷 ${file.name}`;
      if (visionAttachmentBar) visionAttachmentBar.hidden = false;
      if (chatInput) chatInput.focus();
    });
  }
  if (visionClearBtn) {
    visionClearBtn.addEventListener("click", clearPendingVisionFile);
  }

  micBtn.addEventListener("click", toggleMicRecording);

  audioToggleBtn.addEventListener("click", () => {
    browserAudioEnabled = !browserAudioEnabled;
    audioToggleBtn.textContent = browserAudioEnabled ? "🔊 Browser Audio: ON" : "🔇 Browser Audio: OFF";
  });

  clearUiBtn.addEventListener("click", () => {
    renderedKeys.clear();
    chatLog.innerHTML = "";
    if (emptyState) {
      emptyState.style.display = "block";
      chatLog.appendChild(emptyState);
    }
  });

  if (mediaPlayForm) {
    mediaPlayForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const q = (mediaQueryInput && mediaQueryInput.value || "").trim();
      if (!q) return;
      sendMediaControl("play", q);
    });
  }
  if (mediaPauseBtn) mediaPauseBtn.addEventListener("click", () => sendMediaControl("pause"));
  if (mediaResumeBtn) mediaResumeBtn.addEventListener("click", () => sendMediaControl("resume"));
  if (mediaStopBtn) mediaStopBtn.addEventListener("click", () => sendMediaControl("stop"));

  setFaceState("IDLE", "neutral");
  connectWebSocket();
})();
