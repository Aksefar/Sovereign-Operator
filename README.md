# Sovereign Operator

A single-user, local research assistant for paid work and portfolio projects. It finds candidates, estimates their value, tests small proof artifacts and drafts pitches. You decide what to keep and perform every external action yourself.

## First run

Use Python 3.11 or newer with SQLite. The app uses the standard library. Run these commands from the repository root on Linux or WSL2. On Windows, use `py -3.12` in place of `python3` if you have Python 3.12 installed.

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
| HUMAN_ONLY | Record a manual handoff only. The app cannot send, publish, spend, place orders, change accounts or modify production. |

Each finding has three independent decisions. Approving one grants no others. A rejected or approved decision is final for its ID. Local records can be removed by the database owner, but there is no undo command. Decisions and local effects commit in the same SQLite transaction. Unknown tools, stale IDs, repeats, mismatched tiers and mixed batches fail closed. Model text is advisory and has no tool authority.

**Check legality yourself.** Use only permitted sources and authorized data. Verify consent, licensing, privacy, eligibility, applicable law, fees, taxes and platform terms before acting. Discard unverifiable proposals. Treat job listings, links and generated claims as untrusted. Neither keyword matching nor a model can certify legality.

## Configure discovery and local inference

Copy `config.toml` to `local.toml` and `opportunities.json` to `local-leads.json`. Set `leads = "local-leads.json"` in the copy. Both copies are ignored by Git. Use the same config and state directory for every command, for example:

```sh
python3 -m sovereign --config local.toml --home .operator/personal run-once
python3 -m sovereign --config local.toml --home .operator/personal daemon
```

Alternatively export `SO_CONFIG` and `SO_HOME` in each terminal. CLI paths take precedence. The leads path is relative to the config. The home path is relative to the working directory. See `.env.example` for optional process overrides. The app does not load a dotenv file. Restart services after changing configuration. Lead files are reread each cycle.

### Sources and goals

- Use a JSON array under 2 MB. Start with `[]` for a board-only workflow. Each local entry needs `title`, `evidence` and `step` (up to 240, 1,200 and 500 characters), `kind` (`income` or `portfolio`), `project` (`csv` or `text`), and the numeric fields below. Include only work you have screened for lawful use. `board_id` is reserved.
- For optional live discovery set `board` to a public Greenhouse board slug for an employer you choose. This enables one read-only HTTPS GET per scan to `boards-api.greenhouse.io/v1/boards/{slug}/jobs`. No application, credentials, personal leads or model prompts are sent to the board. The default empty string disables it. Respect rate limits. A failed scan retains the previous successful source snapshot and triggers backoff.
- The supervisor takes the first goal with matching kind and a case-insensitive keyword substring in the title. It selects the highest scoring unseen matches for analysis, proof and drafting. The goal name and normalized lead data determine identity. Changes create fresh decisions. Missing matches leave the brief and pending queue after a successful scan. An identical returning match retains its decisions.
- The brief is regenerated each cycle, on decisions and by `brief`. It shows up to ten active candidates ranked by `60 × (payoff × chance + point_value × points) / minutes`. Supply gross payoff in dollars (0–1,000,000), probability (0–1), portfolio points (0–5) and effort in minutes (1–100,000). The default weight is 15 per portfolio point. The score mixes money and career value. For example, the sample CSV service scores 44 units/hour with an estimated gross of $24/hour before costs. Board matches get a 30-minute review estimate and one portfolio point with unknown pay excluded.

### Model endpoints

The default provider is `offline`, with rule-based assessments and templates. For Ollama, install the runtime locally, start it if necessary and fetch models that fit your hardware. Model downloads require Internet access. For example, with Ollama running:

```sh
ollama pull qwen2.5:3b
ollama pull qwen2.5:7b
SO_PROVIDER=ollama SO_HOME=.operator/ollama python3 -m sovereign run-once
```

For persistent use set `provider = "ollama"` in your local config. For an OpenAI-compatible local server set `provider = "openai"`, `endpoint = "http://127.0.0.1:1234"` (adjust the port), and use its actual model IDs. The heavy model critiques feasibility and evidence. The fast model drafts. Both names can reference one model. Only unauthenticated loopback HTTP origins with an explicit port and no path are supported. The adapter appends `/api/chat` or `/v1/chat/completions`. Use a trusted local server with cloud forwarding disabled. It receives title, evidence and estimates. Test with a separate home because existing findings are intentionally reused across model changes.

## Continuous operation and recovery

- The daemon respects the persisted next run, including after `run-once`. It checks every five seconds and defaults to 30 minutes between completed cycles. Manual runs bypass the usual interval, while daily limits, the active worker lease and failure backoff still apply. Use one daemon per home.
- Default limits are 3 new findings per cycle, 96 cycles, 24 model calls and 32,000 reserved token units per UTC day. Each request reserves the UTF-8 prompt length in bytes plus 256 for wrapping and the configured maximum output before sending. This is conservative accounting, not an exact tokenizer measurement. Both APIs receive the generation cap. Failed calls remain charged. Exhausted inference budgets fall back to templates. Timeouts apply to socket operations.
- `status` reports Unix timestamps, current UTC usage, goals and recent runs. A stale daemon state after a power loss can be recognized by old heartbeat timestamps. A running cycle with a heartbeat older than 300 seconds can be reclaimed. Failures retry after 5, 10, 20 seconds and so on up to an hour. Check model availability, source validity and file permissions if failures persist.
- Stop with Ctrl+C or SIGTERM on POSIX. Allow the current bounded operation to finish. For unattended operation use a process manager such as systemd or Windows Task Scheduler with the repository as the working directory, an absolute Python path and restart on failure. Keep the host awake. WSL must remain running.
- Keep the private home on local disk. It contains `operator.sqlite3` in WAL mode and `proof/<key>/` directories. The database holds runs, goals, findings, drafts, decisions, shortlist, schedule, usage and the latest brief. Stop all processes before copying the whole home for backup. Use disk encryption and monitor space as history grows.
- Each proof contains a runnable Python example with unit tests and a 1,000-iteration microbenchmark, plus `results.json`. Reproduce with `python3 -I -S -B csv_audit.py` or `python3 -I -S -B text_counts.py` inside the proof directory. Only fixed repository code runs, in a temporary working directory with isolated Python, a minimal environment, no stdin and a ten-second timeout. This is process isolation, not a security sandbox for arbitrary code. Never replace the templates with untrusted code.

## Development checks

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m ruff check sovereign tests
.venv/bin/python -m ruff format --check sovereign tests
.venv/bin/python -m unittest discover -v
```

On Windows use `.venv\Scripts\python.exe` instead of `.venv/bin/python`. Tests use temporary homes, local HTTP fixtures and a mocked board response. The bounded lifecycle test starts and stops a worker on POSIX. GitHub Actions only runs lint, formatting checks and tests. It never schedules a persistent service or uses live accounts.
