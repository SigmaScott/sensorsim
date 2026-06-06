const state = {
  config: null,
  values: {},
  adcRaw: {},
  outputStates: {},
  online: false,
  mqttConnected: false,
  ws: null,
  reconnectTimer: null,
  editingPin: null,
  draggingPin: null,
};

const gridEl = document.getElementById("channelGrid");
const modalBackdrop = document.getElementById("modalBackdrop");
const channelForm = document.getElementById("channelForm");
const modalTitle = document.getElementById("modalTitle");
const mqttDot = document.getElementById("mqttDot");
const mqttStatusText = document.getElementById("mqttStatusText");
const onlineToggle = document.getElementById("onlineToggle");
const onlineLabel = document.getElementById("onlineLabel");
const settingsPanel = document.getElementById("settingsPanel");
const settingsBtn = document.getElementById("settingsBtn");

function channelByPin(pin) {
  return state.config?.channels?.find((c) => Number(c.pin) === Number(pin)) || null;
}

function pinTypeAllowed(pin, type) {
  if (type === "inadc") return pin >= 1 && pin <= 8;
  if (type === "inp") return pin >= 9 && pin <= 18;
  return pin >= 1 && pin <= 18;
}

function allowedTypesForPin(pin) {
  return ["inadc", "inp", "in", "out"].filter((t) => pinTypeAllowed(pin, t));
}

function formatADC(value) {
  const num = Number(value || 0);
  return Number.isFinite(num) ? num.toFixed(2) : "0.00";
}

function setMqttStatus(connected) {
  state.mqttConnected = !!connected;
  mqttDot.classList.toggle("connected", state.mqttConnected);
  mqttStatusText.textContent = `MQTT: ${state.mqttConnected ? "connected" : "disconnected"}`;
}

function setOnlineState(online) {
  state.online = !!online;
  onlineToggle.checked = state.online;
  onlineLabel.textContent = state.online ? "Online" : "Offline";
}

function wsUrl() {
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  return `${protocol}://${window.location.host}/ws`;
}

function connectWebSocket() {
  if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  const socket = new WebSocket(wsUrl());
  state.ws = socket;

  socket.addEventListener("open", () => {
    if (state.reconnectTimer) {
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
    }
  });

  socket.addEventListener("close", () => {
    scheduleReconnect();
  });

  socket.addEventListener("error", () => {
    socket.close();
  });

  socket.addEventListener("message", (event) => {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      return;
    }
    handleSocketMessage(payload);
  });
}

function scheduleReconnect() {
  if (state.reconnectTimer) return;
  state.reconnectTimer = setTimeout(() => {
    state.reconnectTimer = null;
    connectWebSocket();
  }, 2000);
}

function handleSocketMessage(msg) {
  if (msg.type === "snapshot") {
    state.config = msg.config;
    state.values = msg.state?.values || {};
    state.adcRaw = msg.state?.adc_raw || {};
    state.outputStates = msg.state?.output_states || {};
    setOnlineState(msg.state?.online);
    setMqttStatus(msg.mqtt_connected);
    hydrateSettings();
    renderGrid();
    return;
  }

  if (msg.type === "config_updated") {
    state.config = msg.config;
    hydrateSettings();
    renderGrid();
    return;
  }

  if (msg.type === "value_update" || msg.type === "value_ack") {
    state.values[msg.pin] = msg.value;
    state.adcRaw[msg.pin] = msg.adc_raw;
    refreshWidget(msg.pin);
    return;
  }

  if (msg.type === "snapshot_state") {
    state.values = msg.state?.values || state.values;
    state.adcRaw = msg.state?.adc_raw || state.adcRaw;
    state.outputStates = msg.state?.output_states || state.outputStates;
    setOnlineState(msg.state?.online);
    renderGrid();
    return;
  }

  if (msg.type === "online_status") {
    setOnlineState(msg.online);
    return;
  }

  if (msg.type === "mqtt_status") {
    setMqttStatus(msg.connected);
    return;
  }

  if (msg.type === "output_state") {
    state.outputStates[msg.pin] = Number(msg.state) ? 1 : 0;
    refreshWidget(msg.pin);
  }
}

async function api(path, method = "GET", body = null) {
  const response = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const details = await response.text();
    throw new Error(details || `Request failed: ${response.status}`);
  }
  const contentType = response.headers.get("content-type") || "";
  return contentType.includes("application/json") ? response.json() : null;
}

function renderGrid() {
  if (!state.config) return;
  const order = state.config.layout_order || [];
  gridEl.innerHTML = "";

  order.forEach((pin) => {
    const channel = channelByPin(pin);
    const widget = channel ? renderConfiguredWidget(pin, channel) : renderUnconfiguredWidget(pin);
    widget.dataset.pin = String(pin);
    widget.classList.add("widget");
    widget.draggable = true;
    bindDragAndDrop(widget, pin);
    gridEl.appendChild(widget);
  });
}

function refreshWidget(pin) {
  const current = gridEl.querySelector(`.widget[data-pin='${pin}']`);
  if (!current) return;
  const channel = channelByPin(pin);
  const next = channel ? renderConfiguredWidget(pin, channel) : renderUnconfiguredWidget(pin);
  next.dataset.pin = String(pin);
  next.classList.add("widget");
  next.draggable = true;
  bindDragAndDrop(next, pin);
  current.replaceWith(next);
}

function baseHeader(pin, title) {
  const header = document.createElement("div");
  header.className = "widget-header";
  const h = document.createElement("h3");
  h.className = "widget-title";
  h.textContent = title;
  const badge = document.createElement("span");
  badge.className = "pin-badge";
  badge.textContent = `PIN ${pin}`;
  header.append(h, badge);
  return header;
}

function renderUnconfiguredWidget(pin) {
  const el = document.createElement("article");
  el.classList.add("unconfigured");
  el.append(baseHeader(pin, "Unconfigured"));
  const txt = document.createElement("p");
  txt.textContent = "Click to configure channel";
  txt.className = "state-label";
  el.appendChild(txt);
  el.addEventListener("click", () => openConfigModal(pin));
  return el;
}

function renderConfiguredWidget(pin, channel) {
  const el = document.createElement("article");
  el.append(baseHeader(pin, channel.name || channel.type.toUpperCase()));

  if (channel.type === "inadc") {
    const value = Number(state.values[pin] ?? channel.default_value ?? channel.min_value ?? 0);
    const valueEl = document.createElement("div");
    valueEl.className = "adc-value";
    valueEl.innerHTML = `${formatADC(value)}<span class='unit'>${channel.unit_label || ""}</span>`;
    el.appendChild(valueEl);

    if (channel.widget_style === "knob") {
      el.appendChild(buildKnob(pin, channel));
    } else {
      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = channel.min_value;
      slider.max = channel.max_value;
      slider.step = ((channel.max_value - channel.min_value) / 255 || 0.1).toString();
      slider.value = String(value);
      slider.className = "slider";
      slider.addEventListener("input", () => pushValue(pin, Number(slider.value)));
      el.appendChild(slider);
    }
  } else if (channel.type === "in" || channel.type === "inp") {
    const checked = Number(state.values[pin] || 0) === 1;
    const wrap = document.createElement("label");
    wrap.className = "switch";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = checked;
    const track = document.createElement("span");
    track.className = "switch-track";
    input.addEventListener("change", () => pushValue(pin, input.checked ? 1 : 0));
    wrap.append(input, track);
    el.appendChild(wrap);

    const label = document.createElement("div");
    label.className = "state-label";
    label.textContent = checked ? channel.state_1_label || "On" : channel.state_0_label || "Off";
    el.appendChild(label);
  } else {
    const out = Number(state.outputStates[pin] || 0) === 1;
    const indicator = document.createElement("div");
    indicator.className = "output-indicator";

    const color = out ? channel.state_1_color || "#22d3a3" : channel.state_0_color || "#3f4956";
    indicator.style.background = color;
    indicator.style.setProperty("--lit-color", color);
    const lit = out ? !!channel.state_1_lit : !!channel.state_0_lit;
    indicator.classList.toggle("lit", lit);
    el.appendChild(indicator);

    const label = document.createElement("div");
    label.className = "state-label";
    label.textContent = out ? channel.state_1_label || "On" : channel.state_0_label || "Off";
    el.appendChild(label);
  }

  el.addEventListener("dblclick", () => openConfigModal(pin));
  return el;
}

function buildKnob(pin, channel) {
  const wrap = document.createElement("div");
  wrap.className = "knob-wrap";
  const value = Number(state.values[pin] ?? channel.default_value ?? channel.min_value ?? 0);
  const min = Number(channel.min_value ?? 0);
  const max = Number(channel.max_value ?? 100);
  const progress = Math.min(Math.max((value - min) / (max - min), 0), 1);
  const circumference = 2 * Math.PI * 30;
  const angle = -130 + progress * 260;

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.classList.add("knob");
  svg.innerHTML = `
    <circle class="track" cx="50" cy="50" r="30"></circle>
    <circle class="progress" cx="50" cy="50" r="30" stroke-dasharray="${circumference}" stroke-dashoffset="${circumference * (1 - progress)}"></circle>
    <line class="pointer" x1="50" y1="50" x2="50" y2="24" transform="rotate(${angle} 50 50)"></line>
  `;

  let dragging = false;
  const updateFromClient = (clientX, clientY) => {
    const rect = svg.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const dx = clientX - cx;
    const dy = clientY - cy;
    let deg = (Math.atan2(dy, dx) * 180) / Math.PI + 90;
    while (deg < -180) deg += 360;
    while (deg > 180) deg -= 360;
    const clamped = Math.max(-130, Math.min(130, deg));
    const ratio = (clamped + 130) / 260;
    const next = min + ratio * (max - min);
    pushValue(pin, next);
  };

  svg.addEventListener("mousedown", (e) => {
    dragging = true;
    svg.classList.add("dragging");
    updateFromClient(e.clientX, e.clientY);
  });

  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    updateFromClient(e.clientX, e.clientY);
  });

  window.addEventListener("mouseup", () => {
    dragging = false;
    svg.classList.remove("dragging");
  });

  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? -1 : 1;
    const step = (max - min) / 255;
    const current = Number(state.values[pin] ?? value);
    pushValue(pin, current + delta * step * 4);
  });

  wrap.appendChild(svg);
  const hint = document.createElement("div");
  hint.className = "state-label";
  hint.textContent = "Drag or scroll";
  wrap.appendChild(hint);
  return wrap;
}

function bindDragAndDrop(widget, pin) {
  widget.addEventListener("dragstart", (e) => {
    state.draggingPin = pin;
    widget.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
  });

  widget.addEventListener("dragend", () => {
    widget.classList.remove("dragging");
    state.draggingPin = null;
    document.querySelectorAll(".widget.drag-over").forEach((el) => el.classList.remove("drag-over"));
  });

  widget.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (state.draggingPin === pin) return;
    widget.classList.add("drag-over");
  });

  widget.addEventListener("dragleave", () => {
    widget.classList.remove("drag-over");
  });

  widget.addEventListener("drop", async (e) => {
    e.preventDefault();
    widget.classList.remove("drag-over");
    const from = state.draggingPin;
    const to = pin;
    if (!from || from === to || !state.config) return;

    const order = [...state.config.layout_order];
    const fromIdx = order.indexOf(from);
    const toIdx = order.indexOf(to);
    if (fromIdx < 0 || toIdx < 0) return;
    order.splice(fromIdx, 1);
    order.splice(toIdx, 0, from);

    state.config.layout_order = order;
    renderGrid();
    try {
      await api("/api/config/layout", "PUT", { layout_order: order });
    } catch (err) {
      console.error(err);
      await fetchConfig();
    }
  });
}

function openConfigModal(pin) {
  state.editingPin = pin;
  modalTitle.textContent = `Configure Pin ${pin}`;
  const existing = channelByPin(pin);

  const typeOptions = allowedTypesForPin(pin)
    .map((t) => `<option value="${t}">${t}</option>`)
    .join("");
  channelForm.innerHTML = `
    <label>Type
      <select name="type" id="cfgType">${typeOptions}</select>
    </label>
    <label>Name
      <input name="name" type="text" placeholder="Optional display name" />
    </label>
    <div id="dynamicFields" style="display: contents;"></div>
  `;

  const typeEl = channelForm.querySelector("#cfgType");
  const nameEl = channelForm.querySelector("input[name='name']");

  typeEl.value = existing?.type || allowedTypesForPin(pin)[0];
  nameEl.value = existing?.name || "";

  const renderDynamic = () => {
    const t = typeEl.value;
    const d = channelForm.querySelector("#dynamicFields");
    if (t === "inadc") {
      d.innerHTML = `
        <label>Unit Label <input name="unit_label" type="text" value="${existing?.unit_label || ""}" /></label>
        <label>Min Value <input name="min_value" type="number" step="any" value="${existing?.min_value ?? 0}" /></label>
        <label>Max Value <input name="max_value" type="number" step="any" value="${existing?.max_value ?? 100}" /></label>
        <label>Default Value <input name="default_value" type="number" step="any" value="${existing?.default_value ?? 0}" /></label>
        <label>Widget Style
          <select name="widget_style">
            <option value="slider" ${existing?.widget_style === "slider" ? "selected" : ""}>slider</option>
            <option value="knob" ${existing?.widget_style === "knob" ? "selected" : ""}>knob</option>
          </select>
        </label>
      `;
      return;
    }

    d.innerHTML = `
      <label>Default State
        <select name="default_value">
          <option value="0" ${Number(existing?.default_value || 0) === 0 ? "selected" : ""}>0</option>
          <option value="1" ${Number(existing?.default_value || 0) === 1 ? "selected" : ""}>1</option>
        </select>
      </label>
      <label>State 0 Label <input name="state_0_label" type="text" value="${existing?.state_0_label || "Off"}" /></label>
      <label>State 1 Label <input name="state_1_label" type="text" value="${existing?.state_1_label || "On"}" /></label>
      <label>State 0 Color <input name="state_0_color" type="color" value="${existing?.state_0_color || "#3f4956"}" /></label>
      <label>State 1 Color <input name="state_1_color" type="color" value="${existing?.state_1_color || "#22d3a3"}" /></label>
      <label>State 0 Lit
        <select name="state_0_lit"><option value="false">false</option><option value="true" ${existing?.state_0_lit ? "selected" : ""}>true</option></select>
      </label>
      <label>State 1 Lit
        <select name="state_1_lit"><option value="false" ${!existing?.state_1_lit ? "selected" : ""}>false</option><option value="true" ${existing?.state_1_lit ? "selected" : ""}>true</option></select>
      </label>
    `;
  };

  typeEl.addEventListener("change", renderDynamic);
  renderDynamic();
  modalBackdrop.classList.remove("hidden");
}

function closeModal() {
  state.editingPin = null;
  modalBackdrop.classList.add("hidden");
}

function parseFormData() {
  const data = new FormData(channelForm);
  const type = data.get("type");
  const payload = {
    type,
    name: data.get("name") || null,
  };
  if (type === "inadc") {
    payload.unit_label = data.get("unit_label") || null;
    payload.min_value = Number(data.get("min_value"));
    payload.max_value = Number(data.get("max_value"));
    payload.default_value = Number(data.get("default_value"));
    payload.widget_style = data.get("widget_style") || "slider";
  } else {
    payload.default_value = Number(data.get("default_value") || 0) ? 1 : 0;
    payload.state_0_label = data.get("state_0_label") || "Off";
    payload.state_1_label = data.get("state_1_label") || "On";
    payload.state_0_color = data.get("state_0_color") || "#3f4956";
    payload.state_1_color = data.get("state_1_color") || "#22d3a3";
    payload.state_0_lit = data.get("state_0_lit") === "true";
    payload.state_1_lit = data.get("state_1_lit") === "true";
  }
  return payload;
}

async function saveChannel() {
  if (!state.editingPin) return;
  const payload = parseFormData();
  await api(`/api/config/channel/${state.editingPin}`, "PUT", payload);
  closeModal();
}

async function deleteChannel() {
  if (!state.editingPin) return;
  await api(`/api/config/channel/${state.editingPin}`, "DELETE");
  closeModal();
}

async function setChannelDefault() {
  if (!state.editingPin) return;
  const type = channelForm.querySelector("select[name='type']")?.value;
  if (!type) return;
  const payload = { type };
  if (type === "inadc") {
    payload.min_value = 0;
    payload.max_value = 100;
    payload.default_value = 0;
    payload.widget_style = "slider";
    payload.unit_label = null;
  } else {
    payload.default_value = 0;
    payload.state_0_label = "Off";
    payload.state_1_label = "On";
    payload.state_0_color = "#3f4956";
    payload.state_1_color = "#22d3a3";
    payload.state_0_lit = false;
    payload.state_1_lit = true;
  }
  await api(`/api/config/channel/${state.editingPin}`, "PUT", payload);
  closeModal();
}

function hydrateSettings() {
  if (!state.config) return;
  const form = document.getElementById("settingsForm");
  form.host.value = state.config.mqtt.host || "";
  form.port.value = state.config.mqtt.port || 1883;
  form.username.value = state.config.mqtt.username || "";
  form.password.value = state.config.mqtt.password || "";
  form.device_id.value = state.config.device.id || "";
  form.web_port.value = state.config.device.web_port || "";
}

async function saveSettings() {
  const form = document.getElementById("settingsForm");
  await api("/api/config/mqtt", "PUT", {
    host: form.host.value,
    port: Number(form.port.value || 1883),
    username: form.username.value || null,
    password: form.password.value || null,
  });
  await api("/api/config/device", "PUT", {
    id: form.device_id.value,
  });
  settingsPanel.classList.add("hidden");
}

function sendWSValue(pin, value) {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
    api(`/api/sim/value/${pin}`, "POST", { value }).catch(console.error);
    return;
  }
  state.ws.send(JSON.stringify({ type: "set_value", pin, value }));
}

function pushValue(pin, value) {
  const channel = channelByPin(pin);
  if (!channel) return;

  let next = value;
  if (channel.type === "inadc") {
    const min = Number(channel.min_value ?? 0);
    const max = Number(channel.max_value ?? 100);
    next = Math.min(Math.max(Number(next), min), max);
  } else {
    next = Number(next) ? 1 : 0;
  }

  state.values[pin] = next;
  refreshWidget(pin);
  sendWSValue(pin, next);
}

async function fetchConfig() {
  const cfg = await api("/api/config", "GET");
  state.config = cfg;
  hydrateSettings();
  renderGrid();
}

function initEvents() {
  document.getElementById("modalClose").addEventListener("click", closeModal);
  modalBackdrop.addEventListener("click", (e) => {
    if (e.target === modalBackdrop) closeModal();
  });
  document.getElementById("saveBtn").addEventListener("click", () => saveChannel().catch(alertError));
  document.getElementById("deleteBtn").addEventListener("click", () => deleteChannel().catch(alertError));
  document.getElementById("resetDefaultBtn").addEventListener("click", () => setChannelDefault().catch(alertError));

  onlineToggle.addEventListener("change", () => {
    api("/api/sim/online", "POST", { online: onlineToggle.checked }).catch(alertError);
  });

  settingsBtn.addEventListener("click", () => {
    settingsPanel.classList.toggle("hidden");
  });
  document.getElementById("settingsCancel").addEventListener("click", () => settingsPanel.classList.add("hidden"));
  document.getElementById("settingsSave").addEventListener("click", () => saveSettings().catch(alertError));
}

function alertError(err) {
  console.error(err);
  const message = typeof err === "string" ? err : err?.message || "Request failed";
  window.alert(message);
}

async function boot() {
  initEvents();
  await fetchConfig();
  connectWebSocket();
}

boot().catch(alertError);
