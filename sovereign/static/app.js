"use strict";
const $ = (selector) => document.querySelector(selector);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[c],
  );
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`;
const fmt = (n) => Number(n).toLocaleString("en-US", { maximumFractionDigits: 1 });
const utc = (ts) => new Date(ts * 1000).toISOString().slice(11, 19);
const stamp = (ts) =>
  ts ? new Date(ts * 1000).toISOString().slice(0, 19).replace("T", " ") + " UTC" : "Never";
function ago(ts) {
  if (!ts) return "No heartbeat";
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - ts));
  return seconds < 60
    ? `${seconds}s ago`
    : seconds < 3600
      ? `${Math.floor(seconds / 60)}m ago`
      : `${Math.floor(seconds / 3600)}h ago`;
}
const pill = (text, color = "") => `<span class="pill ${color}">${esc(text)}</span>`;
const empty = (text) => `<div class="empty">${icon("inbox")}<span>${esc(text)}</span></div>`;
const link = (url, text) => `<a class="link" href="${url}">${text} ${icon("arrow-right")}</a>`;
const btn = (action, text, symbol, cls = "", attrs = "") =>
  `<button class="${cls}" data-action="${action}" ${attrs}>${symbol ? icon(symbol) : ""}${esc(text)}</button>`;
const smallBtn = (action, title, symbol, attrs = "") =>
  btn(action, "", symbol, "plain", `title="${title}" aria-label="${title}" ${attrs}`);
const page = location.pathname;
const pages = [
  ["Operations"],
  ["/", "Mission Control", "layout-dashboard"],
  ["/activity", "Live Activity", "activity"],
  ["/approvals", "Approval Gate", "shield-check"],
  ["/brief", "What To Do Next", "compass"],
  ["Execution"],
  ["/tasks", "Task Board", "columns-3"],
  ["/sessions", "Sessions", "history"],
  ["/models", "Models & Usage", "cpu"],
  ["Knowledge"],
  ["/memory", "Memory", "brain-circuit"],
  ["/workspace", "Workspace", "folder-open"],
  ["System"],
  ["/settings", "Settings", "settings"],
];
const current = { "/models/new": "/models", "/history": "/approvals" }[page] || page;
const title = pages.find(([url]) => url === current)[1];
$("#page").textContent = title;
$("#host").textContent = location.host;
document.title = `${title} · Sovereign Operator`;
$("#nav").innerHTML = pages
  .map(([url, name, symbol]) =>
    name
      ? `<a href="${url}" ${url === current ? 'aria-current="page"' : ""}>${icon(symbol)}${name}${url === "/approvals" ? '<b id="pending"></b>' : ""}</a>`
      : `<h4>${url}</h4>`,
  )
  .join("");
const endpoints = {
  "/history": "approvals",
  "/approvals": "approvals",
  "/models": "models",
  "/models/new": "models",
  "/tasks": "tasks",
  "/memory": "memory",
  "/workspace": "memory",
  "/settings": "settings",
};
let state,
  data,
  paused = false,
  timer,
  version = 0;
const filter = { agent: "", severity: "", model: "" };
const dialog = $("#detail");
const token = $('meta[name="token"]').content;
const runId = (id) => `#${String(id).padStart(4, "0")}`;
function notify(text, bad = false) {
  if (dialog.open && bad) {
    let error = dialog.querySelector(".problem");
    if (!error) {
      error = document.createElement("p");
      error.className = "problem";
      error.setAttribute("role", "alert");
      dialog.append(error);
    }
    error.textContent = text;
    error.scrollIntoView({ block: "nearest" });
    return;
  }
  clearTimeout(timer);
  const el = $("#toast");
  el.textContent = text;
  el.hidden = false;
  el.classList.toggle("bad", bad);
  timer = setTimeout(() => (el.hidden = true), 4500);
}
async function request(path, form) {
  const options = { headers: { Accept: "application/json" } };
  if (form) {
    options.method = "POST";
    options.body = new URLSearchParams(form);
    options.body.set("token", token);
  }
  const response = await fetch(path, options);
  const result = await response.json().catch(() => ({ error: "Reload the page and retry." }));
  if (!response.ok) throw new Error(result.error || "Request failed");
  return result;
}
function heading(sub, buttons = "", name = title) {
  return `<div class="heading"><div><h1>${name}</h1><p>${sub}</p></div><div class="buttons">${buttons}</div></div>`;
}
function panel(text, symbol, body, extra = "", cls = "") {
  return `<section class="panel ${cls}"><div class="panel-head">${icon(symbol)}<h2>${text}</h2><span class="grow"></span>${extra}</div>${body}</section>`;
}
function metric(name, value, description, symbol, color) {
  return `<article class="metric ${color}"><div class="line"><span>${name}</span><div class="badge">${icon(symbol)}</div></div>
    <strong>${value}</strong><small>${description}</small></article>`;
}
function metrics() {
  const { pending, usage, daemon_seen } = state.status;
  const online = state.online;
  return `<div class="metrics">
    ${metric("Daemon status", online ? '<i class="dot"></i>Online' : "Offline", daemon_seen ? `Heartbeat <span id="beat">${ago(daemon_seen)}</span>` : "Scheduler stopped", "activity", online ? "green" : "red")}
    ${metric("Runs today", fmt(usage.cycles), `Daily limit · ${fmt(state.max_cycles)}`, "layers", "violet")}
    <a href="/approvals">${metric("Pending approvals", fmt(pending), pending ? "Awaiting your review" : "All caught up", "shield-check", "amber")}</a>
    <a href="/models">${metric("Tokens today", usage.calls && usage.budget_debit && !usage.tokens ? "—" : fmt(usage.tokens), usage.budget_debit > usage.tokens ? `${fmt(usage.budget_debit - usage.tokens)} reserved separately` : `Reported · ${fmt(state.max_tokens)} cap`, "cpu", "blue")}</a>
  </div>`;
}
const agents = {
  Supervisor: ["workflow", "green"],
  "Lead Hunter": ["search", "blue"],
  "Research Analyst": ["chart-no-axes-combined", "violet"],
  "Approval Gate": ["shield-check", "amber"],
  "Portfolio Builder": ["code-xml", "blue"],
  "Brief Synthesizer": ["compass", "green"],
  "Outreach Drafter": ["pen-line", "pink"],
  Operator: ["user", "green"],
};
const levelColor = { success: "green", warning: "amber", error: "red", info: "blue" };
function feed(list, trace = false) {
  return (
    list
      .map((e) => {
        const [sym, color] = agents[e.agent] || ["activity", "blue"];
        const model = e.model || (e.outcome === "skipped" ? "Local rules" : "");
        const detail =
          trace && e.reason
            ? `<small>${esc(e.reason)}${usageLabel(e.tokens, e.debit)}</small>
      ${e.chain.length ? `<small>Fallback via ${esc(e.chain.join(" → "))}</small>` : ""}`
            : "";
        const content = `<span class="badge ${color}">${icon(sym)}</span>
      <span class="event-copy"><span class="event-title">${esc(e.agent)}
      ${model ? pill(model) : ""}${e.severity !== "info" ? pill(e.severity, levelColor[e.severity]) : ""}</span>
      <span class="message">${esc(e.message)}</span>${detail}</span>
      <time title="${stamp(e.at)}">${utc(e.at)}</time>`;
        return trace
          ? `<div class="event">${content}</div>`
          : `<button class="event" data-action="session" data-id="${e.run}" title="Open session ${runId(e.run)}">${content}</button>`;
      })
      .join("") || empty("No matching activity.")
  );
}
function filtered() {
  return state.activity.filter(
    (e) =>
      (!filter.agent || e.agent === filter.agent) &&
      (!filter.severity || e.severity === filter.severity) &&
      (!filter.model || ((e.model || "Local rules") === filter.model && e.outcome)),
  );
}
function select(name, all, items) {
  return `<select aria-label="${all}" data-filter="${name}"><option value="">${all}</option>${[
    ...new Set(items.concat(filter[name]).filter(Boolean)),
  ]
    .map(
      (item) =>
        `<option ${filter[name] === item ? "selected" : ""} value="${esc(item)}">${esc(item)}</option>`,
    )
    .join("")}</select>`;
}
function stream(compact = false) {
  const filters =
    select("agent", "All agents", Object.keys(agents)) +
    select("severity", "All severities", Object.keys(levelColor)) +
    select("model", "All models", [
      "Local rules",
      ...state.models.map((m) => m.id),
      ...state.activity.map((e) => e.model),
    ]);
  const controls =
    `<span class="stream-state">${paused ? "Paused" : '<i class="dot"></i>Live'}</span><span class="divider"></span>` +
    smallBtn("pause", paused ? "Resume activity" : "Pause activity", paused ? "play" : "pause") +
    (compact
      ? `<a class="plain" aria-label="Expand activity" href="/activity">${icon("maximize-2")}</a>`
      : "");
  return panel(
    "Live activity",
    "activity",
    `<div class="filters">${filters}</div>
    <div id="feed" class="${compact ? "compact" : ""}">${feed(filtered())}</div>`,
    controls,
    "activity",
  );
}
function runs(compact = false) {
  const records = state.runs.slice(0, compact ? 3 : 50);
  const rows = records
    .map((r) => {
      const good = r.status === "ok",
        running = r.status === "running";
      const duration = r.ended ? `${Math.max(0, r.ended - r.started).toFixed(2)}s` : "Active";
      return `<button class="run" data-action="session" data-id="${r.id}">
      <span class="run-name">Run ${runId(r.id)}</span>
      ${pill(good ? "Completed" : r.status, good ? "green" : running ? "blue" : "red")}
      ${compact ? "" : `<span class="message">${esc(r.detail || "In progress")}</span>`}
      <small>${duration}</small><time title="${stamp(r.started)}">${compact ? utc(r.started) : stamp(r.started)}</time>${icon("chevron-right")}</button>`;
    })
    .join("");
  return panel(
    compact ? "Recent runs" : "Run history",
    "history",
    rows || empty("No runs yet."),
    compact ? link("/sessions", "View all") : "",
    "recent",
  );
}
function priorityMeta(p) {
  return `<div class="meta">${p.minutes != null ? `<span>${icon("clock-3")}${fmt(p.minutes)} min</span>` : ""}
    ${p.score != null ? `<span>${icon("chart-no-axes-combined")}${fmt(p.score)} pts/hr</span>` : ""}${pill(p.kind === "portfolio" ? "Portfolio" : "Income", p.kind === "portfolio" ? "violet" : "green")}</div>`;
}
function priorities() {
  const rows = state.priorities
    .slice(0, 3)
    .map(
      (p, i) => `<button class="priority" data-action="priority" data-id="${i}">
    <b>0${i + 1}</b><span>${esc(p.title)}${priorityMeta(p)}</span>${icon("chevron-right")}</button>`,
    )
    .join("");
  return panel(
    "What To Do Next",
    "compass",
    rows || empty("No pending directives."),
    link("/brief", "Full brief"),
    "next",
  );
}
function briefItem(p, i) {
  return `<article class="panel pad">
    <small>PRIORITY ${i + 1} · ${esc(p.goal)}</small><h2>${esc(p.title)}</h2>${priorityMeta(p)}
    <p class="lead">Review · ${esc(p.review.replaceAll("_", " "))}</p><p>${esc(p.note)}</p>

    <p><b>Evidence</b> ${esc(p.evidence)}</p>
    <div class="buttons">${link("/approvals#" + p.key, p.shortlisted ? "Shortlisted · Review actions" : "Review actions")}${link("/workspace#" + p.key, "View proof")}</div></article>`;
}

function modelSummary() {
  const enabled = state.models.filter((m) => m.enabled);
  const items = state.models
    .slice(0, 4)
    .map(
      (m) => `<a href="/models" class="model-mini">
    <span><b>${esc(m.id)}</b> ${pill(m.status === "ready" ? "eligible" : m.status, m.status === "ready" ? "green" : "")}</span>
    <small>${esc(m.model_name)} · ${fmt(m.remaining)} left</small>
    <progress max="${Math.max(1, m.daily_token_limit)}" value="${m.budget_debit}"></progress></a>`,
    )
    .join("");
  return panel(
    "Models",
    "cpu",
    items
      ? `<div class="model-list">${items}</div>`
      : `<div class="local-mode"><span class="badge green">${icon("server")}</span><div><b>Local processing</b><p>No models registered. Inference is off.</p></div></div>`,
    (items ? link("/models", `${enabled.length} enabled`) : "") + btn("add-model", "Add Model", "plus"),
    "model-summary",
  );
}

function overview() {
  const busy = state.runs[0]?.status === "running";
  const schedule = busy
    ? "Cycle in progress"
    : state.online && !state.has_sources
      ? "Waiting for input"
      : state.online
        ? `Next cycle ${state.status.next_run > Date.now() / 1000 ? utc(state.status.next_run) + " UTC" : "due"}`
        : "Manual mode";
  return (
    `<div class="hero">${heading(
      `<span>${icon("clock-3")} ${schedule}</span>`,
      btn("add-task", "New task", "plus") +
        btn("run", busy ? "Running…" : "Run cycle", "play", "primary", busy ? "disabled" : ""),
    )}</div>` +
    metrics() +
    `<div class="columns"><div class="stack">${stream(true)}${modelSummary()}</div><div class="stack">${priorities()}${runs(true)}</div></div>`
  );
}

function approvals() {
  const history = page === "/history";
  const actions = data.filter((a) => (history ? a.state !== "pending" : a.state === "pending"));
  if (history) actions.sort((a, b) => b.decided - a.decided);
  const cards = actions
    .map((a) => {
      const manual = a.tier === "HUMAN_ONLY";
      return `<article class="panel pad action" data-key="${esc(a.finding)}">
      <div class="line">${pill(a.tier, manual ? "amber" : "blue")}<code>${esc(a.action_id)}</code></div>
      <h3>${esc(a.proposed_action)}</h3>
      <div class="buttons">${pill(a.risk_level + " risk", manual ? "red" : "green")}${pill(a.reversible ? "Reversible" : "Irreversible")}</div>
      <details><summary>Rationale &amp; source evidence</summary><p>${esc(a.rationale)}</p><p>${esc(a.source_evidence)}</p></details>
      <p>${esc(a.recommended_decision)}</p>
      ${
        history
          ? `<p>${pill(a.state, a.state === "approved" ? "green" : "red")} ${esc(a.outcome)} · ${stamp(a.decided)}</p>`
          : `<div class="buttons">${btn("approve", manual ? "Approve handoff" : "Approve", "check", "primary", `data-id="${esc(a.action_id)}"`)}
        ${btn("reject", "Reject", "x", "danger", `data-id="${esc(a.action_id)}"`)}</div>`
      }
    </article>`;
    })
    .join("");
  return (
    heading(
      "Human-only approvals record a handoff. No messages, purchases or publications are executed.",
      link(history ? "/approvals" : "/history", history ? "Pending review" : "Decision history"),
      history ? "Decision history" : title,
    ) + `<div class="grid">${cards || empty(history ? "No decisions yet." : "No pending approvals.")}</div>`
  );
}
function tasks() {
  const states = {
    queued: "Queued",
    running: "Running",
    awaiting_approval: "Awaiting approval",
    completed: "Completed",
    failed: "Failed",
  };
  return (
    heading(
      "Select a run to inspect its session trace.",
      link("/sessions", "Sessions") + btn("add-task", "New task", "plus", "primary"),
    ) +
    `<div class="board">${Object.entries(states)
      .map(([id, label]) => {
        const list = data.filter((t) => t.state === id);
        return `<section class="lane ${id}"><h3>${label} ${pill(list.length)}</h3>${list
          .map(
            (t) => `
        <article class="panel pad">${
          t.run_id
            ? `<small>RUN ${runId(t.run_id)}</small>
        <button class="task-title" data-action="session" data-id="${t.run_id}">${esc(t.title)}</button>`
            : `<h3>${esc(t.title)}</h3>`
        }
        ${id === "awaiting_approval" ? link("/approvals#" + t.key, "Review") : `<small>${ago(t.updated)}</small>`}</article>`,
          )
          .join("")}</section>`;
      })
      .join("")}</div>`
  );
}

function models() {
  const cards = data.models
    .map(
      (m) => `<article class="panel pad">
    <div class="line"><h2>${esc(m.id)}</h2>${pill(m.status === "ready" ? "eligible" : m.status, m.status === "ready" ? "green" : m.enabled ? "amber" : "")}</div>
    <p>${esc(m.provider_label || m.provider)} · ${esc(m.model_name)}</p><small>${esc(m.base_url)}</small>
    <p>${pill(m.capability_tier, "violet")} ${esc(m.strengths.join(", ") || "Generalist")}</p>
    <div class="line"><b>${fmt(m.remaining)} left</b><small>${fmt(m.daily_token_limit)} daily</small></div>
    <progress max="${Math.max(1, m.daily_token_limit)}" value="${m.budget_debit}"></progress>
    <p>${m.prompt_tokens == null ? "No usage reported" : `Prompt ${fmt(m.prompt_tokens)} · Completion ${fmt(m.completion_tokens)}`} · Reserved ${fmt(m.budget_debit - (m.tokens_used ?? 0))}</p>
    <p>RPM ${m.rpm}/${m.rpm_limit} · Priority ${m.priority} · Calls ${m.calls}</p>
    ${m.last_error ? `<p>${esc(m.last_error)} · Retry after ${stamp(m.cooldown_until)}</p>` : ""}
    <div class="buttons">${btn("toggle", m.enabled ? "Disable" : "Enable inference", "zap", "", `data-id="${esc(m.id)}" data-enable="${m.enabled ? "no" : "yes"}"`)}
    ${btn("limits", "Edit limits", null, "", `data-id="${esc(m.id)}"`)}
    ${btn("test", "Test connection", null, "", `data-id="${esc(m.id)}"`)}</div>
    </article>`,
    )
    .join("");
  const log = data.events
    .map(
      (e) => `<div class="trace">
    <small>${stamp(e.created)} · ${esc(e.task_type)} · ${esc(e.complexity)}${usageLabel(e.tokens_used, e.budget_debit)}</small>
    <p>${esc([...e.fallback_chain_used, e.chosen_model || "Local rules"].join(" → "))}</p>
    ${pill(e.outcome, e.outcome === "failed" ? "red" : "")} ${esc(e.reason)}</div>`,
    )
    .join("");
  return (
    heading(
      "Enabling inference authorizes data sharing and potentially billable calls.",
      btn("add-model", "Add Model", "plus", "primary"),
    ) +
    `<div class="grid">${cards || empty("No registered models. Local rules are active.")}</div>` +
    panel("Recent routing", "workflow", log || empty("No routing events yet."))
  );
}
function usageLabel(tokens, debit) {
  if (tokens != null) return ` · ${fmt(tokens)} tokens`;
  return debit ? ` · Usage unknown · ${fmt(debit)} reserved` : "";
}
const field = (label, name, value = "", type = "text", attributes = "") =>
  `<label>${label}<input type="${type}" name="${name}" value="${esc(value)}" ${attributes}></label>`;
const choice = (label, name, options) =>
  `<label>${label}<select name="${name}" aria-label="${esc(label)}" required>${Object.entries(options)
    .map(([v, o]) => `<option value="${v}">${o}</option>`)
    .join("")}</select></label>`;
const providers = {
  ollama: "Ollama",
  openai: "ChatGPT / OpenAI API",
  anthropic: "Claude / Anthropic API",
  openai_compatible: "Custom / OpenAI-compatible",
};
const defaults = {
  ollama: "http://127.0.0.1:11434",
  openai: "https://api.openai.com/v1",
  anthropic: "https://api.anthropic.com/v1",
  openai_compatible: "",
};
function limitFields(m) {
  return `${field("Daily token limit", "daily_token_limit", m.daily_token_limit, "number", "min=0 max=1000000000 required")}
          ${field("Requests per minute", "rpm_limit", m.rpm_limit, "number", "min=1 max=100000 required")}`;
}
function editLimits(m) {
  inspect(
    "Edit limits · " + m.id,
    `<form class="pad" action="/models/limits" method="post">
  <input type="hidden" name="id" value="${esc(m.id)}">
  <div class="fields">${limitFields(m)}</div>
  <p>Workspace overrides apply immediately. Usage resets at midnight UTC.</p>
  <button class="primary" type="submit">Save limits</button></form>`,
  );
}
function addModel() {
  inspect(
    "Add Model",
    `
    <form class="pad" action="/models/add" method="post" autocomplete="off">
    <div class="fields">
    ${choice("Provider", "provider", providers)}
    ${field("Registry ID", "id", "", "text", 'required maxlength=64 pattern="[a-zA-Z0-9][a-zA-Z0-9_.\\-]*"')}
    ${field("Base URL", "base_url", defaults.ollama, "url", "required")}
    ${field("Provider label (optional)", "provider_label", "", "text", "maxlength=80")}
    </div>
    <div id="login" hidden><p>OpenAI API calls require an API key. A ChatGPT subscription covers supported CLI sessions separately.</p>
      <button type="button" data-action="cli">Check Codex sign-in</button><span id="cli-status"></span></div>
    <div class="fields">
    ${field("API key", "api_key", "", "password", 'autocomplete="new-password" maxlength=4096')}
    ${field("Or environment variable", "api_key_env", "", "text", 'pattern="[A-Za-z_][A-Za-z0-9_]*"')}
    </div>
    <p id="credential-note"></p>
    <div class="lookup">${field("Model name or custom ID", "model_name", "", "text", 'required maxlength=256 list="catalog"')}
    <datalist id="catalog"></datalist>
    <button type="button" data-action="catalog">Load models</button></div>
    <small id="lookup-status" role="status"></small>
    <div class="fields">
    ${choice("Capability tier", "capability_tier", { fast: "Fast", balanced: "Balanced", frontier: "Frontier" })}
    ${field("Priority", "priority", 0, "number", "required min=-100000 max=100000")}
    ${limitFields({ daily_token_limit: 32000, rpm_limit: 30 })}
    </div>
    <fieldset><legend>Strengths</legend><div class="buttons">${["classification", "research", "coding", "reasoning", "drafting"].map((s) => `<label class="inline"><input name="strengths" type="checkbox" value="${s}">${s}</label>`).join("")}</div></fieldset>
    <label class="inline"><input name="enabled" type="checkbox" value="yes"> Enable inference and authorize sharing task data and using tokens</label>
    <button class="primary" type="submit">Register model</button></form>`,
  );
  providerOptions(dialog.querySelector("form"));
}
function providerOptions(form) {
  const provider = form.elements.provider.value;
  form.elements.base_url.value = defaults[provider];
  form.elements.api_key.value = "";
  form.elements.api_key_env.value = "";
  form.elements.model_name.value = "";
  $("#catalog").replaceChildren();
  $("#lookup-status").textContent = "";
  $("#login").hidden = provider !== "openai";
  const env = { openai: "OPENAI_API_KEY", anthropic: "ANTHROPIC_API_KEY" }[provider];
  $("#credential-note").textContent =
    (env ? `Default credential is ${env}. ` : "Keys are optional for local servers. ") +
    "Pasted keys are saved in your private .env. For a custom variable, pin its destination with NAME_BASE_URL.";
}
function addTask() {
  inspect(
    "New task",
    `<form class="pad" method="post" action="/api/tasks">
  <div class="fields">${field("Goal", "goal", "", "text", "required maxlength=240")}${field("Task title", "title", "", "text", "required maxlength=240")}</div>
  <label>Evidence or source<textarea name="evidence" required maxlength="1200" rows="3"></textarea></label>
  <label>Requested next step<textarea name="step" required maxlength="500" rows="2"></textarea></label>
  <div class="fields">${choice("Category", "kind", { income: "Income", portfolio: "Portfolio" })}
    ${choice("Approval scope", "action", { "": "Select an action", shortlist: "Private shortlist", stage: "Stage a private draft", message: "Message · manual", publish: "Publish · manual", spend: "Spending · manual", order: "Order · manual", production: "Production · manual", account: "Account change · manual", external_write: "External write · manual" })}</div>
  <details><summary>Optional estimates for ranking</summary><div class="fields">
    ${field("Minutes", "minutes", "", "number", "min=1 max=100000")}
    ${field("Portfolio points (0–5)", "points", "", "number", "min=0 max=5 step=any")}
    ${field("Payoff ($)", "payoff", "", "number", "min=0 max=1000000 step=any")}
    ${field("Probability (0–1)", "chance", "", "number", "min=0 max=1 step=any")}
  </div></details>
  <p>Processed on the next cycle. Enabled models may receive task details. External actions always require manual execution.</p>
  <button class="primary" type="submit">Queue task</button></form>`,
  );
}

function memory() {
  const files = page === "/workspace";
  return (
    heading(
      files
        ? "Local evidence checks, tests and measured runtimes."
        : "Stored findings, evidence and private drafts.",
    ) +
    `<div class="grid">${
      data
        .map(
          (item) => `<article class="panel pad" data-key="${item.key}">
    <small>RUN ${runId(item.run_id)} · ${stamp(item.created)}</small><h2>${esc(item.lead.title)}</h2>
    ${
      files
        ? `<p><code>${esc(item.proof)}</code></p>` +
          item.files
            .map((name) =>
              btn("file", name, "file-code-2", "file", `data-id="${item.key}" data-name="${esc(name)}"`),
            )
            .join("")
        : `<p>${esc(item.note)}</p><details><summary>Evidence &amp; draft</summary><p>${esc(item.lead.evidence)}</p><p>${esc(item.draft)}</p></details>${link("/workspace#" + item.key, "Inspect proof")}`
    }
    </article>`,
        )
        .join("") || empty("No findings yet.")
    }</div>`
  );
}
function settings() {
  const labels = {
    interval: "Cycle interval (seconds)",
    max_new_per_cycle: "New findings per cycle",
    max_cycles_per_day: "Daily cycles",
    max_calls_per_day: "Daily inference calls",
    max_tokens_per_day: "Daily token budget",
    output_tokens: "Maximum output tokens",
    timeout: "Request timeout (seconds)",
    point_value: "Portfolio point weight",
  };
  return (
    heading("Workspace limits apply at the next cycle. Environment changes require a restart.") +
    `<form class="panel pad" action="/api/settings" method="post"><h2>Scheduler &amp; limits</h2><div class="fields">
      ${Object.entries(data.values)
        .map(([k, v]) =>
          field(labels[k], k, v, "number", `required min="${data.bounds[k][0]}" max="${data.bounds[k][1]}"`),
        )
        .join("")}
    </div><button class="primary">Save settings</button></form>
    <div class="grid"><form class="panel pad" action="/api/environment" method="post"><h2>Environment</h2>
    ${field("Dashboard port in .env", "SO_PORT", data.port, "number", "required min=1024 max=65535")}
    <p>Adjusts SO_PORT for the next launch. Explicit flags and shell variables take precedence.</p>
    <button>Save port</button></form>
    <article class="panel pad"><h2>Provider credentials</h2><p>Manage secret values in your shell or private .env file.</p>
    ${Object.entries(data.credentials)
      .map(
        ([k, v]) =>
          `<p class="line"><code>${esc(k)}</code>${pill(v ? "••••••••" : "Not set", v ? "green" : "")}</p>`,
      )
      .join("")}
    </article></div><article class="panel pad"><h2>Goals &amp; sources</h2>
    <p>Local leads · ${data.board ? "Greenhouse " + esc(data.board) : "Board disabled"}</p>
    ${data.goals.map((g) => `<p>${esc(g.name)} · ${esc(g.keywords.join(", ") || "Direct input")}</p>`).join("")}</article>`
  );
}
function render() {
  switch (page) {
    case "/":
      return overview();
    case "/activity":
      return heading("Latest 100 events · Times in UTC") + stream();
    case "/tasks":
      return tasks();
    case "/sessions":
      return heading("Select a run for agent steps and model decisions.") + runs();
    case "/approvals":
    case "/history":
      return approvals();
    case "/brief":
      return (
        heading(
          "Estimates only. Verify legality, consent, eligibility and source permissions before acting.",
          link("/approvals", "Review actions"),
        ) +
        `<div class="stack">${state.priorities.map(briefItem).join("") || empty("No active candidates.")}</div>`
      );
    case "/models":
    case "/models/new":
      return models();
    case "/memory":
    case "/workspace":
      return memory();
    case "/settings":
      return settings();
  }
}

let previous = "";
function tick() {
  $("#clock").textContent = utc(Date.now() / 1000) + " UTC";
  if ($("#beat") && state) $("#beat").textContent = ago(state.status.daemon_seen);
}
function redraw() {
  const old = $("#feed")?.scrollTop || 0;
  $("#view").innerHTML = render();
  if ($("#feed")) $("#feed").scrollTop = old;
}
async function refresh(force = false) {
  if (paused && !force) return;
  const nonce = ++version;
  const endpoint = endpoints[page];
  try {
    const [snapshot, extra] = await Promise.all([
      request("/api/state"),
      endpoint ? request("/api/" + endpoint) : null,
    ]);
    if (nonce !== version) return;
    const first = !state;
    state = snapshot;
    data = extra;
    $("#pending").textContent = state.status.pending || "";
    $(".bell").classList.toggle("marked", !!state.status.pending);
    $("#live").innerHTML = '<i class="dot"></i>Connected';
    $("#live").classList.remove("bad");
    const signature = JSON.stringify([
      state.runs,
      state.status.pending,
      state.status.usage,
      state.online,
      state.has_sources,
      state.max_tokens,
      state.max_cycles,
      state.activity,
      state.priorities,
      state.models,
      state.interval,
      extra,
    ]);
    if (
      first ||
      force ||
      (signature !== previous && !document.activeElement?.matches("select,input") && page !== "/settings")
    ) {
      redraw();
      previous = signature;
      if (first && page === "/models/new") {
        history.replaceState(null, "", "/models");
        addModel();
      }
      if (first && location.hash) {
        const target = [...document.querySelectorAll("[data-key]")].find(
          (el) => el.dataset.key === location.hash.slice(1),
        );
        if (target) {
          target.classList.add("focused");
          target.scrollIntoView({ block: "center" });
        }
      }
    }
    tick();
  } catch (error) {
    $("#live").classList.add("bad");
    $("#live").textContent = "Disconnected";
    if (!previous) $("#view").textContent = error.message;
    if (force) notify(error.message, true);
  }
}
function inspect(name, body) {
  dialog.innerHTML = `<div class="panel-head"><h2>${esc(name)}</h2><span class="grow"></span>${smallBtn("close", "Close", "x")}</div>${body}`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
document.addEventListener("change", (event) => {
  if (event.target.name === "provider") providerOptions(event.target.form);
  const name = event.target.dataset.filter;
  if (name) {
    filter[name] = event.target.value;
    $("#feed").innerHTML = feed(filtered());
    $("#feed").scrollTop = 0;
  }
});
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const { action, id, enable, name } = button.dataset;
  button.disabled = true;
  try {
    switch (action) {
      case "menu":
        document.body.classList.toggle(matchMedia("(max-width: 860px)").matches ? "opened" : "collapsed");
        return;
      case "close":
        dialog.close();
        return;
      case "pause":
        paused = !paused;
        redraw();
        if (!paused) await refresh(true);
        return;
      case "session":
        inspect(`Session ${runId(id)}`, feed(await request("/api/sessions/" + id), true));
        return;
      case "priority":
        inspect("What To Do Next", briefItem(state.priorities[id], Number(id)));
        return;
      case "file": {
        const file = await request(`/api/artifacts/${id}/${encodeURIComponent(name)}`);
        inspect(file.name, `<pre>${esc(file.content)}</pre>`);
        return;
      }

      case "add-model":
        addModel();
        return;
      case "add-task":
        addTask();
        return;
      case "limits":
        editLimits(data.models.find((m) => m.id === id));
        return;
      case "test": {
        button.textContent = "Checking…";
        try {
          const result = await request("/models/test", { id });
          notify(
            `${id} · ${result.available ? "Available in provider catalog" : "Endpoint reached, model absent from catalog"}`,
            !result.available,
          );
        } catch (error) {
          notify(id + " · " + error.message, true);
        } finally {
          button.textContent = "Test connection";
        }
        return;
      }
      case "cli": {
        const status = $("#cli-status");
        status.textContent = "Checking…";
        status.textContent = (await request("/models/cli-status", {})).status;
        return;
      }
      case "catalog": {
        const form = button.form,
          fields = new FormData(form);
        if (!form.elements.base_url.reportValidity()) return;
        if (fields.get("api_key") && fields.get("api_key_env"))
          throw new Error("Choose one credential source.");
        const list = $("#catalog"),
          status = $("#lookup-status");
        list.replaceChildren();
        status.textContent = "Reading provider catalog…";
        const query = Object.fromEntries(
          ["provider", "base_url", "api_key", "api_key_env"].map((k) => [k, fields.get(k)]),
        );
        try {
          const { names } = await request("/models/catalog", query);
          if (form.elements.base_url.value !== query.base_url) return;
          for (const name of names) list.append(new Option(name, name));
          status.textContent = `${names.length} models returned. Select a model or type an ID.`;
          form.elements.model_name.focus();
        } catch {
          status.textContent =
            "Catalog unavailable. Check the URL and credential, or enter a model ID manually.";
        }
        return;
      }
      case "toggle":
        await request("/models/toggle", { id, enabled: enable });
        notify(`Model ${enable === "yes" ? "enabled" : "disabled"}`);
        break;
      case "run": {
        const result = await request("/api/run", {});
        paused = false;
        notify(`Run ${runId(result.run_id)} started`);
        break;
      }
      case "approve":
      case "reject":
        await request("/decide", { id, decision: action });
        notify(action === "approve" ? "Approval recorded locally" : "Rejected");
        break;
    }
    await refresh(true);
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
  }
});

dialog.addEventListener("close", () => dialog.replaceChildren());
document.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const submit = event.submitter || form.querySelector('button[type="submit"]');
  const path = form.getAttribute("action");
  const values = new FormData(form);
  submit.disabled = true;
  try {
    if (path === "/models/add") {
      if (values.get("api_key") && values.get("api_key_env"))
        throw new Error("Choose one credential source.");
      values.set("strengths", values.getAll("strengths").join(","));
    }
    if (path === "/api/tasks" && Boolean(values.get("payoff")) !== Boolean(values.get("chance")))
      throw new Error("Include both payoff and probability or leave both empty.");
    await request(path, values);
    if (dialog.contains(form)) dialog.close();
    const messages = {
      "/api/environment": "Port saved. Restart to apply.",
      "/models/add": "Model registered",
      "/models/limits": "Limits updated",
      "/api/tasks": "Task saved. Run a cycle to process queued work.",
    };
    notify(messages[path] || "Workspace settings saved");
    if (path !== "/api/environment") await refresh(true);
  } catch (error) {
    notify(error.message, true);
  } finally {
    submit.disabled = false;
  }
});

tick();
refresh();
setInterval(tick, 1000);
setInterval(() => {
  if (!document.hidden) refresh();
}, 3000);
