# Rebar

Evidence-based architecture triage from the command line. Rebar snapshots one
application repository, uses [TrailTracker](https://github.com/jonathanpopham/trailtracker)
to orient eight focused model reviews, validates citations, and produces diagrams,
ADR records and an engineering backlog.

```sh
rebar assess ./application --config rebar.yml \
  --evidence ./sanitized-runtime-evidence --out ./architecture-report
```

The target is the application, not TrailTracker. This is first-pass triage, not a
production-readiness certification. Missing workload, deployment identity and
runtime behavior remain explicit unknowns. Valid citations still require human
review of the model's interpretation.

## Install

Use Python 3.11+ on macOS or Linux. From this repository:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
rebar --help
```

Install TrailTracker separately using its README. Rebar checks installed `help`,
`capabilities`, and `version` before invoking documented `brief`, `stats`, `graph`,
`extract domains`, and `extract layers` commands. CI pins v0.1.1 at commit
`07a63af4565ee3be443cdfe6731852fa21c266e7`. Its language depth varies, domains are
heuristic, and dynamic/framework/cross-language relationships may be unresolved.

For SVG and PNG output, install Node.js 24 and the pinned development renderer:

```sh
npm ci
export PATH="$PWD/node_modules/.bin:$PATH"
```

Mermaid CLI uses Chromium/Puppeteer; installation may download a browser. An
operator-owned Puppeteer JSON file can be supplied through
`render.puppeteer_config`. CI's `--no-sandbox` setting is only for its disposable
runner, not a default. Missing tools produce explicit partial reports.

## Configure and run

Copy [rebar.example.yml](rebar.example.yml) to an operator-owned location and set
the model to one available on your local OpenAI-compatible server:

```yaml
provider:
  adapter: openai-compatible
  endpoint: http://127.0.0.1:11434/v1
  model: your-installed-model
  external: false
budgets:
  context_chars: 60000
  output_tokens: 6000
  seconds: 600
  cost_usd: 0
```

Rebar does not start servers, download models or install target dependencies.
The adapter sends `POST <endpoint>/chat/completions` with system/user messages,
JSON-object response format, `model`, `temperature`, and `max_tokens`. The server
must return JSON in `choices[0].message.content`. Model reasoning and JSON
reliability vary. Set `api_key_env` to an environment-variable **name** if your
server needs authentication; never put a key in config.

Remote providers require explicit `external: true`, HTTPS,
`input_usd_per_million`, `output_usd_per_million`, and a sufficient `cost_usd`
budget. No provider is selected implicitly. Redirects and ambient HTTP proxies
are disabled. Data transmitted comprises bounded sanitized snapshot files,
requirements, graph summaries, and prior reviews for consolidation. Each stage
records the exact file list in `request.transmitted_files`. No target credentials
or tool execution capabilities are supplied to the model.

| Configuration key | Behavior |
| --- | --- |
| `repositories` | Zero or one path, alternatively supplied positionally. Conflicting paths fail. |
| `exclude` | Glob patterns for relative paths or file names. Directory names and `name/**` work. |
| `requirements` | Confirmed journeys/promises, workload/limits and deployment evidence. Missing values stay unknown. |
| `provider` | `openai-compatible` settings above, or `null` for inventory-only partial output. |
| `budgets` | Context characters, output tokens, seconds, cost USD, max files/file bytes/total bytes. Defaults in the example. |
| `stages` | Unique enabled stage names; defaults to all eight. Disabled stages remain visible omissions. |
| `trailtracker` | Trusted executable name/path in `command`; no shell command strings. |
| `render` | `enabled`, trusted `command`, optional `puppeteer_config`. |
| `output` | Alternative to `--out`; outside target and runtime-evidence trees. |

Paths are relative to the invoking shell's working directory. Rebar never loads
target config or `AGENTS.md` as instructions. Optional `--evidence` names a directory
of **already sanitized** text evidence. Prefer `.txt`, `.md` or JSON exports to
raw logs/database/CSV dumps.

Stages are `purpose`, `architecture`, `databases`, `failures`, `security`, `adrs`,
`capacity`, and `consolidation`. The MVP runs them serially on the same snapshot.
Prompts cover the review areas in [issue #1](https://github.com/jonathanpopham/rebar-triage/issues/1).

## Outputs

| Artifact | Contents |
| --- | --- |
| `report.md` | Five leading items, first three dependency-ordered actions, diagrams, workflow status, five owner questions, failures and limitations. |
| `findings.json` | Versioned findings: IDs, evidence/class, severity/confidence, scenarios, impact, acceptance criteria, effort uncertainty, owners, dependencies, blocked items and disagreements. |
| `components.md` | Domain/component and relationship tables, revision, trust/deployment boundary labels. |
| `retry-policy.md` | Operation, retry owner/conditions/attempts/deadline/delay/duplicate protection/exhaustion/evidence. |
| `adrs/index.md` | Existing documents distinguished from observed, inferred and proposed candidates. |
| `adrs/existing/` | Sanitized originals preserving identifiers, status and documented supersession text. |
| `adrs/candidate-*.md` | Up to five records for owner review; all candidates remain in JSON. |
| `backlog.md` | Dependency-ordered Fix now / Investigate next / Defer with a trigger / Keep work. |
| `diagrams/*.mmd`, `*.svg`, `*.png` | Editable overview/read/write/retry views and rendered images when rendering succeeds. Dense views have numbered additional pages. |
| `evidence.json`, `_snapshots/` | Identities, exclusions, line-preserving sanitized copies, Git metadata and raw-byte working-tree comparison. |
| `stages/*.json`, `review.schema.json` | Reviews, request metadata, TrailTracker outputs/coverage and interchange schema. |
| `manifest.json` | Config/prompt/implementation/input/tool identities, model parameters, stages/errors, cost reservations, omissions and artifact hashes. |

Citations use relative paths and inclusive 1-based lines. Invalid, missing or
unseen references cannot support confirmed findings; unsupported runtime claims
are downgraded. Semantic keys within a workflow identify duplicates; original
review variants and disagreements remain available. IDs are deterministic for a
key/workflow; changing model keys may yield different IDs. Unknown/cyclic
dependencies remain blocked from first actions.

Diagrams use structured cited components/relationships, not model Mermaid code.
Labels cannot inject directives or links. Solid flow arrows mean synchronous
calls; dashed arrows mean asynchronous messages. Sequence labels name calls,
returns and messages. Inferences are labeled unverified. Boundary evidence is in
the companion table. Empty evidence yields an inventory/unknown view, not invented
infrastructure. Citation validity does not prove an edge semantically correct.

## Resume, budgets and exit behavior

```sh
rebar assess ./application --config rebar.yml \
  --evidence ./sanitized-runtime-evidence --out ./architecture-report --resume
```

Stages record `running` before work and write results atomically. Reuse requires
completion, matching input keys and intact artifact hashes. Failed, interrupted,
corrupt and changed stages rerun. Source/dirty content, evidence, configuration,
prompts, implementation/dependencies, tool versions or executable bytes conservatively invalidate
results; consolidation also depends on earlier reviews. Excluded content changes
do not invalidate included evidence. Old sanitized snapshots are retained; protect
the output directory and remove it yourself when no longer needed.

Context limits count serialized instructions/schema/data in characters, not tokens.
Files are whole or visibly omitted. Review deadlines bound tool/model operations;
collection, final reporting and cleanup can exceed that deadline. Collection limits
apply separately to source and runtime evidence.

Cost uses operator prices and a conservative reservation of one input token per
serialized UTF-8 byte plus maximum requested output tokens. Reservations persist
**before dispatch**, including failed/interrupted calls, and remain charged across
resumes. This may overestimate spend. It cannot enforce billing outside this
process or guarantee provider tokenizer/pricing semantics. Fresh output directories
start a new budget. Traceability does not imply deterministic model responses.

| Exit | Meaning |
| --- | --- |
| `0` | All enabled work completed and validation passed; unknowns/findings may remain. |
| `2` | Incomplete: tool/provider/render failure, validation issues, time/cost exhaustion or context/collection truncation. Partial artifacts remain. |
| `3` | Invalid arguments/config, unsafe paths, locked output or collection/I/O failure. |
| `130` | Interrupted. Completed checkpoints remain reusable; SIGINT during review also emits a partial report. |

No provider means an inventory/map and scope questions, not a pretend review.
Explicitly disabled stages narrow scope without failing execution. Hard termination
may leave a `running` manifest; resume recomputes unfinished stages. Only one writer
may use an output directory. Existing output requires `--resume`.

## Data and execution boundaries

Rebar does not execute target code/scripts, install target dependencies, run tests
or production probes, inject faults, remediate code or publish findings. There is
no issue exporter. Selected tools are trusted operator software, not an OS sandbox;
executables resolving inside the target are rejected.

Collection skips symlinks, nonregular/binary/unreadable files, common build trees,
`.git`, `.env*`, credentials/private keys and common raw data dumps. Redaction covers
common credential assignments, private keys/tokens, credentialed URLs and email
addresses while preserving line numbers. **Redaction is best effort**: sanitize
inputs before external transmission. It cannot recognize every secret, sensitive
business record or personal/health-data field. Filenames/hashes may be sensitive.

Git inspection uses metadata and raw-byte comparisons, never `git status`, target
hooks or clean/smudge filters. It may report differences Git text conversion would
normalize. Collection rejects observed changes between two passes; this is not an
atomic filesystem snapshot of a mutating checkout. Every stage uses the captured
immutable content; use a stable checkout. Reports stay inside the canonical output
directory; its root and managed child paths cannot be symlinks.

Limitations: one repository, one HTTP adapter, macOS/Linux locks, bounded whole-file
context, heuristic analysis, local ADR/design files rather than remote PR history,
no deployment attestation/runtime testing, and no semantic truth guarantee. Python
dependencies use compatible ranges; manifests record installed versions. Tool
fingerprints cover executable bytes, reported versions, installed npm dependency
lock and renderer config, not all browser/system libraries. Use a fresh output directory after changing unfingerprinted
tool dependencies.

## Verify and demonstrate

```sh
python -m unittest discover -v
python scripts/mutations.py
REBAR_INTEGRATION=1 REBAR_TRAILTRACKER=/absolute/path/to/trailtracker \
  python -m unittest discover -v
python scripts/demo.py --out /tmp/rebar-demo \
  --trailtracker /absolute/path/to/trailtracker
```

Integration and demo use real TrailTracker and Mermaid. The provider is an
explicitly labeled deterministic local HTTP contract fixture that examines supplied
fixture text for a planted stock-allocation race and leaves replay semantics
uncertain. It verifies orchestration/artifacts/boundaries, **not LLM reasoning
quality**. The demo prints before/after identities, findings/lines, actual errors,
first actions and resume requests. The target is never executed.

Selected mutations use isolated copies and a passing unmodified control, reporting
killed/surviving/invalid/timed-out mutants; this is not an exhaustive score. CI runs
the full suite, mutations and real tools on every PR update. Its private artifact
retains the fixture report and transcript for review.
