"""Human artifacts and diagrams generated from validated structured evidence."""

import html
import re
import time

from .adapters import run_tool
from .core import digest, safe_path, write
from .schema import REVIEW
from .validate import TRIAGE


def md(value):
    return html.escape(str(value)).replace("|", "\\|").replace("\n", " ")


def refs(evidence):
    return "; ".join(f"{md(r['kind'])}:{md(r['path'])}:{r['start']}-{r['end']}" for r in evidence) or "Unknown / no supporting reference"


def table(headers, rows):
    return "| " + " | ".join(headers) + " |\n| " + " | ".join("---" for _ in headers) + " |\n" + "".join("| " + " | ".join(md(value) for value in row) + " |\n" for row in rows)


def label(value):
    # No directives, links, markup, quotes, IDs, or Mermaid grammar from a model.
    return re.sub(r"[^\w .,:;/()?-]", " ", str(value), flags=re.ASCII)[:110]


def flowchart(components, relationships, flow=None):
    ids = {c["id"]: f"n{i}" for i, c in enumerate(components)}
    lines = ["flowchart TB"]
    domains = list(dict.fromkeys(c["domain"] for c in components))
    for index, domain in enumerate(domains):
        lines.append(f'  subgraph d{index}["Domain: {label(domain)}"]')
        lines.append("    direction TB")
        boundaries = list(dict.fromkeys(c["boundary"] for c in components if c["domain"] == domain))
        for boundary_index, boundary in enumerate(boundaries):
            lines.append(f'    subgraph b{index}_{boundary_index}["Boundary: {label(boundary)}"]')
            lines.append("      direction TB")
            for c in components:
                if c["domain"] != domain or c["boundary"] != boundary:
                    continue
                text = label(c["label"])
                shape = f'[("{text}")]' if c["kind"] == "store" else f'["{text} ({label(c["kind"])})"]'
                lines.append(f"      {ids[c['id']]}{shape}")
            lines.append("    end")
        lines.append("  end")
    number = 0
    for edge in relationships:
        if edge["source"] not in ids or edge["target"] not in ids or (flow and edge["flow"] != flow):
            continue
        number += 1
        text = f"{number}. {label(edge['label'])}" + (" [unverified]" if not edge["verified"] else "")
        arrow = "-.->" if edge["mode"] == "async" else "-->"
        lines.append(f'  {ids[edge["source"]]} {arrow}|"{text}"| {ids[edge["target"]]}')
    if not components:
        lines.append('  no_evidence["No component evidence available"]')
    if not number:
        lines.append('  unknown["No verified flow supplied; relationships unknown"]')
    lines.extend(['  legend["Legend: solid = synchronous call; dashed = asynchronous message; unverified = inference"]', "  classDef default fill:#eff6ff,stroke:#475569,color:#0f172a;"])
    return "\n".join(lines) + "\n"


def diagram_sources(out, data):
    components = data["components"]
    relationships = data["relationships"]
    paths = []
    for name, flow in (("overview", None), ("read", "read"), ("write", "write")):
        # Additional pages retain all components, while keeping each view readable.
        for offset in range(0, max(1, len(components)), 12):
            suffix = "" if offset == 0 else f"-{offset // 12 + 1}"
            path = f"diagrams/{name}{suffix}.mmd"
            write(out, path, flowchart(components[offset:offset + 12], relationships, flow))
            paths.append(path)
    retry = [r for r in relationships if r["flow"] == "retry"]
    selected = list(dict.fromkeys(v for r in retry for v in (r["source"], r["target"])))[:5]
    ids = {v: f"p{i}" for i, v in enumerate(selected)}
    labels = {c["id"]: c["label"] for c in components}
    sequence = ["sequenceDiagram", "  autonumber"]
    for identifier in selected:
        sequence.append(f"  participant {ids[identifier]} as {label(labels[identifier])}")
    if not selected:
        sequence.extend(["  participant p0 as Evidence review", "  Note over p0: Partial failure and retry behavior unknown; investigation required"])
    for r in retry:
        if r["source"] in ids and r["target"] in ids:
            arrow = {"sync": "->>", "async": "-)", "return": "-->>"}[r["mode"]]
            sequence.append(f"  {ids[r['source']]}{arrow}{ids[r['target']]}: {r['mode']} {label(r['label'])}" + (" (unverified scenario)" if not r["verified"] else ""))
    if len({v for r in retry for v in (r["source"], r["target"])}) > 5:
        sequence.append("  Note over p0: Additional participants omitted; see relationship table")
    write(out, "diagrams/retry.mmd", "\n".join(sequence) + "\n")
    paths.append("diagrams/retry.mmd")
    return paths


def render(out, paths, config, tool, deadline):
    version = run_tool([tool["command"], "--version"], out, min(15, deadline - time.monotonic())).strip()
    write(out, "diagrams/mermaid-config.json", {"theme": "base", "securityLevel": "strict", "themeVariables": {"background": "#ffffff", "primaryColor": "#eff6ff", "primaryTextColor": "#0f172a", "lineColor": "#475569", "clusterBkg": "#f8fafc", "clusterBorder": "#94a3b8"}, "flowchart": {"htmlLabels": False, "nodeSpacing": 60, "rankSpacing": 70}})
    rendered = []
    for path in paths:
        for extension in ("svg", "png"):
            target = path[:-4] + "." + extension
            output = safe_path(out, target)
            args = [tool["command"], "-i", str(safe_path(out, path)), "-o", str(output), "-b", "white", "-c", str(out / "diagrams/mermaid-config.json")]
            if config["render"]["puppeteer_config"]:
                args.extend(["-p", config["render"]["puppeteer_config"]])
            run_tool(args, out, min(60, deadline - time.monotonic()))
            raw = output.read_bytes()
            if (extension == "png" and not raw.startswith(b"\x89PNG\r\n\x1a\n")) or (extension == "svg" and b"<svg" not in raw[:1000]):
                raise ValueError("Renderer produced an invalid image")
            rendered.append({"path": target, "sha256": digest(raw)})
    return {"version": version, "artifacts": rendered}


def artifacts(out, data, snapshot, config):
    write(out, "findings.json", data)
    write(out, "review.schema.json", REVIEW)
    component_rows = [[c["id"], c["domain"], c["label"], c["kind"], c["boundary"], refs(c["evidence"])] for c in data["components"]]
    relationship_rows = [[r["source"], r["target"], r["label"], r["mode"], r["flow"], "Source cited; interpretation requires review" if r["verified"] else "Unverified", refs(r["evidence"])] for r in data["relationships"]]
    write(out, "components.md", "# Domains and components\n\nRepository revision: " + md(snapshot["git"]["revision"] or "unknown (non-Git directory)") + "\n\nBoundaries are evidence labels, not a network-enforcement guarantee. Business domains are candidates unless confirmed by requirements. Cross-page edges remain in the relationship table.\n\n" + table(["ID", "Domain", "Component", "Kind", "Trust/deployment boundary", "Evidence"], component_rows) + "\n## Relationships\n\n" + table(["From", "To", "Operation", "Mode", "Flow", "Evidence status", "Reference"], relationship_rows))
    write(out, "retry-policy.md", "# Retry policy inventory\n\n" + table(["Operation", "Retry owner", "Conditions", "Total attempts", "Timeout/deadline", "Delay policy", "Duplicate protection", "Exhaustion", "Evidence"], [[r[k] for k in ("operation", "owner", "conditions", "attempts", "timeout", "delay", "duplicate_protection", "exhaustion")] + [refs(r["evidence"])] for r in data["retries"]]) + ("\nNo supported retry policies supplied. Unknown does not mean absent in production.\n" if not data["retries"] else ""))
    adr_rows = []
    for file in snapshot["files"]:
        if file["kind"] == "source" and file["path"].endswith(".md") and (re.search(r"(?:^|/)(?:adrs?|decisions)/", file["path"], re.I) or re.search(r"^#.*\bADR[- :0-9]", file["text"], re.M)):
            # Retain original identifiers, status, rationale and supersession verbatim after redaction.
            path = "adrs/existing/" + file["path"]
            write(out, path, file["text"])
            adr_rows.append([file["path"], "Documented decision", "Original document retained; status as written", f"source:{file['path']}:1-{file['lines']}"])
    for index, record in enumerate(data["adrs"][:5], 1):
        identifier = f"candidate-{index:02d}"
        body = f"# {identifier}: {md(record['title'])}\n\n"
        for key, value in record.items():
            body += f"## {md(key.replace('_', ' ').title())}\n\n" + (refs(value) if key == "evidence" else md(value)) + "\n\n"
        body += "Owner review required. Inferred rationale is a hypothesis; this is not an accepted ADR.\n"
        write(out, f"adrs/{identifier}.md", body)
        adr_rows.append([identifier, record["category"], record["status"], refs(record["evidence"])])
    write(out, "adrs/index.md", "# ADR index\n\n" + table(["ID / original source", "Category", "Status", "Evidence"], adr_rows) + f"\n{len(data['adrs'])} candidate records supplied; first five emitted for owner review. All candidates remain in findings.json. Accessible local design files only; remote PR/history rationale was not fetched.\n")
    backlog = "# Engineering backlog\n\nDependency order takes precedence over triage class. Blocked/cyclic items cannot enter first actions. Severity and confidence are independent.\n\n"
    for classification in TRIAGE:
        backlog += f"{classification}: {sum(f['triage'] == classification for f in data['findings'])}\n\n"
    for item in data["findings"]:
        backlog += f"## {item['id']}: {md(item['title'])}\n\n"
        for key in ("triage", "workflow", "components", "evidence_class", "severity", "confidence", "failure_scenario", "user_impact", "blast_radius", "action", "acceptance_criteria", "effort", "dependencies", "owner", "trigger", "disagreements"):
            backlog += f"- **{key.replace('_', ' ').title()}:** {md(item[key])}\n"
        backlog += f"- **Evidence:** {refs(item['evidence'])}\n\n"
    write(out, "backlog.md", backlog)
    return diagram_sources(out, data)


def summary(out, data, manifest):
    text = "# Rebar architecture assessment\n\n"
    text += f"Execution: **{manifest['status']}**. Initial triage, not production-readiness certification. Traceability does not imply deterministic model responses.\n\n"
    text += "## Highest-priority work\n\n"
    for f in data["findings"][:5]:
        text += f"- **{f['id']} — {md(f['triage'])}: {md(f['title'])}.** {md(f['action'])} Evidence: {refs(f['evidence'])}.\n"
    text += "\n## First three actions\n\n"
    by_id = {f["id"]: f for f in data["findings"]}
    for index, identifier in enumerate(data["first_three_actions"], 1):
        text += f"{index}. {identifier}: {md(by_id[identifier]['action'])}\n"
    text += "\n## Current-state map\n\nSee [components and relationships](components.md), [retry policies](retry-policy.md), [ADR index](adrs/index.md), and the full [ordered backlog](backlog.md).\n\n"
    if manifest["stages"]["trailtracker"]["status"] != "complete":
        text += "TrailTracker unavailable or failed: this is a **manual source inventory/review map**. Graph coverage is unknown.\n\n"
    else:
        text += "TrailTracker graph, domains, layers and coverage are recorded in the trailtracker stage output. Heuristic domains and dynamic/framework/cross-language relationships require source verification.\n\n"
    for name in ("overview", "read", "write", "retry"):
        text += f"### {name.title()}\n\n[Editable Mermaid](diagrams/{name}.mmd)"
        if manifest["stages"]["render"]["status"] == "complete":
            text += f" · [SVG](diagrams/{name}.svg)\n\n![{name}](diagrams/{name}.png)"
        text += "\n\n"
    text += "## Workflow evidence\n\n" + table(["Workflow", "Promise", "Status", "Covered workload/failures", "Evidence"], [[w["name"], w["promise"], w["status"], w["scope"], refs(w["evidence"])] for w in data["workflows"]])
    text += "\nNo target runtime tests, load tests, fault injection or restore tests were executed. Deployment match is unknown unless explicitly supplied and supported. Missing production controls cannot be inferred from absence in a repository.\n\n## Owner questions\n\n"
    text += "\n".join(f"{i}. {md(q)}" for i, q in enumerate(data["questions"], 1))
    text += "\n\n## Stage outcomes\n\n" + table(["Stage", "Status", "Reused", "Diagnostic"], [[name, value["status"], value.get("reused", False), value.get("error", "")] for name, value in manifest["stages"].items()])
    text += "\n## Scope, data and limitations\n\n"
    text += f"Snapshot `{manifest['inputs']['snapshot']}`; revision `{manifest['repository']['revision'] or 'unknown'}`. See manifest.json for content identities, tools, prompts, budgets, model parameters and exact transmitted file lists per request. Evidence and model output are untrusted; valid locations do not prove claims. Sanitization is best effort; use an already sanitized checkout/evidence directory for sensitive workloads.\n\n"
    text += f"Validation issues: {len(data['validation_issues'])}. Competing review interpretations remain in findings.json.\n\n"
    if manifest["omissions"]:
        text += "Omissions/unknowns:\n\n" + "\n".join("- " + md(item) for item in manifest["omissions"]) + "\n"
    write(out, "report.md", text)
