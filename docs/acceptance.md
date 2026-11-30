# MVP acceptance evidence

The governing requirements are [issue #1](https://github.com/jonathanpopham/rebar-triage/issues/1).
Revision-specific commands, results, failures and demo transcripts are recorded
on [PR #2](https://github.com/jonathanpopham/rebar-triage/pull/2).

| Requirement | Implementation and executable evidence |
| --- | --- |
| One command and documented artifacts | `rebar assess`; `test_artifacts_source_finding_ambiguity_and_adr_separation`; `scripts/demo.py`. |
| Actionable planted defect | Fixture stock read/overwrite in `api.py:6-10`; Fix now finding with atomic-update action and concurrency acceptance criterion. |
| Ambiguity remains investigation | Lost-response replay remains Unknown / Investigate next. Workload/deployment unknowns are explicit. |
| Invalid citations rejected/flagged | Traversal, impossible lines, false runtime claims and files not transmitted to a stage are covered in boundary tests. |
| Actual components and successful diagrams | Real TrailTracker/Mermaid integration checks overview/read/write/retry SVG/PNG and names; source includes domain/boundary labels. |
| Existing vs candidate ADRs | `ADR-0001` source retained under `adrs/existing`; proposed atomic-allocation record labeled candidate. |
| Four triage classes | Contract fixture includes Fix now, Investigate next, Defer with explicit multi-host trigger, and Keep for bound SQL parameters. |
| Acceptance criteria and first three actions | Schema requires criteria/uncertainty/owners; topological ordering tests cover dependencies, missing prerequisites and cycles. |
| Interrupted runs resume | Actual SIGINT during HTTP review saves partial report, exits 130 and reuses purpose on resume. |
| Changed inputs invalidate reuse | Source, evidence, requirements/config, tool path and reported version tests; prompt/schema/implementation identities are in every key. Corrupt stage output is recomputed. |
| Honest failure/partial results | Missing TrailTracker, missing/failing provider, malformed response, missing renderer, context/time/cost limits; stale refresh output is removed. |
| Target unchanged and unexecuted | Before/after hashes; execution-marker code, source symlink, Git fsmonitor and Git clean-filter fixtures; no installs or target test invocation. |
| Installation/config/boundaries/limitations/exits | README, example config, implementation decisions; exit codes 0/2/3/130. |

Further controls: failed request cost reservations survive resume; external provider
opt-in is mandatory; output symlinks are rejected; review variants preserve
disagreements; source snapshots are bounded and redacted; graph hotspots guide
context selection. Seven selected mutation checks independently exercise citation
ranges, snapshot reuse, redaction, remote opt-in, cost accounting, unseen evidence
and dependency handling in isolated copies.

These checks do not establish model reasoning quality, production behavior,
performance, deployment identity, complete secret removal, or exhaustive mutation
coverage. The deterministic HTTP provider is a protocol fixture, explicitly labeled
in the demo and documentation. Existing runtime/design evidence is reported as
supplied; absent evidence is not fabricated. No automatic remediation, publication,
production testing or issue export is implemented.

Reproduction (after installing the package, TrailTracker and `npm ci` renderer):

```sh
python -m unittest discover -v
python scripts/mutations.py
REBAR_INTEGRATION=1 REBAR_TRAILTRACKER=/absolute/path/to/trailtracker \
  python -m unittest discover -v
python scripts/demo.py --out /tmp/rebar-demo \
  --trailtracker /absolute/path/to/trailtracker
python -m compileall -q src tests scripts
git diff --check
```

The Beads task records completed implementation and verification. GitHub issue #1
closes when PR #2 merges; the owner has authorized that merge.
