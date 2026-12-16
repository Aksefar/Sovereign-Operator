# Sovereign Operator

A single-user, local research assistant for paid work and portfolio projects. It finds candidates, estimates their value, tests small proof artifacts and drafts pitches. You decide what to keep and perform all outreach, purchases and publishing yourself.

## First run

Use Python 3.11 or newer with SQLite. Install PyYAML for the file registry. From the repository root on Linux or WSL2, create and activate a virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

On Windows PowerShell use these commands and substitute `python` for `python3` below.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Activate the same environment in each terminal. Run one cycle and inspect the results.

```sh
python3 -m sovereign run-once
python3 -m sovereign status
python3 -m sovereign brief
python3 -m sovereign queue
```

With the default config and a new workspace, expect **3 findings and 9 pending actions**, with the text benchmark first. This dry run writes local state and tests examples. It makes no network requests. The sample opportunities are hypothetical, with no verified buyers or guaranteed income. Repeating the cycle against unchanged inputs adds zero actions.

Run the scheduler and the dashboard in separate terminals, in the same directory.

```sh
python3 -m sovereign daemon
```

```sh
python3 -m sovereign web --port 8765
```

Open `http://127.0.0.1:8765/` in a browser on the same machine. Refresh for the latest snapshot. Use **Decision history** to review outcomes. The server binds to IPv4 loopback, checks Host, Origin and form tokens, escapes content and has no remote assets. It assumes a trusted single-user machine. Any local user or process able to access the port can operate the dashboard. Do not expose it through a public proxy, tunnel or shared account.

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

Alternatively export `SO_CONFIG` and `SO_HOME` in each terminal. CLI paths take precedence. The leads path is relative to the config. The home path is relative to the working directory. See `.env.example` for optional process overrides. The app does not load a dotenv file. Restart services after changing TOML or exported variables. Lead and model files are reread each cycle.

### Sources and goals

- Use a JSON array under 2 MB. Start with `[]` for a board-only workflow. Each local entry needs `title`, `evidence` and `step` (up to 240, 1,200 and 500 characters), `kind` (`income` or `portfolio`), `project` (`csv` or `text`), and the numeric fields below. Include only work you have screened for lawful use. `board_id` is reserved.
- For optional live discovery set `board` to a public Greenhouse board slug for an employer you choose. This enables one read-only HTTPS GET per scan to `boards-api.greenhouse.io/v1/boards/{slug}/jobs`. No application, credentials, personal leads or model prompts are sent to the board. The default empty string disables it. Respect rate limits. A failed scan retains the previous successful source snapshot and triggers backoff.
- The supervisor takes the first goal with matching kind and a case-insensitive keyword substring in the title. It selects the highest scoring unseen matches for analysis, proof and drafting. The goal name and normalized lead data determine identity. Changes create fresh decisions. Missing matches leave the brief and pending queue after a successful scan. An identical returning match retains its decisions.
- The brief is regenerated each cycle, on decisions and by `brief`. It shows up to ten active candidates ranked by `60 × (payoff × chance + point_value × points) / minutes`. Supply gross payoff in dollars (0–1,000,000), probability (0–1), portfolio points (0–5) and effort in minutes (1–100,000). The default weight is 15 per portfolio point. The score mixes money and career value. For example, the sample CSV service scores 44 units/hour with an estimated gross of $24/hour before costs. Board matches get a 30-minute review estimate and one portfolio point with unknown pay excluded.

## Model registry

A fresh installation uses deterministic templates until you enable models. Each finding keeps its original decisions and drafts. To try a new model with the same samples, set a fresh `SO_HOME` in **all** terminals before adding models. Use a single private home for normal operation. Existing databases gain the new tables on startup.

**Enabling an endpoint authorizes inference there.** It may receive titles, evidence, estimates, project metadata and earlier model assessments. Cloud API calls may incur charges. Use an account with provider-side limits, verify the host and model IDs, and check data-sharing permissions first. No model can send a pitch, make a purchase, change an account or run generated code.

### Three ways to register models

1. **File** — Copy `models.example.yaml` to `models.yaml` beside your TOML file. Edit the model IDs, limits and `enabled` flags. All examples start disabled. Set `SO_MODELS` to select another file. Only variable names belong in YAML. The file is read with PyYAML's safe loader at each cycle and when managing models.
2. **Dashboard** — Open **Models & routing** at `http://127.0.0.1:8765/models`. Add or toggle models and see reported usage, charged tokens, remaining allowance, cooldowns and recent fallback events. Status refreshes every 15 seconds. The add form stays open while editing.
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

- Export `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in the processes that use the official endpoints. Both names are restricted to the corresponding default URL. The app reads keys from the process environment at call time. Restart an existing process to inherit new shell exports. Use the same environment for the daemon, CLI and web server so availability agrees.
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

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m ruff check sovereign tests
.venv/bin/python -m ruff format --check sovereign tests
.venv/bin/python -m unittest discover -v
```

On Windows use `.venv\Scripts\python.exe` instead of `.venv/bin/python`. Tests use temporary homes, local HTTP fixtures and a mocked board response. The bounded lifecycle test starts and stops a worker on POSIX. GitHub Actions only runs lint, formatting checks and tests. It never schedules a persistent service or uses live accounts.
