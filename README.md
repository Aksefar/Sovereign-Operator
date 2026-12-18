# Sovereign Operator

A local desktop assistant for conversation and approval-gated computer use. The Qt window serves six views from a loopback API and keeps chats, screenshots, settings, decisions and token accounting in SQLite.

![The Chat view on a clean installation](docs/cockpit.png)

## Install and launch

Use a regular desktop account with 64-bit Python 3.11–3.14, SQLite, venv and internet access for the first install. Windows users can double-click `install.bat`, then `start.bat`. On macOS or Linux, run these commands in the repository.

```sh
./install.sh
./start.sh
```

The start scripts also run setup if the environment, setup marker or .env file is missing. Run the installer again after a dependency change. Setup creates a private .venv, installs the desktop and input drivers and Playwright, and downloads Chromium when no system Chromium is available. Set `SO_CHROMIUM` in the shell before installing and starting to select another Chromium executable. Installation preserves existing .env and models.yaml files, creates missing copies from the empty templates and initializes .operator/sovereign.sqlite3. Keep the workspace, credentials and database private. Back up these files before upgrading.

Linux needs a graphical desktop with Chromium sandbox support, Qt system libraries and X11 for desktop input. On minimal Debian or Ubuntu systems, check python3-venv, libxcb-cursor0, libxkbcommon-x11-0, libnss3 and libgl1. Wayland may restrict screen capture, input or global shortcuts. On macOS, allow Accessibility, Screen Recording and Input Monitoring for the launching app as needed. Run one instance per workspace. The default local port is 8765. Override it with `SO_PORT` or `./start.sh --port 8766`. Use a trusted single-user machine and keep this API off public networks.

## First run

- **Chat** starts with no conversations. Add a model to chat, press Enter to send and Shift+Enter for a line break. The compose icon starts a new conversation. Quick actions work without a model. Each turn can run up to 12 steps. The thread shows streamed text, tool arguments, status, output and any captured screen.
- **Kanban** tracks chat goals, local tasks and scheduler jobs.
- **Skills** stores versioned workflows and their verification checks.
- **Approvals** shows active requests. Check the full arguments and destination before choosing Approve or Reject. Approval is valid for one proposed step. A rejection ends the turn. Stopping or restarting invalidates outstanding requests.
- **Models** lets you add and enable a provider in one form. Check the provider catalog, enable or disable routing, and edit token and request limits from the list.
- **Settings** follows the OS theme until you choose Light or Dark. The toolbar also toggles themes. Set computer permissions and optional phone delivery here.

## Kanban, skills and memory

Create a task from **Kanban → New task**, from a user message with **Add to Kanban**, or from **Approvals → Approved brief items**. A brief promotion creates a follow-up. It grants no permissions. The board saves tags, priority, session, trace and scheduler links in the workspace database. Within each column, urgent tasks come first, then the most recently updated at each priority.

- Drag between Backlog, Queued, In Progress and Blocked or use the card's status menu. Queueing alone never runs a prompt. **Run in chat** starts the saved title as a new request with your enabled models. Save edits first. A text-only answer returns to Backlog.
- Scheduler inputs start in Queued and the daemon owns their status. Active chat cards and scheduler jobs allow priority and tag edits. Only the worker can enter Awaiting Approval or Done. Rejections, failed checks, stops and unverified manual handoffs go to Blocked. A manual handoff closes the older CLI review without claiming the external action happened.
- Open the linked chat to inspect the result. A turn needs successful tool checks to reach Done. The host checks a write by reading the bytes back, commands and scripts by exit status and output, reads by output digest, browser and desktop steps by screenshot receipt, and authenticated GETs by HTTP success. The scheduler runs evidence tests before queueing review and checks the actual shortlist or staged draft after approval. Receipts cover the observed step. For example, a screenshot cannot establish settlement of a payment.

**Save skill** records up to 12 checked steps since the last failure in a chat. After recovery the manifest includes a checklist derived from the failed step and a check for the first successful result. Reusing the name creates an immutable version. **Fork** copies a selected version under a new name. **Inspect & replay** expands individual arguments and expected SHA-256 values. Review all arguments, including any saved file contents. Every replay uses a new session, current policy and new approvals. Exact playback needs no inference. Optionally summarize the verified checks through the local model router, which skips remote endpoints even on failover. Changing output or pixels stops replay. A mismatch cannot undo an action that has run.

**Skills → Import** scans JSON before registration. A skill has exactly `name`, `guards` (a list of checklist strings) and `steps` (a list of objects with `tool`, `args` and lowercase hex `sha256`). Copy the JSON manifest from an inspected version to transfer it. Imports accept only list, read and fixed read-only shell operations. MCP entries contain only `name` and `url`. Set `SO_MCP_URLS` to a comma-separated list of exact credential-free HTTPS URLs. Registration records metadata only. It never starts a server, installs code or grants tools.

**Markdown** and **JSON** in the chat toolbar export session timelines with model names, calls, decisions, local screenshot references and checks. Exports can contain private text. Keep them private. **Settings → Review memory** shows preferences, episodic runs, entities and facts, and procedures with sources, times and confidence. Confidence is supplied by the operator or reflects the record type. Observed events use 1 and unverified source evidence uses 0.5. Each tier keeps the latest value per subject and 200 recent subjects. Source runs and skill versions remain intact. Only your eight newest explicit notes, up to 2,000 characters in total, are included as untrusted context in chat.

## Computer use

**Emergency stop** or **Ctrl+Shift+F12** cancels the active chat turn and pending approval. The desktop app registers a global shortcut where supported. The in-window shortcut and button remain available if the OS blocks global shortcuts. Desktop input starts three seconds after approval so you can switch to the intended window. Stay present and verify focus. A stop cannot undo a completed click, keystroke or network request. A model request already sent may finish at the provider. The operator discards its result after cancellation.

| Capability | Scope |
| --- | --- |
| Read only | Enabled initially. List and read plain files up to 64 KiB in the dedicated `.operator/workspace` directory. No nested paths, links or device files. |
| Writes, shell and scripts | Off initially. Each action needs approval. Writes atomically replace a workspace file. The shell accepts pwd, ls, cat, wc, sort, head and tail. File contents go through stdin. JavaScript expressions run in a separate QuickJS process with a string named input, a memory limit and a timeout. No host APIs are exposed. |
| Browser | Off initially. Each navigation, CSS click, fill, scrape or screenshot needs approval. Playwright uses a temporary Chromium session per turn, optionally visible. A page may trigger redirects, requests or submissions during an approved action. |
| Desktop | Off initially. Screen capture, move, click, drag, scroll, ASCII typing and hotkeys require individual approval. Desktop control operates on the real screen and can affect other applications. |

The operator asks the selected model for plain text or one structured JSON action. It checks the exact tool name, arguments and current permissions before dispatch. Free-form shell strings are rejected. Tool results and web content can contain misleading instructions. Review every action independently, especially login, message, purchase or system changes. Never put passwords or other sensitive material in prompts, tool inputs or captured windows.

The app persists the transcript and screenshots locally without encryption. Chat sends recent context, including tool text, to enabled models and may switch providers on failover. Screenshots stay on the desktop, even if an earlier installation enabled image sharing. Text filtering cannot protect credentials embedded in pixels.

## Host controls

Use **Settings → Edit policy** to choose `local_desktop` or `sandbox_workspace`. The latter confines tool dispatch to the workspace, fixed shell commands and QuickJS. It is an application policy, without VM isolation. Model traffic, scheduled feeds and configured notifications run separately. The deterministic Critic Gate checks tool schema, permissions, sensitive arguments, workspace paths, service aliases, destinations and restricted shortcuts before approval and again at dispatch.

App and browser allowlists are optional. Empty lists leave the individual permissions and approval checks in force. Use exact executable names on X11 and Windows, application names on macOS, and exact hostnames for browser traffic. With an app list, the operator checks foreground identity after the focus delay and checks pointer targets during input. Unverifiable targets fail closed. Focus can still change and captures include the whole display. With a browser list, subrequests are checked and redirects and web sockets are blocked. Use workspace mode for untrusted material.

To authorize a fixed service, choose a short uppercase alias and set `SO_SERVICE_<ALIAS>_URL` to its exact HTTPS URL without user info, query or fragment. Set exactly one of `SO_SERVICE_<ALIAS>_TOKEN` or `SO_SERVICE_<ALIAS>_COOKIE` privately. Restart, enable **Authenticated services**, then use **Browser → get** with the alias. After approval, the host adds the bearer token or cookie to a GET. Redirects are refused. Only the alias and success status return to the transcript. Model API keys are likewise resolved by the host adapters. Configured secrets and recognizable credential formats are filtered from text. Avoid putting sensitive data in chat, files, screens or URLs. A filter cannot recognize every unlabeled or transformed secret.

Use the tray menu where supported to hide or restore the window, pause, resume, stop or quit. Pause cancels the active turn and prevents new turns and cycles until resume. Emergency stop invalidates live approvals and signals the active turn and cycle. It cannot retract a sent request. Closing the main window quits.

## Models and credentials

Select **+ Add Model**, choose a preset and save. OpenAI and Anthropic have editable model IDs. Paste an API key or provide OPENAI_API_KEY or ANTHROPIC_API_KEY in .env. A ChatGPT subscription does not provide API credits. Custom OpenAI-compatible providers need the base URL and model ID, plus a key if required. HTTPS is required outside loopback. Ollama can import all local models in one click from `http://localhost:11434/api/tags`. Repeating discovery skips existing entries.

Enabled providers can receive potentially billable calls for both chat and the optional background workflow. Simple requests favor fast or local models. Coding, reasoning, computer-use instructions and tool follow-ups favor frontier models. One eligible model handles every complexity. The router reserves budget before each call, tracks provider-reported input and output tokens separately, and records each attempt in SQLite. Rate limits, quota errors and failures trigger cooldown and failover. Missing reports and failed calls keep their conservative budget reservation. The configured global budget still applies across providers. Daily limits reset at UTC midnight. Edit `max_calls_per_day`, `max_tokens_per_day` and `chat_output_tokens` in config.toml as needed.

Test connection checks catalog visibility. A real request is needed to verify inference access. Custom services may omit catalog or streaming support. For file-managed definitions use the models list in models.yaml. Each entry needs id, provider, model_name and an explicit enabled flag to authorize inference. The CLI exposes additional registry options. The UI stores pasted keys, SMTP passwords and Twilio tokens in plaintext in the ignored .env file under generated names tied to their destinations. The database references the names. Protect the file with OS permissions and disk encryption. Shell variables take precedence.

## Phone approvals

Leave both channels blank for local-only decisions. A configured channel shows Ready. Use **Send Test Alert** to send a real test, check inbox access and record the last successful test. A successful test confirms provider acceptance and inbox access. Delivery to your phone still depends on your provider.

- **Email** uses the mailbox address and app password for SMTP with TLS on port 465 or STARTTLS on other ports, and IMAP over TLS, usually port 993. Set the reply address to the address you will use on your phone. The app reads recent plain-text messages from this sender without marking them read.
- **SMS** uses a Twilio account SID, auth token, two-way Twilio number and mobile destination in E.164 format. It polls the Twilio Messages API for inbound messages matching both numbers. No public webhook is needed. Provider fees can apply.

A pending chat action sends its ID, summary, risk and single-use code to each configured channel. Alerts abbreviate long targets and omit text and script contents. Review the full action on the desktop if needed. Reply with `APPROVE <code>` or `REJECT <code>` on the first line within ten minutes. While waiting, the app polls approximately every ten seconds. Only the first valid decision wins. Keep the app open and protect both inboxes. Disconnecting stops future delivery. Remove unused credential entries from .env when retiring a channel.

### Steering and the local bridge

Enable **Remote steering** in Settings to poll configured senders even without a pending approval. New commands within ten minutes of receipt are deduplicated by delivery ID. SMS uses your configured Twilio number pair. For email steering set a private `SO_STEERING_TOKEN` of at least 16 characters, restart and include `AUTH <token>` on a second line. Codes for live approvals work independently, without steering. Keep control of these accounts. Carrier and mailbox security determine who can issue commands.

| Command | Result |
| --- | --- |
| `STATUS` | Pause state, open card count and pending approval count |
| `PAUSE`, `RESUME` | Persist the control change in this workspace |
| `TASK <title>` | Add a backlog item, up to 240 characters |
| `APPROVE <code>`, `REJECT <code>` | Decide a live tool request once, before expiry |

For a trusted local chat adapter, set `SO_BRIDGE_SECRET` to a random secret of at least 32 characters and restart the desktop or web runtime. POST the UTF-8 command as the raw body to `/bridge` on loopback. Supply `X-Timestamp` as Unix seconds and `X-Signature` as the lowercase hex HMAC-SHA256 of the timestamp, a literal dot and the exact body bytes with that secret. The time window is 60 seconds. Repeated signatures cannot repeat an action. Browser origins are refused. The bridge is disabled when the secret is unset. Authenticate the sender in your adapter and keep the Operator API private.

## Optional CLI workflows

The original source-matching scheduler, evidence checks, private shortlist and draft workflow remain accessible through the CLI. Their pending actions appear in Approvals. Human-only CLI decisions record a manual handoff and never invoke chat tools. Phone replies apply to live chat tool requests.

In the repo, activate the environment using `. .venv/bin/activate` on Unix or `.venv\Scripts\activate.bat` in Windows Command Prompt. Use these commands independently.

```sh
python -m sovereign status
python -m sovereign board
python -m sovereign control STATUS
python -m sovereign trace --help
python -m sovereign add-task --help
python -m sovereign run-once
python -m sovereign brief
python -m sovereign queue
python -m sovereign queue --all
python -m sovereign models
python -m sovereign add-model --help
python -m sovereign test-routing --task reasoning --depth 4
python -m sovereign routes
```

Use real IDs from your provider and the queue. These POSIX commands take their values from your shell variables.

```sh
python -m sovereign add-model "$ID" --provider ollama --model-name "$MODEL" --tier fast
python -m sovereign test-model "$ID"
python -m sovereign edit-limits "$ID" --daily-token-limit 32000 --rpm-limit 30
python -m sovereign toggle-model "$ID" --enabled
python -m sovereign add-task --goal "$GOAL" --title "$TITLE" --evidence "$SOURCE" --step "$STEP" --kind "$KIND" --action "$ACTION"
python -m sovereign approve "$ACTION_ID"
python -m sovereign reject "$OTHER_ACTION_ID"
```

Choose one runtime per workspace. Use `python -m sovereign desktop` for the native window, `python -m sovereign start` for the scheduler and browser interface, `python -m sovereign daemon` for the scheduler alone, or `python -m sovereign web` for the interface alone. For CLI discovery alone, install `requirements.txt`. The chat tools require `requirements-desktop.txt`. The loopback server assumes a trusted single-user machine. Do not expose it through a proxy, tunnel, or public network.

### Sources and scheduling

The default configuration has no goals, board, or leads. CLI submissions persist directly in SQLite. Optional file discovery uses a private copy of `config.toml` selected through `SO_CONFIG`. Point `leads` at a private JSON array such as the ignored `local-leads.json`. Replace `goals = []` with TOML `[[goals]]` tables containing a unique `name`, a `kind` of `income` or `portfolio`, and a nonempty `keywords` list. The first matching kind and title keyword wins.

Each JSON object needs `title`, `evidence`, `step`, `kind`, `project` (`text` or `csv`), and an explicit `actions` list. Valid actions are `shortlist`, `stage`, `message`, `publish`, `spend`, `order`, `production`, `account`, and `external_write`. Optional `minutes`, `points` (0–5), and paired `payoff` and `chance` (0–1) support ranking. The score is `60 × (payoff × chance + point_value × points) / minutes` using supplied components only. Unscored entries follow scored ones. An optional Greenhouse `board` slug enables read-only public job discovery for configured goals. Matches enter private shortlist review without assumed compensation, time, or portfolio value.

The scheduler checks every five seconds and defaults to 30 minutes between cycles. Without configured file sources, it stays idle until there is unprocessed input or an interrupted run. The default guards allow three new findings per cycle, 96 cycles, 24 model calls, and 32,000 token budget units per UTC day. A manual cycle bypasses the interval while respecting the worker lease, backoff, and daily caps. A worker heartbeat older than 300 seconds permits interrupted-run recovery. Failures back off exponentially from five seconds to one hour.

For continuous operation, keep the host awake and use a process manager with the repository as its working directory. Allow bounded calls to finish during shutdown. Stop all processes before backing up the private home, .env, model registry, and input files. Keep them on local storage and monitor disk usage as history grows.

## Verification

Run the following after installation with the virtual environment active.

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check install.py sovereign tests
python -m ruff format --check install.py sovereign tests
python -m mypy sovereign install.py
python -m unittest discover -v
python -m tests.desktop_smoke
```

The desktop smoke test opens a temporary workspace, waits for a connected Qt window, opens the Add Model dialog, and closes it. On a headless Linux machine with Chromium sandbox support, use `QT_QPA_PLATFORM=offscreen python -m tests.desktop_smoke`. The optional Chromium tests use the same sandbox and browser path as the operator. On Ubuntu with restricted user namespaces, set `SO_CHROMIUM` to an installed browser covered by an AppArmor profile, such as `/usr/bin/google-chrome`. You can skip the browser download in that case.

```sh
python -m pip install playwright==1.56.0
python -m playwright install chromium --only-shell
python -m unittest -v tests.browser_smoke
```

Tests use temporary databases and loopback provider fixtures. No production service starts in CI. The bundled Inter font and Lucide icons have their respective [font](sovereign/static/Inter-LICENSE.txt) and [icon](sovereign/static/Lucide-LICENSE.txt) licenses.
