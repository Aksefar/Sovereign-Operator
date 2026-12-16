# Sovereign Operator

A single-user, local research assistant for paid work and portfolio projects. It finds candidates, estimates their value, tests small proof artifacts and drafts pitches. You decide what to keep and perform all outreach, purchases and publishing yourself.

![Sovereign Operator with live activity, approval counts and a ranked brief](docs/cockpit.png)

## Install and start

Use Python 3.11 or newer with SQLite and venv support. Internet access is required for the initial package install. The built-in web server serves the JavaScript, CSS, Inter font and Lucide icons locally. No Node.js, provider account or model download is required for the offline workflow.

**Windows** — Double-click `install.bat` once, then `start.bat`. The equivalent commands in PowerShell are

```powershell
.\install.bat
.\start.bat
```

**Linux, macOS or WSL2** — From the repository directory run

```sh
./install.sh
./start.sh
```

If archive extraction dropped the executable bits, run `chmod +x install.sh start.sh` first. The installer uses a private `.venv`, installs pinned runtime packages, copies the examples to `.env` and `models.yaml` only when missing, and initializes SQLite. Rerunning the installer preserves your files. On systems with multiple Python installations, ensure that `python3` or the Windows `py -3` launcher selects 3.11 or newer.

Open **http://127.0.0.1:8765/** on the same machine. The launcher prints the URL, runs the scheduler in a background thread and handles web requests in the same process. Leave the terminal open. Ctrl+C stops both. Use `./start.sh --port 9000` or `.\start.bat --port 9000` if the default port is busy.

A fresh workspace runs immediately and produces **3 sample findings and 9 pending decisions**. A restart respects the saved schedule. Unchanged inputs produce zero additional decisions. The default models are disabled and discovery uses local data. The sample opportunities are hypothetical, with no verified buyers or guaranteed income.

## Use the cockpit

| View | What you can do |
| --- | --- |
| Mission Control | Check daemon heartbeat, next cycle, recent runs, token counts and pending decisions. Run a cycle immediately within the existing lease, retry and budget limits. |
| Live Activity | Filter the most recent 100 events by agent, severity or model. Pause the stream without stopping the scheduler. Select an event to inspect the session. |
| Approval Gate | Inspect evidence and rationale before approving or rejecting an action. Decision history shows what changed. |
| What To Do Next | Compare estimated payoff, effort and portfolio value. Jump directly to a proposal or its proof. |
| Task Board and Sessions | Follow each lead from queued to running, awaiting approval, completed or failed. A completed review means all three decisions were recorded. No external work is implied. Select a task or run for its trace. |
| Models & Usage | Register or toggle models. Inspect measured usage, reservations, cooldowns and fallback chains. |
| Memory and Workspace | Read findings and drafts, open generated Python files and inspect benchmark results. The file viewer only serves the expected files for known findings. |
| Settings | Adjust validated numeric limits stored in SQLite. They override TOML for this workspace. Changes apply on the next cycle. Edit the dashboard port in `.env` for the next launch. Credential indicators only report presence. |

The browser polls the local JSON API every three seconds while visible. Live views read `/api/state`, `/api/sessions/<id>`, `/api/tasks`, `/api/approvals`, `/api/models`, `/api/settings`, `/api/memory` and `/api/artifacts/<key>/<filename>`. A manual cycle returns a run ID while work continues in the background. The dashboard checks Host, Origin and form tokens. It assumes a trusted single-user machine. Other local processes with access to the port can operate the dashboard. Do not expose it through a public proxy, tunnel or shared account.

## CLI and standalone services

In another terminal, activate the installed environment with `. .venv/bin/activate` on Unix or `.\.venv\Scripts\Activate.ps1` on Windows PowerShell. Use `python` in place of `python3` on Windows. Alternatively invoke `.venv\Scripts\python.exe` directly.

```sh
python3 -m sovereign status
python3 -m sovereign run-once
python3 -m sovereign brief
python3 -m sovereign queue
```

For separate process management use `python3 -m sovereign daemon` and `python3 -m sovereign web --port 8765` in separate terminals. The combined launcher already provides both services. Use one daemon per workspace.

## Review a decision

Inspect the exact proposal, rationale, evidence, risk, reversibility and recommendation before deciding. Copy the full action ID from `queue`. Replace the angle-bracket arguments below.

```text
python3 -m sovereign approve <id>
python3 -m sovereign reject <id>
python3 -m sovereign approve <shortlist-id-1> <shortlist-id-2>
python3 -m sovereign queue --all
```

| Tier | Scope |
| --- | --- |
| AUTOPILOT | Read configured sources, analyze, run trusted proof templates, draft privately and refresh the brief. |
| BATCH_APPROVAL | Add to the SQLite shortlist. Up to 100 distinct batch IDs can be decided together. Rejecting a shortlist removes that candidate from the brief. |
| ONE_BY_ONE_APPROVAL | Stage one exact private draft in the SQLite `staged` table. |
| HUMAN_ONLY | Record a manual handoff only. The app cannot send outreach, publish, make purchases, place orders, change accounts or modify production. |

Each finding has three independent decisions. Approving one grants no others. A rejected or approved decision is final for its ID. Local records can be removed by the database owner, but there is no undo command. Decisions and local effects commit in the same SQLite transaction. Unknown tools, stale IDs, repeats, mismatched tiers and mixed batches fail closed. Model text is advisory and has no tool authority.

**Check legality yourself.** Use only permitted sources and authorized data. Verify consent, licensing, privacy, eligibility, applicable law, fees, taxes and platform terms before acting. Discard unverifiable proposals. Treat job listings, links and generated claims as untrusted. Neither keyword matching nor a model can certify legality.

## Configure discovery

Copy `config.toml` to `local.toml` and `opportunities.json` to `local-leads.json`. Set `leads = "local-leads.json"` in the copy. Both copies are ignored by Git. Use the same config and state directory for every command as shown below.

```sh
python3 -m sovereign --config local.toml --home .operator/personal run-once
python3 -m sovereign --config local.toml --home .operator/personal daemon
```

Alternatively export `SO_CONFIG` and `SO_HOME` in each terminal. CLI paths take precedence. The leads path is relative to the config. The home path is relative to the working directory. See `.env.example` for optional process overrides. The CLI reads `.env` without shell evaluation or variable interpolation. Existing shell values take precedence. Supported names start with `SO_` or end with `_API_KEY` or `_BASE_URL`. Export other custom key names in your shell. Restart services after changing TOML or exported variables. Lead and model files are reread each cycle.

### Sources and goals

- Use a JSON array under 2 MB. Start with `[]` for a board-only workflow. Each local entry needs `title`, `evidence` and `step` (up to 240, 1,200 and 500 characters), `kind` (`income` or `portfolio`), `project` (`csv` or `text`), and the numeric fields below. Include only work you have screened for lawful use. `board_id` is reserved.
- For optional live discovery set `board` to a public Greenhouse board slug for an employer you choose. This enables one read-only HTTPS GET per scan to `boards-api.greenhouse.io/v1/boards/{slug}/jobs`. No application, credentials, personal leads or model prompts are sent to the board. The default empty string disables it. Respect rate limits. A failed scan retains the previous successful source snapshot and triggers backoff.
- The supervisor takes the first goal with matching kind and a case-insensitive keyword substring in the title. It selects the highest scoring unseen matches for analysis, proof and drafting. The goal name and normalized lead data determine identity. Changes create fresh decisions. Missing matches leave the brief and pending queue after a successful scan. An identical returning match retains its decisions.
- The brief is regenerated each cycle, on decisions and by `brief`. It shows up to ten active candidates ranked by `60 × (payoff × chance + point_value × points) / minutes`. Supply gross payoff in dollars (0–1,000,000), probability (0–1), portfolio points (0–5) and effort in minutes (1–100,000). The default weight is 15 per portfolio point. The score mixes money and career value. For example, the sample CSV service scores 44 units/hour with an estimated gross of $24/hour before costs. Board matches get a 30-minute review estimate and one portfolio point with unknown pay excluded.

## Model registry

A fresh installation uses deterministic templates until you enable models. Each finding keeps its original decisions and drafts. To try a new model with the same samples, set a fresh `SO_HOME` in **all** terminals before adding models. Use a single private home for normal operation. Existing databases gain the new tables on startup.

**Enabling an endpoint authorizes inference there.** It may receive titles, evidence, estimates, project metadata and earlier model assessments. Cloud API calls may incur charges. Use an account with provider-side limits, verify the host and model IDs, and check data-sharing permissions first. No model can send a pitch, make a purchase, change an account or run generated code.

### Three ways to register models

1. **File** — The installer creates `models.yaml` from `models.example.yaml`. For manual installation place it beside your TOML file. Edit the model IDs, limits and `enabled` flags. All examples start disabled. Set `SO_MODELS` to select another file. Only variable names belong in YAML. The file is read with PyYAML's safe loader at each cycle and when managing models.
2. **Dashboard** — Open **Models & Usage** at `http://127.0.0.1:8765/models`. Add or toggle models and see reported usage, charged tokens, remaining allowance, cooldowns and recent fallback events. Status refreshes every three seconds. The add form stays open while editing.
3. **CLI** — Use a unique ID per endpoint/model. CLI and dashboard entries persist in SQLite. They coexist with file entries. Duplicate IDs are rejected. Set `--enabled` explicitly or enable later.

For a single local model, start Ollama and pull a model that fits your hardware. Model downloads require Internet access.

```sh
ollama pull qwen2.5:3b
python3 -m sovereign add-model laptop --provider ollama --model-name qwen2.5:3b --tier fast --strengths classification,drafting --daily-token-limit 24000 --rpm-limit 20 --enabled
python3 -m sovereign models
python3 -m sovereign test-routing --task reasoning --depth 4
python3 -m sovereign run-once
python3 -m sovereign routes
```

These examples register additional models disabled. Check the names against your provider's available models. The OpenAI adapter uses the API, which has separate credentials and billing from the ChatGPT app.

```sh
python3 -m sovereign add-model research --provider openai --model-name gpt-4.1 --tier frontier --strengths research,reasoning --priority 20 --daily-token-limit 8000
python3 -m sovereign add-model analyst --provider anthropic --model-name claude-sonnet-4-6 --tier frontier --strengths research,reasoning,coding --priority 10 --daily-token-limit 8000
python3 -m sovereign add-model workstation --provider openai_compatible --base-url http://127.0.0.1:1234/v1 --model-name local-model --tier balanced --strengths coding --rpm-limit 10
python3 -m sovereign list-models
python3 -m sovereign toggle-model workstation --enabled
python3 -m sovereign test-routing --task coding --depth 2 --context-tokens 500 --retries 0
python3 -m sovereign toggle-model workstation --no-enabled
```

Use `toggle-model ID` to invert state. Enable/disable changes apply to the next selection, leaving in-flight requests alone. A file model retains its toggle until the definition changes. Removing it from the file removes that definition. History and daily usage follow the registry ID across restarts. The first explicit registry supersedes the older TOML `provider`, `endpoint`, `fast_model` and `heavy_model` shorthand. In particular, `provider = "offline"` controls the legacy fallback only. Disable all registered models to stop inference.

### Credentials and URL format

- Export `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in the processes that use the official endpoints. Both names are restricted to the corresponding default URL. The app reads keys from the process environment at call time. Keep `.env` private if you use it for credentials. Restart an existing process to inherit new shell exports. Use the same environment for the daemon, CLI and web server so availability agrees.
- Use `--api-key-env CUSTOM_API_KEY` for a custom authenticated server. Supply the actual key through your secret manager. For custom credentials **added through the dashboard**, also set `CUSTOM_API_KEY_BASE_URL` in the web process to the exact base URL without a trailing slash. This binds the chosen variable to an approved destination. CLI and YAML definitions are trusted operator input. Never paste key values into URLs, forms, command lines or Git.
- Use HTTPS for remote endpoints. Plain HTTP is restricted to loopback. URLs cannot contain credentials, query strings or fragments. Redirects are refused. Ollama appends `/api/chat`. OpenAI and compatible servers append `/chat/completions`, Anthropic appends `/messages`. For those three providers an origin without a path defaults to `/v1`. Include the whole API prefix for nonstandard paths. Compatible servers must accept non-streaming Chat Completions with `max_tokens`.

### Routing and failure handling

| Worker | Task hint | Typical complexity |
| --- | --- | --- |
| Lead hunter | classification | Low |
| Market analyst | research | High |
| Portfolio test review | coding | Medium |
| Proposal drafter | drafting | Low |
| Next-step synthesizer | reasoning | High |

Each new match can use five calls before retries. The deterministic classifier combines the worker hint, prompt size, step depth and previous attempts. No model tokens are used to classify routing complexity. Low prefers fast, medium prefers balanced then fast, high prefers frontier then balanced. Within a tier, task strength, loopback locality, higher priority and finally ID break ties. One available model handles all task types within its limits. `test-routing` previews a decision without contacting a provider or changing usage.

Each attempt atomically reserves tokens in SQLite before network I/O. The router enforces per-ID `daily_token_limit`, a rolling 60-second `rpm_limit` and the global TOML limits. It reserves UTF-8 prompt bytes plus 256 wrapping units and the configured maximum completion. When the provider reports counts, the ledger reconciles to input plus output tokens. Missing usage, failed calls and interrupted reservations retain the full charge. The cap applies to admission using that estimate. Tokenizers, hidden server overhead and actual provider billing can differ. This is not a dollar cap.

A timeout, quota response, HTTP 429 or malformed response triggers per-model backoff and immediate selection of another eligible model. The same model is tried at most once per operation. If all models are unavailable, deterministic templates let the cycle continue. `routes` shows the latest 30 attempts including the selected ID, reason, fallback chain and token charge. The SQLite `routes` table retains the history. Logs omit prompts, response bodies and credential values. Findings and drafts remain in the private workspace.

### Offline failover demonstration

```sh
python3 -m tests.demo
```

This runs the real `run-once` CLI twice in separate temporary homes against loopback test servers. The first run exhausts a frontier allowance, receives HTTP 429 on the next provider and completes through a secondary provider. The second routes all 15 tasks to a single model. Both should leave nine decisions pending. No real API credentials are required.

## Continuous operation and recovery

- The daemon respects the persisted next run, including after `run-once`. It checks every five seconds and defaults to 30 minutes between completed cycles. Manual runs bypass the usual interval, while daily limits, the active worker lease and failure backoff still apply. Use one daemon per home.
- Default limits are 3 new findings per cycle, 96 cycles, 24 model calls and 32,000 reserved token units per UTC day. Timeouts apply to socket operations.
- `status` reports Unix timestamps, current UTC usage, goals and recent runs. A stale daemon state after a power loss can be recognized by old heartbeat timestamps. A running cycle with a heartbeat older than 300 seconds can be reclaimed. Failures retry after 5, 10, 20 seconds and so on up to an hour. Check model availability, source validity and file permissions if failures persist.
- Stop with Ctrl+C or SIGTERM on POSIX. Allow the current bounded operation to finish. For unattended operation use a process manager such as systemd or Windows Task Scheduler with the repository as the working directory, an absolute Python path and restart on failure. Keep the host awake. WSL must remain running.
- Keep the private home on local disk. It contains `operator.sqlite3` in WAL mode and `proof/<key>/` directories. The database holds runs, goals, findings, drafts, decisions, shortlist, schedule, usage and the latest brief. Stop all processes before copying the whole home for backup. Use disk encryption and monitor space as history grows.
- Each proof contains a runnable Python example with unit tests and a 1,000-iteration microbenchmark, plus `results.json`. Reproduce with `python3 -I -S -B csv_audit.py` or `python3 -I -S -B text_counts.py` inside the proof directory. Only fixed repository code runs, in a temporary working directory with isolated Python, a minimal environment, no stdin and a ten-second timeout. Process isolation here assumes trusted templates. Never replace the templates with untrusted code.

## Development checks

For the Python suite run the following commands.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m ruff check install.py sovereign tests
.venv/bin/python -m ruff format --check install.py sovereign tests
.venv/bin/python -m unittest discover -v
```

On Windows use `.venv\Scripts\python.exe` instead of `.venv/bin/python`. Tests use temporary homes, local HTTP fixtures and a mocked board response. The bounded lifecycle test starts and stops a worker on POSIX. GitHub Actions only runs lint, formatting checks and tests. It never schedules a persistent service or uses live accounts.


Check shell syntax with `sh -n install.sh` and `sh -n start.sh`. With Node available, run `node --check sovereign/static/app.js`. Windows CI exercises the batch installer and the launcher's bounded `--help` path. The optional browser suite drives an isolated test server and temporary SQLite home.

```sh
.venv/bin/python -m pip install playwright==1.56.0
.venv/bin/python -m playwright install chromium --only-shell
.venv/bin/python -m unittest -v tests.browser_smoke
```

The bundled Inter Latin variable font and Lucide icon subset are distributed under their [font](sovereign/static/Inter-LICENSE.txt) and [icon](sovereign/static/Lucide-LICENSE.txt) licenses.
