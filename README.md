# Transaction Pattern Detector

Detect structuring with deterministic Python code, then use an LLM to explain the
computed result. The detector produces exact evidence. The LLM never decides
which accounts qualify or calculates amounts, counts or time windows.

## Run in under five minutes

Python 3.11 or newer. There are no runtime dependencies. Run commands from this
project directory. Only the tests need pytest:

```powershell
python -m pip install -r requirements.txt
python -m pytest -q
python -m structuring --out outputs/flags-template.json
```

The supplied CSV has 510 transactions across 151 accounts. The detector returns
six accounts, ACC-1001 through ACC-1006, with one episode each. The template run
is offline and provides a reproducible reference for checking the detector.

## Generate LLM explanations

The LLM stage is a required part of the assignment; the offline template is a
fallback and a way to inspect the detector without a provider account. Use Groq
or a running local Ollama server to exercise the LLM stage.

PowerShell:

```powershell
$env:GROQ_API_KEY = "your-api-key"
python -m structuring --provider groq --require-llm --out outputs/flags-groq.json
```

Bash:

```bash
export GROQ_API_KEY="your-api-key"
python -m structuring --provider groq --require-llm --out outputs/flags-groq.json
```

The default model is `openai/gpt-oss-20b`. Override it with `--model`. A key saved
as a Windows user environment variable is available in newly opened terminals.
For an already open PowerShell session, load that saved value with:

```powershell
$env:GROQ_API_KEY = [Environment]::GetEnvironmentVariable("GROQ_API_KEY", "User")
```

The program reads the environment variable directly. It does not load `.env`
files, and credentials are never included in output JSON or source files.

Alternatively, after installing Ollama:

```powershell
ollama pull llama3.2:3b
python -m structuring --provider ollama --require-llm --out outputs/flags-ollama.json
```

Each episode makes one sequential LLM request. Request starts are at least 2.1
seconds apart by default; `--min-interval SECONDS` makes that configurable. A 429
is retried once only when its valid Retry-After delay is at most 30 seconds
(`--max-retry-wait`). Otherwise remaining episodes use templates. Provider errors
also disable further calls for that run. Individual rejected narratives use a
correct template without changing any flag.

Actual limits depend on the provider account and token usage. Pacing requests
does not guarantee staying under every quota. See the
[Groq rate-limit documentation](https://console.groq.com/docs/rate-limits).

## Inputs and output

```powershell
python -m structuring --transactions data/transactions.csv --config data/config.json --out outputs/flags.json
```

The CSV requires `txn_id`, `account_id`, `counterparty`, `amount`, `direction`,
`timestamp`, and `channel`. Amounts must be finite and positive; use `direction`
for credits/debits. Duplicate transaction IDs, missing fields, invalid config,
and mixed timezone-aware/naive timestamps are rejected. Errors identify the CSV
line when applicable. Aware timestamps are normalized to UTC; naive timestamps
are treated as belonging to one common, unspecified timezone, matching the input.

Each JSON record contains `account_id`, the configured `rule`, computed `result`,
exact `transactions`, `narrative`, `narrative_source` (`llm` or `template`), and
`fallback_reason`. Amounts are decimal strings with no rounding; timestamps
preserve seconds, microseconds and offsets. `span_microseconds` is the exact
duration; `span_hours` is a Decimal representation and may repeat in base ten.
Evidence rows stay in JSON. They are omitted from the LLM prompt, which receives
only the account, rule and computed result summary.

Normal completion returns status 0. Bad input returns 2. With `--require-llm`, any
template fallback also returns 2, while preserving the evidence in the output
file. This prevents a provider failure from being mistaken for a successful LLM
integration check. Windows consoles that cannot encode model punctuation display
escape sequences instead of crashing; JSON retains the original text.

## Detection rule and episode policy

For each `account_id`, consider only credits satisfying `0 < amount < threshold`.
Counterparties and channels do not affect eligibility. A window qualifies when
its count is at least the configured minimum, its sum is strictly greater than
the threshold, and its last-minus-first timestamp is at most the configured
window. Thus exactly 72 hours qualifies, but a deposit or aggregate exactly at
the threshold does not. Debits never offset eligible credits.

The detector sorts by `(timestamp, txn_id)` and maintains a two-pointer window
with a running Decimal total. Qualifying windows sharing transaction evidence
are grouped transitively into episodes. Each episode reports its highest-total
valid window, breaking ties by earliest start and then earliest end. The union
of all windows is never reported as evidence: that union could exceed 72 hours.
Separate episodes for the same account produce separate records.

## Verification and limitations

Tests cover supplied positives/near-misses, exact thresholds and boundaries,
config changes, separate accounts/episodes, input validation, precision,
timezones, provider errors, throttling/retries, output guards, and the CLI. An
independent exhaustive-window oracle checks 150 generated datasets against the
optimized detector. All automated tests run offline using fake providers.

Narrative checks reject unsupported numeric tokens, missing key facts, obvious
intent/verdict words, empty responses, and malformed paragraphs. They are useful
checks, not proof that arbitrary prose is factually correct. Existing numbers
can still be put in the wrong context. The deterministic JSON remains the
auditable record. See `DESIGN.md` and `DECISIONS.md`.

Detection is O(n log n) including sorting, with an O(n) scan. The scan uses
constant auxiliary window/episode state, but the current CSV loader, duplicate-ID
set, sorted account lists and returned evidence still use O(n) memory. For data
larger than memory, externally sort by account/time and stream one account at a
time; an event-stream version would also need explicit handling of late events.

## Code layout

| File | Purpose |
| --- | --- |
| `structuring/detector.py` | Validated data types, CSV/config loading, pure detection and exact evidence |
| `structuring/explainer.py` | Summary-only prompts, Groq/Ollama clients, narrative checks and fallback |
| `structuring/cli.py` | Arguments, CSV-in/JSON-out, console output and status codes |
| `tests/` | Offline regression tests and exhaustive-window comparison |
| `DESIGN.md` | Short boundary design note and rejected alternative |
| `DECISIONS.md` | Material decisions, AI assistance, uncertainty and time spent |
