(() => {
  const qs = new URLSearchParams(window.location.search);
  const queryToken = qs.get("token");
  let token = queryToken || sessionStorage.getItem("micbridge_token") || "";
  if (queryToken) {
    sessionStorage.setItem("micbridge_token", queryToken);
    // Remove token from browser URL bar & history immediately
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch {}
  }

  const els = {
    statusDot: document.getElementById("statusDot"),
    connBadge: document.getElementById("connBadge"),
    pinCard: document.getElementById("pinCard"),
    pinInput: document.getElementById("pinInput"),
    pinSubmitBtn: document.getElementById("pinSubmitBtn"),
    pinError: document.getElementById("pinError"),
    mainCard: document.getElementById("mainCard"),
    stateTitle: document.getElementById("stateTitle"),
    stateSub: document.getElementById("stateSub"),
    localMeterFill: document.getElementById("localMeterFill"),
    meterDb: document.getElementById("meterDb"),
    alertBanner: document.getElementById("alertBanner"),
    iosHintBanner: document.getElementById("iosHintBanner"),
    toggleStreamBtn: document.getElementById("toggleStreamBtn"),
    toggleStreamText: document.getElementById("toggleStreamText"),
    muteBtn: document.getElementById("muteBtn"),
    muteBtnText: document.getElementById("muteBtnText"),
    revokeBtn: document.getElementById("revokeBtn"),
    presetBtns: Array.from(document.querySelectorAll(".preset-btn")),
    rttVal: document.getElementById("rttVal"),
    bufVal: document.getElementById("bufVal"),
    srVal: document.getElementById("srVal"),
    optAec: document.getElementById("optAec"),
    optNs: document.getElementById("optNs"),
    optAgc: document.getElementById("optAgc"),
    wakeStatus: document.getElementById("wakeStatus"),
  };

  if (/iPhone|iPad/i.test(navigator.userAgent || "")) {
    els.iosHintBanner.classList.remove("hidden");
  }

  let ws = null;
  let authed = false;
  let wantStream = false;
  let localMuted = false;
  let pcMuted = false;
  let audioCtx = null;
  let mediaStream = null;
  let sourceNode = null;
  let captureNode = null;
  let silentGain = null;
  let seq = 0;
  let pingTimer = null;
  let reconnectTimer = null;
  let reconnectDelay = 600;
  let reconnectFails = 0;
  let lastRtt = null;
  let wakeLock = null;
  let intentionalClose = false;

  const PRESETS = {
    call: { aec: true, ns: true, agc: false },
    raw: { aec: false, ns: false, agc: false },
    far: { aec: true, ns: true, agc: true },
  };

  function detectDeviceName() {
    const ua = navigator.userAgent || "";
    if (/iPhone/i.test(ua)) return "iPhone 浏览器";
    if (/iPad/i.test(ua)) return "iPad 浏览器";
    if (/Android/i.test(ua)) return "Android 浏览器";
    return "移动浏览器";
  }

  function showAlert(text, kind = "error") {
    if (!text) {
      els.alertBanner.classList.add("hidden");
      return;
    }
    els.alertBanner.textContent = text;
    els.alertBanner.className = kind === "warn" ? "alert warn" : "alert";
  }

  function setStatus(dotClass, badge, title, sub) {
    els.statusDot.className = "dot" + (dotClass ? " " + dotClass : "");
    els.connBadge.textContent = badge;
    if (title !== undefined) els.stateTitle.textContent = title;
    if (sub !== undefined) els.stateSub.textContent = sub;
  }

  function updateMuteUI() {
    const effective = localMuted || pcMuted;
    els.muteBtn.classList.toggle("muted", effective);
    if (pcMuted && !localMuted) {
      els.muteBtnText.textContent = "电脑端已静音";
    } else if (localMuted) {
      els.muteBtnText.textContent = "取消静音";
    } else {
      els.muteBtnText.textContent = "静音";
    }
    if (wantStream && ws && ws.readyState === WebSocket.OPEN && authed) {
      if (effective) {
        setStatus("muted", "已静音", "当前静音中", pcMuted ? "电脑端已开启全局静音" : "点击下方按钮恢复收音");
      } else {
        setStatus("live", "传输中", "正在实时输入到电脑", "请保持此页面在前台以获得最低延迟");
      }
    }
  }

  function syncPresetHighlight() {
    const aec = els.optAec.checked;
    const ns = els.optNs.checked;
    const agc = els.optAgc.checked;
    els.presetBtns.forEach((btn) => {
      const p = PRESETS[btn.dataset.preset];
      const match = p && p.aec === aec && p.ns === ns && p.agc === agc;
      btn.classList.toggle("active", !!match);
    });
  }

  function updateMeter(floatSamples) {
    let sum = 0;
    for (let i = 0; i < floatSamples.length; i++) {
      const s = floatSamples[i];
      sum += s * s;
    }
    const rms = Math.sqrt(sum / Math.max(1, floatSamples.length));
    const db = rms > 1e-5 ? 20 * Math.log10(rms) : -90;
    const pct = Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
    els.localMeterFill.style.width = `${pct.toFixed(1)}%`;
    els.meterDb.textContent = db <= -65 ? "-∞ dB" : `${db.toFixed(1)} dB`;
  }

  function encodePacket(floatSamples) {
    const buf = new ArrayBuffer(8 + floatSamples.length * 2);
    const view = new DataView(buf);
    view.setUint32(0, seq >>> 0, true);
    view.setUint32(4, Math.floor(performance.now()) >>> 0, true);
    seq += 1;
    let offset = 8;
    for (let i = 0; i < floatSamples.length; i++) {
      let s = floatSamples[i];
      if (localMuted || pcMuted) s = 0;
      s = Math.max(-1, Math.min(1, s));
      view.setInt16(offset, s < 0 ? Math.round(s * 32768) : Math.round(s * 32767), true);
      offset += 2;
    }
    return buf;
  }

  function sendHello() {
    if (!ws || ws.readyState !== WebSocket.OPEN || !authed) return;
    const sr = audioCtx ? audioCtx.sampleRate : 48000;
    ws.send(
      JSON.stringify({
        type: "hello",
        sampleRate: sr,
        deviceName: detectDeviceName(),
      })
    );
    els.srVal.textContent = `${(sr / 1000).toFixed(1)} kHz`;
  }

  function connectWS() {
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) {
      return;
    }
    if (!token) {
      els.pinCard.classList.remove("hidden");
      setStatus("", "待配对", "需要配对码", "请输入电脑端显示的 6 位数字配对码");
      return;
    }
    intentionalClose = false;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/audio?token=${encodeURIComponent(token)}`;
    setStatus("", "连接中", "正在连接电脑...", "请确保手机与电脑网络连通");

    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      reconnectDelay = 600;
      reconnectFails = 0;
      startPingLoop();
    };

    ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") return;
      let data;
      try {
        data = JSON.parse(ev.data);
      } catch {
        return;
      }

      if (data.type === "auth_ok") {
        authed = true;
        els.revokeBtn.disabled = false;
        els.pinCard.classList.add("hidden");
        els.pinError.classList.add("hidden");
        showAlert("");
        sendHello();
        if (wantStream) {
          updateMuteUI();
        } else {
          setStatus("live", "已连接", "已连接电脑", "点击下方按钮开始传输麦克风");
        }
      } else if (data.type === "auth_fail" || data.type === "auth_required") {
        authed = false;
        els.revokeBtn.disabled = true;
        els.pinCard.classList.remove("hidden");
        if (data.reason) {
          els.pinError.textContent = data.reason;
          els.pinError.classList.remove("hidden");
        }
        setStatus("warn", "配对失败", "配对码错误", "请重新输入电脑端显示的 6 位配对码");
      } else if (data.type === "auth_locked" || data.type === "session_locked") {
        authed = false;
        intentionalClose = true;
        els.revokeBtn.disabled = true;
        setStatus("warn", "已拦截", "连接被拒绝", data.reason || "请检查电脑端提示");
        showAlert(data.reason || "连接已被电脑端安全策略拦截");
        stopCapture();
      } else if (data.type === "state") {
        pcMuted = !!data.muted;
        updateMuteUI();
      } else if (data.type === "pong") {
        const now = performance.now();
        if (typeof data.t === "number") {
          lastRtt = Math.max(0, Math.round(now - data.t));
          els.rttVal.textContent = `${lastRtt} ms`;
        }
        if (typeof data.buffer_ms === "number") {
          els.bufVal.textContent = `${data.buffer_ms.toFixed(0)} ms`;
        }
        pcMuted = !!data.muted;
        updateMuteUI();
        if (data.howling) {
          showAlert("检测到啸叫风险！请确认电脑输出选择的是 VB-Cable 或佩戴耳机。", "warn");
        } else if (data.clipping) {
          showAlert("音量过载削波，请稍微远离手机麦克风或降低电脑端增益。", "warn");
        } else if (wantStream) {
          showAlert("");
        }
      }
    };

    ws.onclose = (ev) => {
      authed = false;
      els.revokeBtn.disabled = true;
      stopPingLoop();
      if (ev.code === 4001) {
        intentionalClose = true;
        setStatus("warn", "已切换", "已在另一设备连接", "如需恢复请刷新页面或重新点击开始");
        stopCapture();
        return;
      }
      if (ev.code === 4000) {
        intentionalClose = true;
        setStatus("", "已断开", "连接已销毁/断开", "如需再次使用请重新扫描电脑端二维码");
        stopCapture();
        return;
      }
      if (ev.code === 4003 || ev.code === 4008) {
        intentionalClose = true;
        stopCapture();
        return;
      }
      reconnectFails += 1;
      setStatus("warn", "连接中断", "连接已断开，正在重连...", "请检查 Wi-Fi 或 USB 数据线");
      if (reconnectFails >= 3) {
        showAlert("多次重连失败：请确认手机与电脑在同一 Wi-Fi，且电脑端已放行防火墙端口 8443。", "warn");
      }
      if (!intentionalClose) {
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(connectWS, reconnectDelay);
        reconnectDelay = Math.min(3000, Math.round(reconnectDelay * 1.5));
      }
    };

    ws.onerror = () => {};
  }

  function startPingLoop() {
    stopPingLoop();
    pingTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN && authed) {
        ws.send(JSON.stringify({ type: "ping", t: performance.now(), rtt: lastRtt }));
      }
    }, 1500);
  }

  function stopPingLoop() {
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) {
      els.wakeStatus.textContent = "保持屏幕常亮：当前浏览器不支持（请调长息屏时间）";
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      els.wakeStatus.textContent = "保持屏幕常亮：已开启";
      wakeLock.addEventListener("release", () => {
        els.wakeStatus.textContent = "保持屏幕常亮：已暂停";
      });
    } catch {
      els.wakeStatus.textContent = "保持屏幕常亮：未授权";
    }
  }

  async function releaseWakeLock() {
    if (wakeLock) {
      try { await wakeLock.release(); } catch {}
      wakeLock = null;
    }
    els.wakeStatus.textContent = "保持屏幕常亮：待机";
  }

  function handleCapturedChunk(floatSamples) {
    if (!wantStream) return;
    if (localMuted || pcMuted) {
      els.localMeterFill.style.width = "0%";
      els.meterDb.textContent = "静音";
    } else {
      updateMeter(floatSamples);
    }
    if (ws && ws.readyState === WebSocket.OPEN && authed) {
      ws.send(encodePacket(floatSamples));
    }
  }

  async function startCapture() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showAlert("当前浏览器禁止访问麦克风。请确认通过 HTTPS 或 USB 本地地址 (127.0.0.1) 打开本页面。");
      return false;
    }

    try {
      const constraints = {
        audio: {
          channelCount: 1,
          echoCancellation: els.optAec.checked,
          noiseSuppression: els.optNs.checked,
          autoGainControl: els.optAgc.checked,
        },
        video: false,
      };
      mediaStream = await navigator.mediaDevices.getUserMedia(constraints);
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      try {
        audioCtx = new AudioCtx({ latencyHint: "interactive", sampleRate: 48000 });
      } catch {
        audioCtx = new AudioCtx({ latencyHint: "interactive" });
      }
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      sourceNode = audioCtx.createMediaStreamSource(mediaStream);
      silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;

      let workletOk = false;
      if (audioCtx.audioWorklet) {
        try {
          await audioCtx.audioWorklet.addModule("/worklet.js");
          captureNode = new AudioWorkletNode(audioCtx, "mic-capture-processor");
          captureNode.port.onmessage = (ev) => handleCapturedChunk(ev.data);
          sourceNode.connect(captureNode);
          captureNode.connect(silentGain);
          silentGain.connect(audioCtx.destination);
          workletOk = true;
        } catch {
          workletOk = false;
        }
      }

      if (!workletOk) {
        const scriptNode = audioCtx.createScriptProcessor(512, 1, 1);
        scriptNode.onaudioprocess = (ev) => {
          handleCapturedChunk(ev.inputBuffer.getChannelData(0));
        };
        captureNode = scriptNode;
        sourceNode.connect(scriptNode);
        scriptNode.connect(silentGain);
        silentGain.connect(audioCtx.destination);
      }

      wantStream = true;
      seq = 0;
      els.toggleStreamBtn.classList.add("active");
      els.toggleStreamText.textContent = "停止传输";
      els.muteBtn.disabled = false;
      showAlert("");
      sendHello();
      await requestWakeLock();
      updateMuteUI();
      return true;
    } catch (err) {
      showAlert(`无法开启麦克风：${err && err.message ? err.message : err}`);
      await stopCapture();
      return false;
    }
  }

  async function stopCapture() {
    wantStream = false;
    if (captureNode) {
      try {
        captureNode.disconnect();
        if (captureNode.port) captureNode.port.onmessage = null;
        if ("onaudioprocess" in captureNode) captureNode.onaudioprocess = null;
      } catch {}
      captureNode = null;
    }
    if (sourceNode) {
      try { sourceNode.disconnect(); } catch {}
      sourceNode = null;
    }
    if (silentGain) {
      try { silentGain.disconnect(); } catch {}
      silentGain = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    if (audioCtx) {
      try { await audioCtx.close(); } catch {}
      audioCtx = null;
    }
    await releaseWakeLock();
    els.toggleStreamBtn.classList.remove("active");
    els.toggleStreamText.textContent = "开始传输";
    els.muteBtn.disabled = true;
    els.localMeterFill.style.width = "0%";
    els.meterDb.textContent = "-∞ dB";
    if (authed) {
      setStatus("live", "已连接", "已暂停传输", "点击下方按钮可重新开始传输");
    }
  }

  els.toggleStreamBtn.addEventListener("click", async () => {
    if (wantStream) {
      await stopCapture();
    } else {
      connectWS();
      await startCapture();
    }
  });

  els.muteBtn.addEventListener("click", () => {
    localMuted = !localMuted;
    if (ws && ws.readyState === WebSocket.OPEN && authed) {
      ws.send(JSON.stringify({ type: "client_mute", muted: localMuted }));
    }
    updateMuteUI();
  });

  els.revokeBtn.addEventListener("click", async () => {
    intentionalClose = true;
    clearTimeout(reconnectTimer);
    sessionStorage.removeItem("micbridge_token");
    token = "";
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "revoke" }));
    }
    await stopCapture();
    setStatus("", "已销毁", "已断开并作废配对码", "下次使用请重新扫描电脑端二维码");
  });

  els.presetBtns.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const p = PRESETS[btn.dataset.preset];
      if (!p) return;
      els.optAec.checked = p.aec;
      els.optNs.checked = p.ns;
      els.optAgc.checked = p.agc;
      syncPresetHighlight();
      if (wantStream) {
        await stopCapture();
        await startCapture();
      }
    });
  });

  els.pinSubmitBtn.addEventListener("click", () => {
    const val = els.pinInput.value.trim();
    if (!/^\d{6}$/.test(val)) {
      els.pinError.textContent = "请输入完整的 6 位数字配对码。";
      els.pinError.classList.remove("hidden");
      return;
    }
    token = val;
    sessionStorage.setItem("micbridge_token", token);
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "auth", pin: token }));
    } else {
      connectWS();
    }
  });

  [els.optAec, els.optNs, els.optAgc].forEach((opt) => {
    opt.addEventListener("change", async () => {
      syncPresetHighlight();
      if (wantStream) {
        await stopCapture();
        await startCapture();
      }
    });
  });

  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible" && wantStream) {
      if (audioCtx && audioCtx.state === "suspended") {
        try { await audioCtx.resume(); } catch {}
      }
      await requestWakeLock();
      if (!ws || ws.readyState === WebSocket.CLOSED) {
        connectWS();
      }
    }
  });

  if (!window.isSecureContext) {
    showAlert("提示：当前为非安全连接 (HTTP)，手机浏览器将禁用麦克风。请使用 HTTPS 二维码或 Android USB 本地连接。", "warn");
  }

  syncPresetHighlight();
  connectWS();
})();
