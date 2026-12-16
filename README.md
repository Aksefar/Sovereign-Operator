# Sovereign Operator

A local desktop workspace for reviewing income and portfolio opportunities. The Qt window runs the supervisor, SQLite store, and loopback dashboard together. You control what enters the workspace, which models may see it, and which actions may proceed.

![Mission Control immediately after a clean launch](docs/cockpit.png)

## Install and launch

Use a regular desktop account with 64-bit Python 3.11 or newer, SQLite, venv, and internet access for the first install. The installer downloads PySide6 with Qt WebEngine, PyYAML, and python-dotenv into `.venv`. No Node installation, cloud credential, or local model is required to launch.

**Windows** — Double-click `install.bat` once, then `start.bat`. From PowerShell in the repository, run

```powershell
.\install.bat
.\start.bat
```

**Linux, macOS, or WSL2 with WSLg** — From the repository, run

```sh
./install.sh
./start.sh
```

If an unpacked archive lost executable permissions, run `chmod +x install.sh start.sh` first. Linux needs a graphical session, a compatible PySide6 wheel (glibc 2.34+ on x86-64), and the system libraries used by Qt and Chromium. On minimal Debian or Ubuntu desktops, install missing dependencies such as `python3-venv`, `libxcb-cursor0`, `libxkbcommon-x11-0`, `libnss3`, and `libgl1`. Run the app as a normal user with Chromium sandbox support.

Installation creates missing `.env` and `models.yaml` files and initializes `.operator/sovereign.sqlite3`. Reinstalling keeps existing configuration. The desktop binds to [127.0.0.1:8765](http://127.0.0.1:8765/) by default. Change `SO_PORT` or run `./start.sh --port 8766` if needed. Closing the window stops both the scheduler and API after any in-flight operation returns.

**Upgrading from the web release** — The new database starts empty to isolate historical sample records. The old `.operator/operator.sqlite3` and proof directories remain on disk. Re-enter real tasks and any models previously registered only in that database. The unchanged disabled example catalog from the web release is ignored. User-edited YAML remains active. Back up your private files before upgrading.

## First run

1. **Mission Control** starts with a heartbeat, no work, and no registered models. **Add Model** is optional. When inference is off, the operator uses the supplied next step and evidence, records local checks, and leaves missing estimates blank.
2. Select **New task**. Enter your goal, title, source evidence, requested next step, category, and the specific action to review. Enter estimates only when you have a basis for them. Do not enter credentials or private third-party information in task text.
3. Choose **Queue task**. Use **Run cycle** to process queued inputs immediately, or wait for the next scheduled cycle. **Task Board** shows queued, running, awaiting approval, completed, and failed work. Identical submissions have the same key and do not create duplicate approvals.
4. **What To Do Next** shows up to ten active findings with pending decisions. **Approval Gate** shows the scope, evidence, rationale, risk, reversibility, and decision history. Rejecting a shortlist removes that candidate from the brief. The brief is empty when there are no eligible pending findings.
5. Inspect **Live Activity** and **Sessions** for actual routing attempts and fallbacks. **Memory** holds findings and private drafts. **Workspace** shows the fixed Python evidence checks and measured results. Check all output against the source, local law, permissions, and your own eligibility. The application cannot certify legality, accuracy, or future earnings.

The supervisor handles source matching, feasibility analysis, evidence checks, drafting, and brief synthesis. Enabled models can contribute unverified text. Models cannot select tools, alter permissions, or execute generated code. The text check counts words in the submitted evidence. The CSV check validates an export of the input record. The isolated subprocess runs only the bundled Python script, its tests, and a timed benchmark. Results measure that check alone.

### What approval does

| Tier | Scope |
| --- | --- |
| AUTOPILOT | Local analysis, evidence checks, and drafting. Configured board reads and explicitly enabled model calls may use the network. |
| BATCH_APPROVAL | Add selected findings to the private SQLite shortlist. |
| ONE_BY_ONE_APPROVAL | Stage one reviewed draft privately in SQLite. |
| HUMAN_ONLY | Messaging, spending, ordering, publishing, production changes, account changes, and other external writes. Approval records a manual handoff only. The operator has no automated executor for these actions. |

Only a pending, current decision can be approved or rejected. Rejections never run a handler. Each state change and authorized local result commit together. Approval of a human-only action records your decision. You must still perform any external action yourself.

## Models and credentials

Open **Add Model** from Mission Control or **Models & Usage**. Pick a provider, type a unique registry ID, confirm the endpoint, then choose **Load models** or type the model ID. Set a tier, optional strengths, priority, daily token cap, and requests per minute. Models start disabled unless you explicitly authorize inference. Enabling cloud inference permits potentially billable calls and shares task details, evidence, and related analysis with that provider.

| Provider | Endpoint and authentication |
| --- | --- |
| Ollama | Defaults to `http://127.0.0.1:11434`. Use a model installed on the server. |
| OpenAI / ChatGPT | OpenAI Chat Completions with an API key, defaulting to `OPENAI_API_KEY`. **Check Codex sign-in** runs only `codex login status` if installed. It returns a status label. ChatGPT subscription credentials remain with the CLI and cannot authorize API calls here. |
| Claude / Anthropic | Messages API with an API key, defaulting to `ANTHROPIC_API_KEY`. |
| Custom / local | Choose OpenAI-compatible, supply the base URL and model ID, and optionally set a provider label and key. Plain HTTP is restricted to loopback. Use HTTPS elsewhere. |

**Test connection** reads the provider's model catalog using `/api/tags` or the API's `/models` route. It sends no prompt. A catalog match confirms visibility. Inference access, quota, and API compatibility are verified only by a real call. Some compatible services omit a catalog. A manually entered model ID still works with a compatible inference API.

- Use the password field or an environment variable name. Pasted keys are saved as **plaintext in the private .env file**, with a generated variable and a pinned destination. SQLite stores only the variable name. Protect the file with OS permissions and disk encryption. Settings shows credential presence only.
- For a custom environment variable supplied in the UI, define both the variable and its corresponding `NAME_BASE_URL` in advance. For instance, `CUSTOM_API_KEY_BASE_URL` must exactly match the normalized destination of `CUSTOM_API_KEY` without a trailing slash. Official environment keys are restricted to official endpoints.
- Shell variables take precedence. The .env loader reads `SO_*`, `*_API_KEY`, and `*_BASE_URL` without interpolation. Restart after editing the file externally. Do not place credentials in URLs, model labels, command arguments, or YAML.
- `models.yaml` is a mapping with a `models` list. Each entry requires `id`, `provider` (`ollama`, `openai`, `anthropic`, or `openai_compatible`), and `model_name`. Optional fields are `provider_label`, `base_url`, `api_key_env`, `capability_tier`, `strengths` (list), `priority`, `daily_token_limit`, `rpm_limit`, and `enabled`. File changes reload on registry access or the next cycle. Keep IDs distinct from CLI and UI entries. A changed YAML definition reapplies its enabled flag. **Edit limits** saves a workspace override that takes precedence over YAML while that entry exists.

### Routing and usage

The router classifies each operation using task type, input size, step depth, and retry count. Low complexity favors fast models, medium favors balanced, and high favors frontier. Within a tier, matching strengths, loopback locality, then higher priority win. One eligible model can handle all five operations.

Before a call, SQLite reserves the UTF-8 prompt size plus 256 units of framing allowance and the maximum output length. The transaction checks the model cap, global cap, call count, and RPM. After a response, provider-reported prompt and completion tokens replace the reservation. Missing usage, failed calls, or interruptions retain a separate budget debit. These reservations never appear as reported token usage. A provider can report more than the reservation. Use provider-side spending limits for financial controls.

Rate limits, quota errors, timeouts, missing credentials, and insufficient budget trigger fallback. A failing model enters cooldown. Attempts and the fallback chain are stored in SQLite. If no model is eligible, the cycle continues with the input and local checks. Daily limits reset at UTC midnight.

## CLI and background operation

In the repo, activate the environment using `. .venv/bin/activate` on Unix or `.venv\Scripts\activate.bat` in Windows Command Prompt. Use these commands independently.

```sh
python -m sovereign status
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

Choose one runtime per workspace. Use `python -m sovereign desktop` for the native window, `python -m sovereign start` for the scheduler and browser interface, `python -m sovereign daemon` for the scheduler alone, or `python -m sovereign web` for the interface alone. A headless installation needs only `requirements.txt`. The loopback server assumes a trusted single-user machine. Do not expose it through a proxy, tunnel, or public network.

### Sources and scheduling

The default configuration has no goals, board, or leads. Desktop and CLI submissions persist directly in SQLite. Optional file discovery uses a private copy of `config.toml` selected through `SO_CONFIG`. Point `leads` at a private JSON array such as the ignored `local-leads.json`. Replace `goals = []` with TOML `[[goals]]` tables containing a unique `name`, a `kind` of `income` or `portfolio`, and a nonempty `keywords` list. The first matching kind and title keyword wins.

Each JSON object needs `title`, `evidence`, `step`, `kind`, `project` (`text` or `csv`), and an explicit `actions` list. Valid actions are `shortlist`, `stage`, `message`, `publish`, `spend`, `order`, `production`, `account`, and `external_write`. Optional `minutes`, `points` (0–5), and paired `payoff` and `chance` (0–1) support ranking. The score is `60 × (payoff × chance + point_value × points) / minutes` using supplied components only. Unscored entries follow scored ones. An optional Greenhouse `board` slug enables read-only public job discovery for configured goals. Matches enter private shortlist review without assumed compensation, time, or portfolio value.

The scheduler checks every five seconds and defaults to 30 minutes between cycles. Without configured file sources, it stays idle until there is unprocessed input or an interrupted run. The default guards allow three new findings per cycle, 96 cycles, 24 model calls, and 32,000 token budget units per UTC day. A manual cycle bypasses the interval while respecting the worker lease, backoff, and daily caps. A worker heartbeat older than 300 seconds permits interrupted-run recovery. Failures back off exponentially from five seconds to one hour.

For continuous operation, keep the host awake and use a process manager with the repository as its working directory. Allow bounded calls to finish during shutdown. Stop all processes before backing up the private home, .env, model registry, and input files. Keep them on local storage and monitor disk usage as history grows.

## Verification

Run the following after installation with the virtual environment active.

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check install.py sovereign tests
python -m ruff format --check install.py sovereign tests
python -m unittest discover -v
python -m tests.desktop_smoke
```

The desktop smoke test opens a temporary workspace, waits for a connected Qt window, opens the model wizard, and closes it. On a headless Linux machine with Chromium sandbox support, use `QT_QPA_PLATFORM=offscreen python -m tests.desktop_smoke`. The optional Chromium interaction tests run with

```sh
python -m pip install playwright==1.56.0
python -m playwright install chromium --only-shell
python -m unittest -v tests.browser_smoke
```

Tests use temporary databases and loopback provider fixtures. No production service starts in CI. The bundled Inter font and Lucide icons have their respective [font](sovereign/static/Inter-LICENSE.txt) and [icon](sovereign/static/Lucide-LICENSE.txt) licenses.
