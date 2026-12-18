"use strict";

const lanes = {
  backlog: "Backlog",
  queued: "Queued",
  in_progress: "In Progress",
  awaiting_approval: "Awaiting Approval",
  done: "Done",
  blocked: "Blocked",
};
const priorities = {
  urgent: "Urgent",
  high: "High",
  normal: "Normal",
  low: "Low",
};
const locked = (c) => c.running || c.source?.startsWith("job:");
const options = (choices, selected) =>
  Object.entries(choices)
    .map(
      ([v, label]) =>
        `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${esc(label)}</option>`,
    )
    .join("");
let dragged = null;

function cardMarkup(c) {
  const links = [
    c.session && "Session " + c.session,
    c.trace && "Trace " + c.trace,
    c.run_id && "Run " + c.run_id,
  ].filter(Boolean);
  return `<button class="task" data-card="${c.id}" draggable="${!locked(c)}">
    <span class="task-meta"><span>#${c.id}</span><span class="priority ${c.priority}">${priorities[c.priority]}</span></span>
    <strong>${esc(c.title)}</strong>
    ${c.tags.length ? `<span class="tags">${c.tags.map((t) => `<span>${esc(t)}</span>`).join("")}</span>` : ""}
    ${links.length ? `<small>${links.join(" · ")}</small>` : ""}
    </button>`;
}

function boardView() {
  const cards = state.cards;
  return `<div class="heading"><h2>Task board <span class="total">${cards.length}</span></h2>
      <button class="primary" data-create="backlog">${icon("plus")}New task</button></div>
    <p>Drag tasks between columns or open a card to edit it. Approvals and verified results update automatically.</p>
    <div class="board">${Object.entries(lanes)
      .map(([key, title]) => {
        const items = cards.filter((c) => c.state === key);
        const managed = ["awaiting_approval", "done"].includes(key);
        return `<section class="lane ${key}" data-lane="${key}" aria-label="${title}">
        <div class="inline"><span class="mark"></span><h3>${title}</h3><span>${items.length}</span></div>
        ${items.map(cardMarkup).join("")}
        ${
          managed
            ? !items.length
              ? `<small class="lane-hint">${key === "done" ? "Verified tasks" : "Pending decisions"}</small>`
              : ""
            : `<button class="plain add-task" data-create="${key}" aria-label="Add task to ${title}">${icon("plus")}Add task</button>`
        }
        </section>`;
      })
      .join("")}</div>`;
}

const cardRequest = (c, action, fields = {}) =>
  request("/operator/card", {
    action,
    ...(c && { id: c.id, updated: c.updated }),
    ...fields,
  });
function cardDialog(c, lane = "backlog") {
  const fixed = c && locked(c);
  const choices = Object.fromEntries(
    Object.entries(lanes).filter(
      ([k]) => k === c?.state || !["awaiting_approval", "done"].includes(k),
    ),
  );
  form(
    c ? "Task #" + c.id : "New task",
    `
    <label>Title<textarea name="title" rows="3" maxlength="12000" required ${fixed || c?.trace ? "readonly" : ""}>${esc(c?.title)}</textarea></label>
    <div class="pair"><label>Status<select name="state" ${fixed ? "disabled" : ""}>${options(choices, c?.state || lane)}</select></label>
      <label>Priority<select name="priority">${options(priorities, c?.priority || "normal")}</select></label></div>
    ${input("tags", "Tags, separated by commas", c?.tags.join(", ") || "", "text", "")}
    ${c?.receipt ? `<p class="receipt">${esc(c.receipt)}</p>` : ""}
    ${c?.run_id ? `<p>Scheduler run #${c.run_id}</p>` : ""}
    ${c?.session ? `<p>Session #${c.session} · Trace #${c.trace}</p>` : ""}
    ${
      c
        ? `<div class="task-actions">
      ${c.session ? `<button type="button" data-thread="${c.session}">Open chat</button>` : ""}
      ${c.state === "awaiting_approval" ? '<button type="button" data-work="review">Review approval</button>' : ""}
      ${!fixed && c.state !== "done" ? `<button type="button" data-run="${c.id}" ${state.busy || state.paused ? "disabled" : ""}>${icon("play")}Run in chat</button>` : ""}
      ${fixed ? "" : `<button type="button" class="plain danger" data-delete="${c.id}">Delete task</button>`}
    </div>`
        : ""
    }`,
    (data) => cardRequest(c, c ? "edit" : "create", data),
    c ? "Save changes" : "Create task",
  );
  const taskForm = $("dialog form");
  const remove = taskForm.querySelector("[data-delete]");
  if (remove)
    remove.onclick = async () => {
      if (!remove.dataset.confirm) {
        remove.textContent = "Confirm deletion";
        remove.dataset.confirm = "yes";
        return;
      }
      remove.disabled = true;
      try {
        await cardRequest(c, "delete");
        if (taskForm.isConnected) dialog.close();
        await refresh();
      } catch (error) {
        report(error);
        remove.disabled = false;
      }
    };
  const run = taskForm.querySelector("[data-run]");
  if (run)
    run.onclick = async () => {
      const values = Object.fromEntries(new FormData(taskForm));
      if (
        values.title !== c.title ||
        values.priority !== c.priority ||
        values.tags !== c.tags.join(", ") ||
        values.state !== c.state
      )
        return report(new Error("Save changes before running."));
      run.disabled = true;
      try {
        const result = await cardRequest(c, "run");
        if (taskForm.isConnected) {
          dialog.close();
          thread = result.thread;
          await refresh();
          go("/");
        }
      } catch (error) {
        report(error);
        run.disabled = false;
      }
    };
}

document.addEventListener("dragstart", (e) => {
  const task = e.target.closest("[data-card]");
  if (!task) return;
  dragged = state.cards.find((c) => c.id === Number(task.dataset.card));
  if (!dragged || locked(dragged)) {
    dragged = null;
    e.preventDefault();
    return;
  }
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", String(dragged.id));
  task.classList.add("dragging");
});
function clearDrag() {
  dragged = null;
  $$(".drop,.dragging").forEach((el) =>
    el.classList.remove("drop", "dragging"),
  );
}
document.addEventListener("dragend", clearDrag);
document.addEventListener("dragover", (e) => {
  if (!dragged) return;
  const lane = e.target.closest("[data-lane]");
  $$(".drop").forEach((el) => {
    if (el !== lane) el.classList.remove("drop");
  });
  if (lane && !["awaiting_approval", "done"].includes(lane.dataset.lane)) {
    e.preventDefault();
    lane.classList.add("drop");
  }
});
document.addEventListener("drop", async (e) => {
  const lane = e.target.closest("[data-lane]");
  if (!dragged || !lane) return;
  e.preventDefault();
  const c = dragged;
  clearDrag();
  try {
    await cardRequest(c, "edit", { state: lane.dataset.lane });
    await refresh();
  } catch (error) {
    report(error);
  }
});

function skillsView() {
  return (
    `<div class="heading"><h2>Skills</h2><button data-work="import">${icon("plus")}Import</button></div>
    <p>Record checked steps from a chat. Replay uses the same permissions and checks each result.</p>` +
    (state.skills.length
      ? state.skills
          .map(
            (
              s,
            ) => `<div class="row"><div><strong>${esc(s.name)} · v${s.version}</strong>
    <small>#${s.id} · ${s.steps} step${s.steps === 1 ? "" : "s"}${s.session ? " · Session " + s.session : " · Imported"}${s.parent ? " · From #" + s.parent : ""}</small></div>
    <button data-fork="${s.id}">Fork</button><button data-inspect="${s.id}">Inspect & replay</button></div>`,
          )
          .join("")
      : `<div class="empty">${icon("workflow")}<h3>No saved workflows</h3><p>Run a tool in chat, then select Save skill above the conversation.</p></div>`) +
    (state.servers.length
      ? `<h3 class="group">Registered MCP endpoints</h3>${state.servers.map((server) => `<div class="row"><div><strong>${esc(server.name)}</strong><small>${esc(server.url)}</small></div></div>`).join("")}`
      : "")
  );
}

function skillName(sid) {
  const session = thread;
  form(
    sid ? "Fork skill" : "Save skill",
    input("name", "Skill name", "", "text", 'required maxlength="80"') +
      `<p>${sid ? "Copy the selected version." : "Records the verified steps since the last failure, up to 12."} An existing name creates a new version.</p>`,
    async (data) => {
      await request("/operator/skill", {
        ...data,
        action: sid ? "fork" : "record",
        ...(sid ? { id: sid } : { session }),
      });
      go("/skills");
    },
  );
}

async function inspectSkill(id) {
  const manifest = await request("/operator/skill/" + id);
  if (dialog.open || view !== "/skills") return;
  form(
    manifest.name,
    `
    ${manifest.guards.map((g) => `<p>${esc(g)}</p>`).join("")}
    ${manifest.steps
      .map(
        (
          s,
          i,
        ) => `<details><summary>${i + 1}. ${esc(s.tool)}</summary><pre>${esc(JSON.stringify(s.args, null, 2))}</pre>
    <small>Expected SHA-256 · ${esc(s.sha256)}</small></details>`,
      )
      .join("")}
    <details><summary>JSON manifest</summary><pre>${esc(JSON.stringify(manifest, null, 2))}</pre></details>
    <p>Replay runs these exact steps in a new chat. A mismatch stops the workflow. Each sensitive step requires approval.</p>
    <label class="inline"><input name="summarize" type="checkbox">Summarize checks with an available local model</label>`,
    async (data) => {
      const result = await request("/operator/skill", {
        ...data,
        action: "replay",
        id,
      });
      thread = result.thread;
      await refresh();
      go("/");
    },
    "Replay",
  );
}
async function memoryDialog() {
  const notes = await request("/operator/memory");
  if (dialog.open || view !== "/settings") return;
  const sections = {
    preferences: "Preferences",
    episodic_runs: "Runs",
    entities_facts: "Entities & facts",
    procedural_skills: "Procedures",
  };
  form(
    "Memory",
    Object.entries(sections)
      .map(([tier, label]) => {
        const rows = notes.filter((n) => n.tier === tier);
        return `<details><summary>${label} · ${rows.length}</summary>${rows.map((n) => `<p><b>${esc(n.subject)}</b> · ${esc(n.body)}</p><small>${esc(n.source)} · ${new Date(n.timestamp * 1000).toLocaleString()} · ${Math.round(n.confidence * 100)}%</small>`).join("")}</details>`;
      })
      .join("") +
      `<p>New notes may be sent to enabled models in future chats. Reuse a subject to update a note.</p>
    ${input("subject", "Subject", "", "text", 'maxlength="120" required')}
    <label>Note<textarea name="body" required maxlength="2000"></textarea></label>
    ${input("confidence", "Confidence (0–1)", "", "number", 'min="0" max="1" step="0.01" required')}`,
    (data) => request("/operator/memory", data),
    "Save note",
  );
}

async function workspaceAction(d) {
  if (d.create) return cardDialog(null, d.create);
  if (d.card)
    return cardDialog(state.cards.find((c) => c.id === Number(d.card)));
  if (d.inspect) return inspectSkill(d.inspect);
  if (d.fork) return skillName(d.fork);
  if (d.goal || d.brief) {
    const c = await cardRequest(
      null,
      d.goal ? "goal" : "brief",
      d.goal ? { message: d.goal } : { id: d.brief },
    );
    await refresh();
    go("/kanban");
    $(`[data-card="${c.id}"]`)?.focus();
    return;
  }
  switch (d.work) {
    case "review":
      dialog.close();
      go("/approvals");
      break;
    case "record":
      return skillName();
    case "memory":
      return memoryDialog();
    case "pause":
      await request("/operator/control", {
        command: state.paused ? "RESUME" : "PAUSE",
      });
      await refresh();
      break;
    case "import":
      return form(
        "Import manifest",
        `<label>Type<select name="action"><option value="import">Read-only skill</option><option value="mcp">MCP server</option></select></label>
        <label>JSON manifest<textarea name="manifest" rows="9" required></textarea></label>
        <p>Only workspace reads and scoped commands are allowed. MCP registration requires a pinned HTTPS URL and never launches code.</p>`,
        async (data) => {
          await request("/operator/skill", data);
          toast("Manifest registered");
        },
        "Scan & register",
      );
    case "policy": {
      const p = state.preferences;
      return form(
        "Execution policy",
        `<label>Backend<select name="backend">${options({ local_desktop: "Local desktop", sandbox_workspace: "Workspace sandbox" }, p.backend)}</select></label>
      <p>The sandbox limits tools to workspace files, scoped commands and isolated JavaScript.</p>
      ${input("apps", "Allowed foreground apps", p.apps, "text", "")}
      ${input("hosts", "Allowed browser hosts", p.hosts, "text", "")}
      <p>Comma-separated exact names. Empty lists add no restrictions. Desktop focus is checked at input time. With a host list, redirects and web sockets are blocked.</p>`,
        (data) => request("/operator/preferences", data),
      );
    }
  }
}
