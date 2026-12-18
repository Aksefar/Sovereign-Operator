"use strict";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const icon = (name) =>
  `<svg aria-hidden="true" class="icon"><use href="/icons.svg#${name}"/></svg>`;
const token = $("meta[name=token]").content;
const dialog = $("dialog");
const system = matchMedia("(prefers-color-scheme: dark)");
const mobile = matchMedia("(max-width:760px)");
const providers = {
  openai: "ChatGPT / OpenAI",
  anthropic: "Claude / Anthropic",
  ollama: "Ollama Local",
  openai_compatible: "Custom OpenAI-Compatible",
};
const labels = {
  read: "Read workspace files",
  execution: "Writes, shell & scripts",
  browser: "Browser automation",
  headed: "Show browser window",
  desktop: "Desktop control",
  services: "Authenticated services",
};
const actions = {
  files: ["list", "read", "write"],
  terminal: ["shell", "script"],
  browser: ["browser.navigate", "service.get"],
  desktop: [
    "desktop.capture",
    "desktop.move",
    "desktop.click",
    "desktop.drag",
    "desktop.scroll",
    "desktop.type",
    "desktop.hotkey",
  ],
};
const numeric = (n) => Number(n).toLocaleString();
const nav = $$("nav a");
let state,
  thread,
  view = location.pathname,
  revision = 0,
  timer,
  toastTimer,
  submitting = false;
const initialModel = view === "/models/new";
if (initialModel) view = "/models";
$$("[data-icon]").forEach((node) => (node.outerHTML = icon(node.dataset.icon)));

// An engraved planet. All linework inherits the theme's foreground color.
function illustration() {
  const rings = Array.from({ length: 24 }, (_, i) => {
    const y = -40 * Math.cos(((i + 1) * Math.PI) / 25);
    const x = Math.sqrt(1600 - y * y);
    return `<path d="M ${-x} ${y} q ${x} ${x * 0.32} ${2 * x} 0"/>`;
  }).join("");
  const stars = [
    [42, 37, 5],
    [194, 106, 4],
    [207, 45, 2.4],
    [67, 114, 2.5],
    [150, 12, 2],
    [77, 21, 1.8],
  ]
    .map(
      ([x, y, r]) =>
        `<path transform="translate(${x} ${y}) scale(${r})" d="M0 -1.5Q0 0 1.25 0Q0 0 0 1.5Q0 0 -1.25 0Q0 0 0 -1.5Z" fill="currentColor" stroke="none"/>`,
    )
    .join("");
  $("#art").innerHTML =
    `<svg viewBox="0 0 240 136" fill="none" stroke="currentColor" aria-hidden="true">
    ${stars}<g transform="translate(120 68) rotate(-23)">
    <ellipse rx="104" ry="20" stroke-dasharray="2 4" opacity=".52"/>
    <ellipse rx="88" ry="16"/>
    <circle r="40" fill="var(--canvas)" stroke-width="1.35"/>
    <g stroke-width=".85">${rings}</g>
    <path d="M-91 0a91 19 0 0 0 182 0" stroke="var(--canvas)" stroke-width="7"/>
    <path d="M-88 0a88 16 0 0 0 176 0M-91 0a91 19 0 0 0 182 0M-104 0a104 20 0 0 0 208 0" stroke-width="1.05"/>
    <circle cx="-71" cy="-14" r="4" fill="var(--canvas)" stroke-width="1.5"/>
    <circle cx="69" cy="14" r="3" fill="currentColor"/>
    <circle cx="62" cy="-29" r="2" fill="currentColor"/>
    </g></svg>`;
}
illustration();

function theme(choice) {
  const dark =
    choice === "system" || !choice ? system.matches : choice === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const label = dark ? "Switch to light mode" : "Switch to dark mode";
  $("#theme").setAttribute("aria-label", label);
  $("#theme").title = label;
  html($("#theme"), icon(dark ? "sun" : "moon"));
}
system.addEventListener("change", () => theme(state?.preferences.theme));
theme();

function html(node, markup) {
  if (node._html !== markup) {
    node.innerHTML = markup;
    node._html = markup;
  }
}
function toast(text) {
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 3600);
}
function report(error) {
  if (dialog.open && $("#error")) {
    $("#error").textContent = error.message;
  } else toast(error.message);
}
async function request(path, data) {
  const response = await fetch(path, {
    headers: { Accept: "application/json" },
    ...(data && {
      method: "POST",
      body: new URLSearchParams({ token, ...data }),
    }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new Error(result.error || "Request failed. Reconnect and try again.");
  return result;
}
async function refresh() {
  clearTimeout(timer);
  const current = ++revision;
  try {
    const next = await request(
      "/operator/state" + (thread == null ? "" : "?thread=" + thread),
    );
    if (current !== revision) return;
    state = next;
    thread = next.thread;
    $("#live").className = "online";
    $("#live").textContent = next.paused ? "Paused" : "Connected";
    render();
  } catch (error) {
    $("#live").className = "";
    $("#live").textContent = "Disconnected";
    if (!(error instanceof TypeError && error.message === "Failed to fetch"))
      console.error(error);
  } finally {
    if (current === revision)
      timer = setTimeout(refresh, state?.busy ? 200 : 2500);
  }
}
function go(path, push = true) {
  view = path;
  if (push && location.pathname !== path) history.pushState({}, "", path);
  if (mobile.matches) document.body.classList.remove("compact");
  if (state) render();
  $("#view").scrollTop = 0;
}
function render() {
  const {
    pending,
    legacy,
    preferences: p,
    models,
    threads,
    messages,
    busy,
  } = state;
  theme(p.theme);
  for (const a of nav) {
    const active = a.pathname === view;
    a.classList.toggle("current", active);
    if (active) $("h1").textContent = a.dataset.view;
  }
  $("#count").textContent = pending.length + legacy.length || "";
  const control = $("#pause");
  control.hidden = false;
  control.title = state.paused ? "Resume operator" : "Pause operator";
  control.setAttribute("aria-label", control.title);
  html(control, icon(state.paused ? "play" : "pause"));
  $("#stop").classList.toggle("running", !!busy);
  html(
    $("#history"),
    threads
      .map(
        (t) =>
          `<button data-thread="${t.id}" class="plain ${thread === t.id && view === "/" ? "current" : ""}">${esc(t.title)}</button>`,
      )
      .join("") || "<p>No chats yet</p>",
  );
  $("#chat").hidden = view !== "/";
  $("#view").hidden = view === "/";
  if (view !== "/") {
    if (dragged) return;
    const content =
      view === "/kanban"
        ? boardView()
        : view === "/skills"
          ? skillsView()
          : view === "/models"
            ? modelView()
            : view === "/settings"
              ? settingsView()
              : approvalView();
    const left = $(".board")?.scrollLeft || 0;
    html(
      $("#view"),
      `<div class="page ${view === "/kanban" ? "wide" : ""}">${content}</div>`,
    );
    if ($(".board")) $(".board").scrollLeft = left;
    return;
  }
  $("#session").hidden = !messages.length;
  html(
    $("#session"),
    `<small>Session #${thread}</small><span class="grow"></span>
    <button class="plain" data-work="record" ${busy || !messages.some((m) => m.verification) ? "disabled" : ""}>${icon("workflow")}Save skill</button>
    <a download href="/operator/trace/${thread}.md" title="Export Markdown">Markdown</a>
    <a download href="/operator/trace/${thread}.json" title="Export JSON">JSON</a>`,
  );
  const enabled = models.filter((m) => m.enabled);
  const ready = enabled.length > 0;
  $("#welcome").hidden = messages.length > 0;
  $("#welcome button").hidden = ready;
  $("#subtitle").textContent = ready
    ? "Ask a question, plan a task, or work on your computer."
    : "Add a model to start chatting, or use a local tool below.";
  const routing = $("#routing");
  routing.dataset.action = ready || models.length ? "models" : "add-model";
  const route =
    enabled.length > 1
      ? "Auto routing"
      : enabled.length
        ? enabled[0].model_name
        : "No model";
  html(
    routing,
    icon("layers") + `<span>${esc(route)}</span>` + icon("chevron-down"),
  );
  html(
    $("#permission"),
    icon("shield-check") +
      (p.browser || p.desktop || p.execution || p.services
        ? "Ask first"
        : p.read
          ? "Read only"
          : "Chat only"),
  );
  $("#send").disabled = state.paused || !!busy || !$("#prompt").value.trim();
  const scroll = $("#scroll");
  const near =
    scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 110;
  const log = $("#messages");
  const changed = log.dataset.thread !== String(thread);
  if (changed) log.replaceChildren();
  log.dataset.thread = thread;
  for (const [index, m] of messages.entries()) {
    let item = log.children[index];
    if (!item) item = log.appendChild(document.createElement("article"));
    item.className = "message " + m.role;
    html(item, bubble(m));
  }
  if (changed || near) scroll.scrollTop = scroll.scrollHeight;
}
function decisions(id, old = false) {
  return `<footer><button data-decision="reject" data-id="${esc(id)}" data-legacy="${old}">Reject</button>
    <button class="primary" data-decision="approve" data-id="${esc(id)}" data-legacy="${old}">Approve</button></footer>`;
}
function args(text) {
  try {
    return `<pre>${esc(JSON.stringify(JSON.parse(text), null, 2))}</pre>`;
  } catch {
    return "<pre>Arguments unavailable after redaction</pre>";
  }
}
function bubble(m) {
  if (m.role === "tool")
    return `<div class="inline">${icon("terminal")}<b>${esc(m.tool)}</b><small>${esc(m.state || m.model)}${m.via ? " · " + esc(m.via) : ""}</small></div>
    ${args(m.arguments)}<div class="output">${esc(m.body)}</div>
    ${m.verification ? `<small class="verified">${icon("check")}Verified · ${esc(m.verification)}</small>` : ""}
    ${m.screenshot ? `<img src="/operator/image/${m.id}" data-image="${m.id}" alt="Screenshot after ${esc(m.tool)}">` : ""}
    ${m.state === "pending" ? `<small>${esc(m.risk)}</small>${decisions(m.action_id)}` : ""}`;
  if (m.role === "user")
    return `${esc(m.body)}<button class="plain promote" data-goal="${m.id}">${icon("columns-3")}${state.cards.some((c) => c.trace === m.id || c.source === "goal:" + m.id) ? "Open on board" : "Add to Kanban"}</button>`;
  if (m.role !== "assistant") return esc(m.body);
  return `<div class="byline"><img src="/logo.svg" width="18" alt="">Operator<small>${esc(m.model)}</small></div><div class="content">${esc(m.body || "Thinking…").replace(/```\w*\n([\s\S]*?)```/g, "<pre>$1</pre>")}</div>`;
}
function approvalView() {
  const cards = state.pending.map(
    (r) => `<article class="approval"><h3>${esc(r.tool)}</h3>
    <small>${esc(r.action_id)} · Expires ${new Date(1000 * r.expires).toLocaleTimeString()}</small>
    ${args(r.arguments)}<p>${esc(r.risk)}</p>${decisions(r.action_id)}</article>`,
  );
  for (const a of state.legacy)
    cards.push(`<article class="approval"><h3>${esc(a.proposed_action)}</h3>
    <small>${esc(a.risk_level)} risk · ${esc(a.tier)}</small><p>${esc(a.source_evidence)}</p><p>${esc(a.recommended_decision)}</p>${decisions(a.action_id, true)}</article>`);
  const approved = state.approved
    .map(
      (a) =>
        `<div class="row"><div><strong>${esc(a.proposed_action)}</strong><small>${esc(a.outcome)}</small></div><button data-brief="${a.action_id}">${state.cards.some((c) => c.source === "brief:" + a.action_id) ? "Open on board" : "Add to Kanban"}</button></div>`,
    )
    .join("");
  return (
    (cards.length
      ? `<h2>Pending approvals</h2>${cards.join("")}`
      : approved
        ? ""
        : `<div class="empty">${icon("shield-check")}<h3>No pending approvals</h3><p>Actions that need your permission will appear here.</p></div>`) +
    (approved ? `<h3 class="group">Approved brief items</h3>${approved}` : "")
  );
}
function toggle(key, name, on) {
  return `<button type="button" class="switch" role="switch" aria-label="${esc(name)}" aria-checked="${!!on}" data-toggle="${esc(key)}"></button>`;
}
function modelView() {
  const { models } = state;
  const add = `<button class="primary" data-action="add-model">${icon("plus")}Add Model</button>`;
  return (
    `<div class="heading"><h2>Models</h2>${add}</div><p>Simple requests favor fast models. Reasoning and computer use favor higher tiers.</p>` +
    (models.length
      ? `<h3 class="group">Configured models</h3>` +
        models
          .map(
            (m) => `<div class="row">
      <div><strong>${esc(m.model_name)}</strong>
      <small>${esc(m.provider_label || providers[m.provider])} · ${esc(m.capability_tier)} · ${esc(m.status.replaceAll("_", " "))}</small>
      <small>${m.tokens_used === null ? "Usage unreported" : numeric(m.tokens_used) + " tokens today"} · ${numeric(m.remaining)} left ${m.last_error ? " · " + esc(m.last_error) : ""}</small></div>
      <button data-test="${esc(m.id)}">Test connection</button><button data-limits="${esc(m.id)}">Edit limits</button>${toggle("model:" + m.id, m.model_name, m.enabled)}</div>`,
          )
          .join("")
      : `<div class="empty">${icon("layers")}<h3>No models connected</h3><p>Connect an API provider or detect installed Ollama models.</p></div>`)
  );
}
function settingsView() {
  const p = state.preferences;
  const help = {
    read: "Read and list files without approval in " + state.workspace,
    execution:
      "Approve each write, scoped command or sandboxed JavaScript expression.",
    browser: "Approve each web action in a temporary Chromium session.",
    headed: "Keep the automated browser visible during a task.",
    desktop:
      "Approve screen capture, mouse and keyboard actions. Input starts after 3 seconds.",
    services:
      "Approve a GET to a fixed host endpoint. Only its status returns to chat.",
  };
  return `<h2>Settings</h2><h3 class="group">Appearance</h3><div class="row"><strong>Theme</strong><span class="grow"></span>
    <div class="segments">${["system", "light", "dark"].map((k) => `<button data-theme-choice="${k}" class="${p.theme === k ? "selected" : ""}">${k[0].toUpperCase() + k.slice(1)}</button>`).join("")}</div></div>
    <h3 class="group">Computer use</h3><p>Tool text returns to enabled models during chat. Stop a turn with Ctrl + Shift + F12.</p>
    <div class="row"><div><strong>Execution policy</strong><small>${p.backend === "sandbox_workspace" ? "Workspace sandbox" : "Local desktop"} · Screenshots stay local</small></div><button data-work="policy">Edit policy</button></div>
    <div class="row"><div><strong>Memory</strong><small>Review sources, confidence and saved notes.</small></div><button data-work="memory">Review memory</button></div>
    ${Object.keys(labels)
      .map(
        (k) =>
          `<div class="row"><div><strong>${labels[k]}</strong><small>${esc(help[k])}</small></div>${toggle(k, labels[k], p[k])}</div>`,
      )
      .join("")}
    <h3 class="group">Phone approvals</h3>
    <div class="row"><div><strong>Remote steering</strong><small>Accept status, pause, resume and task commands from configured senders. Email requires a steering token.</small></div>${toggle("steering", "Remote steering", p.steering)}</div>${[
      "email",
      "sms",
    ]
      .map((channel) => {
        const c = state.phone[channel];
        return `<div class="row"><div><strong>${channel === "sms" ? "SMS · Twilio" : "Email · SMTP & IMAP"}</strong>
      <small>${c.ready ? "Ready" : "Not configured"}${c.tested ? " · Last tested " + new Date(c.tested * 1000).toLocaleString() : ""}</small>
      ${c.error ? `<small class="error">${esc(c.error)}</small>` : ""}</div><button data-alert="${channel}" ${c.ready ? "" : "disabled"}>Send Test Alert</button><button data-phone="${channel}">${c.ready ? "Edit" : "Configure"}</button></div>`;
      })
      .join("")}`;
}

function input(
  name,
  label,
  value = "",
  type = "text",
  attributes = "required",
) {
  return `<label>${esc(label)}<input name="${name}" type="${type}" value="${esc(value)}" ${attributes} autocomplete="off"></label>`;
}
function form(title, content, submit, button = "Save") {
  dialog.className = "";
  dialog.innerHTML = `<form><h2 id="dialog-title">${esc(title)}</h2>${content}<p role="alert" class="error" id="error"></p>
    <footer><button type="button" data-action="cancel">Cancel</button><button type="submit" class="primary">${button}</button></footer></form>`;
  const form = $("dialog form");
  form.onsubmit = async (event) => {
    event.preventDefault();
    const save = form.querySelector("[type=submit]");
    save.disabled = true;
    $("#error").textContent = "";
    try {
      const data = Object.fromEntries(new FormData(form));
      const done = await submit(data);
      if (form.isConnected && done !== false) dialog.close();
      await refresh();
    } catch (error) {
      if (form.isConnected) report(error);
    } finally {
      save.disabled = false;
    }
  };
  if (!dialog.open) dialog.showModal();
  else
    form
      .querySelector(
        ".presets .selected, #tool, input, select, textarea, button",
      )
      ?.focus({ preventScroll: true });
}
let backdrop = false;
function outside(e) {
  const r = dialog.getBoundingClientRect();
  return (
    e.target === dialog &&
    (e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom)
  );
}
dialog.addEventListener(
  "pointerdown",
  (e) =>
    (backdrop =
      outside(e) && !document.activeElement.matches("input,textarea,select")),
);
dialog.addEventListener("click", (e) => {
  if (backdrop && outside(e)) dialog.close();
  backdrop = false;
});
dialog.addEventListener("close", () => {
  backdrop = false;
  if (!dialog.open) dialog.replaceChildren();
});

function addModel(provider = "openai") {
  const local = provider === "ollama",
    custom = provider === "openai_compatible";
  const preset = Object.entries(providers)
    .map(
      ([k, name]) =>
        `<button type="button" data-provider="${k}" aria-pressed="${k === provider}" class="${k === provider ? "selected" : ""}">${name}</button>`,
    )
    .join("");
  const names = { openai: "gpt-4.1", anthropic: "claude-sonnet-4-6" };
  form(
    "Add Model",
    `<div class="presets">${preset}</div>
    ${local ? `<button id="discover" type="button" data-action="detect">${icon("refresh-cw")}Auto-Detect Local Ollama Models</button><p>Import and enable all installed models, or enter one name below.</p>` : ""}
    ${custom ? input("base_url", "Base URL", "", "url") : ""}
    ${local ? "" : input("api_key", custom ? "API key (optional)" : "API key", "", "password", "")}
    ${input("model_name", "Model name", names[provider])}
    <label>Routing tier<select name="capability_tier">${["fast", "balanced", "frontier"].map((t) => `<option value="${t}" ${t === (local ? "fast" : "frontier") ? "selected" : ""}>${t[0].toUpperCase() + t.slice(1)}</option>`).join("")}</select></label>
    <p>Saving enables this model for chat and failover. ${local ? "Ollama must be running on localhost:11434." : "Requests may incur charges. Keys stay in your local .env file."}</p>`,
    async (data) => {
      const result = await request("/operator/model", { provider, ...data });
      if (!result.added.length)
        throw new Error("Already configured. Check Models to enable it.");
      toast("Model added");
    },
  );
}
function editLimits(id) {
  const m = state.models.find((item) => item.id === id);
  form(
    "Edit limits",
    input(
      "daily_token_limit",
      "Daily token limit",
      m.daily_token_limit,
      "number",
      'min="0" required',
    ) +
      input(
        "rpm_limit",
        "Requests per minute",
        m.rpm_limit,
        "number",
        'min="1" required',
      ),
    (data) => request("/models/limits", { ...data, id }),
    "Save limits",
  );
}
function phone(channel) {
  const c = state.phone[channel],
    sms = channel === "sms";
  const fields = sms
    ? input("sid", "Account SID", c.sid) +
      input("number", "Twilio number (E.164)", c.number, "tel") +
      input("recipient", "Your mobile number (E.164)", c.recipient, "tel")
    : ["smtp", "imap"]
        .map(
          (key) =>
            `<div class="columns">${input(key, key.toUpperCase() + " host", c[key])}${input(key + "_port", "Port", c[key + "_port"] || (key === "smtp" ? 465 : 993), "number")}</div>`,
        )
        .join("") +
      input("account", "Mailbox address", c.account, "email") +
      input("recipient", "Your reply address", c.recipient, "email");
  form(
    sms ? "SMS approvals" : "Email approvals",
    fields +
      input(
        "secret",
        sms ? "Auth token" : "App password",
        "",
        "password",
        c.ready ? "" : "required",
      ) +
      `<p>${c.ready ? "Re-enter credentials if you change any field. " : ""}Replies are checked every 10 seconds during a pending approval. Protect your phone and inbox.</p>
    ${c.ready ? `<button type="button" data-disconnect="${channel}">Disconnect</button>` : ""}`,
    (data) => request("/operator/phone", { channel, ...data }),
  );
}
function quick(group, selected = actions[group][0]) {
  const [capability, schema] = state.tools[selected];
  const choices = actions[group]
    .map(
      (k) =>
        `<option ${k === selected ? "selected" : ""} value="${k}">${k.split(".").at(-1)}</option>`,
    )
    .join("");
  const fields = Object.entries(schema)
    .map(([key, kind]) => {
      const title = key[0].toUpperCase() + key.slice(1);
      if (kind.includes("|"))
        return `<label>${title}<select name="${key}">${kind
          .split("|")
          .map((k) => `<option>${k}</option>`)
          .join("")}</select></label>`;
      if (["text", "input", "code"].includes(key))
        return `<label>${key === "code" ? "JavaScript expression" : title}<textarea rows="3" name="${key}" ${key === "code" ? "required" : ""}></textarea></label>`;
      return input(
        key,
        key === "path" ? "File name" : title,
        "",
        kind === "integer" ? "number" : key === "url" ? "url" : "text",
        selected === "shell" ? "" : "required",
      );
    })
    .join("");
  const enabled = state.preferences[capability];
  const help = {
    files: state.workspace,
    terminal:
      selected === "script"
        ? "The expression receives input as a string. No network or file access."
        : "Use a workspace file for commands other than pwd and ls.",
    desktop:
      "Desktop input starts 3 seconds after approval. Switch focus to the target app.",
    browser:
      selected === "service.get"
        ? "Enter a configured service alias. Credentials stay on the host."
        : "Open an address and capture its text and screenshot. Use chat for multi-step browsing.",
  };
  form(
    group[0].toUpperCase() + group.slice(1),
    `<label>Action<select id="tool" name="tool">${choices}</select></label>
    ${enabled ? fields + `<p>${esc(help[group])}</p>` : `<p>Enable “${labels[capability]}” in Settings to use this action.</p>`}`,
    async (data) => {
      if (!enabled) {
        go("/settings");
        return;
      }
      const { tool, ...args } = data;
      for (const k in args)
        if (schema[k] === "integer") args[k] = Number(args[k]);
      await send({ tool, arguments: JSON.stringify(args) });
    },
    enabled
      ? capability === "read"
        ? "Run"
        : "Request approval"
      : "Open Settings",
  );
  $("#tool").onchange = (e) => quick(group, e.target.value);
}
async function send(data) {
  if (submitting || state.busy) throw new Error("A turn is already running.");
  submitting = true;
  try {
    const result = await request("/operator/chat", { thread, ...data });
    thread = result.thread;
    if (data.prompt) $("#prompt").value = "";
    await refresh();
    $("#scroll").scrollTop = $("#scroll").scrollHeight;
  } finally {
    submitting = false;
  }
}
$("#composer").onsubmit = async (e) => {
  e.preventDefault();
  const prompt = $("#prompt").value.trim();
  if (!prompt || !state || state.paused || state.busy || submitting) return;
  if (!state.models.some((m) => m.enabled))
    return state.models.length ? go("/models") : addModel();
  try {
    await send({ prompt });
  } catch (error) {
    report(error);
  }
};
$("#prompt").oninput = () =>
  ($("#send").disabled =
    state?.paused || !!state?.busy || !$("#prompt").value.trim());
$("#prompt").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("#composer").requestSubmit();
  }
};
async function halt() {
  await request("/operator/stop", {});
  toast(state?.busy ? "Stopping current turn…" : "No active turn");
  await refresh();
}
document.addEventListener("keydown", (event) => {
  if (event.ctrlKey && event.shiftKey && event.key === "F12") {
    event.preventDefault();
    halt().catch(report);
  }
  if (event.key === "Escape" && mobile.matches && !dialog.open)
    document.body.classList.remove("compact");
});
window.onpopstate = () => {
  if (dialog.open) dialog.close();
  go(
    location.pathname === "/models/new" ? "/models" : location.pathname,
    false,
  );
};
document.addEventListener("click", async (event) => {
  const button = event.target.closest("button,a,[data-image]");
  if (!button || button.disabled || (button.form && button.type === "submit"))
    return;
  const d = button.dataset;
  if (button.matches("a[download]")) return;
  if (button.matches("a")) {
    event.preventDefault();
    go(button.pathname);
    return;
  }
  if (d.action === "menu") return document.body.classList.toggle("compact");
  if (d.action === "cancel") return dialog.close();
  if (!state || (d.provider && button.classList.contains("selected"))) return;
  try {
    if (
      d.work ||
      d.card ||
      d.create ||
      d.goal ||
      d.brief ||
      d.fork ||
      d.inspect
    )
      return await workspaceAction(d);
    if (d.action === "stop") return await halt();
    if (d.action === "add-model" || d.provider) return addModel(d.provider);
    if (d.action === "settings" || d.action === "models")
      return go("/" + d.action);
    if (d.image) {
      dialog.className = "expanded";
      dialog.innerHTML = `<h2 id="dialog-title">Screenshot</h2><img src="/operator/image/${Number(d.image)}" alt="Full screenshot"><footer><button type="button" class="primary" data-action="cancel">Close</button></footer>`;
      dialog.showModal();
      return;
    }
    if (d.quick) return quick(d.quick);
    if (d.limits) return editLimits(d.limits);
    if (d.phone) return phone(d.phone);
    if (d.action === "new" || d.thread) {
      if (dialog.open) dialog.close();
      thread = Number(d.thread || 0);
      $("#prompt").value = "";
      await refresh();
      go("/");
      $("#prompt").focus();
      return;
    }
    button.disabled = true;
    if (d.action === "theme" || d.themeChoice) {
      const choice =
        d.themeChoice ||
        (document.documentElement.dataset.theme === "light" ? "dark" : "light");
      theme(choice);
      await request("/operator/preferences", { theme: choice });
    } else if (d.action === "detect") {
      const result = await request("/operator/model", {
        provider: "ollama",
        discover: "yes",
        capability_tier: $("dialog select").value,
      });
      if (!result.found)
        throw new Error(
          "No installed models found. Install one in Ollama first.",
        );
      toast(
        result.added.length
          ? `Imported ${result.added.length} model(s)`
          : "All models are already configured",
      );
      if (button.isConnected) dialog.close();
    } else if (d.toggle) {
      const enable = button.getAttribute("aria-checked") === "false";
      if (d.toggle.startsWith("model:"))
        await request("/models/toggle", {
          id: d.toggle.slice(6),
          enabled: enable ? "yes" : "no",
        });
      else await request("/operator/preferences", { [d.toggle]: enable });
    } else if (d.test) {
      const result = await request("/models/test", { id: d.test });
      toast(
        result.available
          ? "Available in provider catalog"
          : "Model missing from catalog",
      );
    } else if (d.decision) {
      await request(d.legacy === "true" ? "/decide" : "/operator/decide", {
        id: d.id,
        decision: d.decision,
      });
    } else if (d.alert) {
      const result = await request("/operator/test", { channel: d.alert });
      toast(
        result.ok
          ? "Test alert sent and inbox checked"
          : "Test failed. Check your connection.",
      );
    } else if (d.disconnect) {
      await request("/operator/phone", {
        channel: d.disconnect,
        disconnect: "yes",
      });
      if (button.isConnected) dialog.close();
    } else return;
    await refresh();
  } catch (error) {
    report(error);
  } finally {
    button.disabled = false;
  }
});
refresh().then(() => {
  if (initialModel && state) addModel();
});
