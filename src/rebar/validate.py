"""Validate evidence and preserve competing interpretations during consolidation."""

import copy
from pathlib import PurePosixPath

from jsonschema import Draft202012Validator

from .core import RebarError, digest
from .schema import REVIEW

TRIAGE = ("Fix now", "Investigate next", "Defer with a trigger", "Keep")
SEVERITY = ("critical", "high", "medium", "low")


def validate_review(review):
    errors = list(Draft202012Validator(REVIEW).iter_errors(review))
    if errors:
        # Never echo arbitrary completion content in diagnostics.
        error = errors[0]
        raise RebarError(f"Review schema violation at {'/'.join(map(str, error.absolute_path)) or '<root>'}: {error.validator}")


def valid_reference(ref, files):
    path = PurePosixPath(ref["path"])
    file = files.get((ref["kind"], ref["path"]))
    return (not path.is_absolute() and ".." not in path.parts and "\\" not in ref["path"] and file is not None
            and 1 <= ref["start"] <= ref["end"] <= file["lines"])


def unknown(key, title, action, acceptance):
    return {"key": key, "title": title, "workflow": "Assessment scope", "components": [], "evidence": [],
            "evidence_class": "Unknown", "severity": "medium", "failure_scenario": "Required operating behavior is not established by supplied evidence.",
            "user_impact": "Triage priorities cannot be judged against a confirmed operating envelope.", "blast_radius": "Assessment scope",
            "confidence": "low", "triage": "Investigate next", "action": action, "acceptance_criteria": [acceptance],
            "effort": {"estimate": "Owner discussion", "uncertainty": "Evidence availability unknown"}, "dependencies": [], "owner": "unassigned", "trigger": ""}


def consolidate(reviews, snapshot, config, transmitted=None):
    files = {(f["kind"], f["path"]): f for f in snapshot["files"]}
    issues, findings, components, relationships, retries, adrs, workflows, questions = [], {}, {}, [], [], [], [], []

    def check_refs(item, label, require=False):
        refs = item["evidence"]
        invalid = [r for r in refs if not valid_reference(r, files)]
        if invalid or (require and not refs):
            issues.append({"item": label, "problem": "Invalid or missing evidence reference", "references": invalid})
        item["evidence"] = [r for r in refs if valid_reference(r, files)]
        return not invalid and (bool(refs) or not require)

    combined = copy.deepcopy(reviews)
    scope = {key: [] for key in REVIEW["properties"]}
    if not config["requirements"].get("workload"):
        scope["findings"].append(unknown("operating-envelope", "Confirm the intended workload and operating limits",
            "Obtain pilot and peak traffic, concurrency, largest payload/history/job, tenant skew, freshness, tail latency, completion, availability, downtime/data loss and growth expectations.",
            "Owner records measured or confirmed requirements, marking assumptions separately."))
    if not config["requirements"].get("deployment"):
        scope["findings"].append(unknown("deployment-match", "Match reviewed source to the deployment",
            "Obtain a sanitized deployment version/configuration inventory and compare it with the recorded revision.",
            "Record the deployed revision and material configuration differences, or retain the mismatch as unknown."))
    combined["scope"] = scope
    for stage, review in combined.items():
        visible = None if transmitted is None or stage == "scope" else {(f["kind"], f["path"]) for f in transmitted.get(stage, [])}
        # A syntactically valid citation is unsupported if the stage never saw that file.
        if visible is not None:
            for category in ("findings", "components", "relationships", "retries", "adrs", "workflows"):
                for item in review[category]:
                    unseen = [r for r in item["evidence"] if (r["kind"], r["path"]) not in visible]
                    if unseen:
                        issues.append({"item": item.get("key", item.get("id", category)), "problem": "Cited evidence was not transmitted to this stage", "references": unseen})
                        item["evidence"] = [r for r in item["evidence"] if (r["kind"], r["path"]) in visible]
        for original in review["findings"]:
            item = copy.deepcopy(original)
            supported = check_refs(item, item["key"], item["evidence_class"] in ("Confirmed from code/configuration", "Observed at runtime"))
            if item["evidence_class"] == "Observed at runtime" and not any(r["kind"] == "runtime" for r in item["evidence"]):
                supported = False
                issues.append({"item": item["key"], "problem": "Runtime claim lacks runtime evidence"})
            if not supported:
                item.update(evidence_class="Unknown", confidence="low", triage="Investigate next")
            if item["triage"] in ("Fix now", "Keep") and item["evidence_class"] in ("Unknown", "Hypothesis"):
                issues.append({"item": item["key"], "problem": "Uncertain finding cannot justify Fix now or Keep"})
                item["triage"] = "Investigate next"
            if item["triage"] == "Defer with a trigger" and not item["trigger"].strip():
                issues.append({"item": item["key"], "problem": "Deferral requires an explicit trigger"})
                item["triage"] = "Investigate next"
            identity = digest([item["key"], item["workflow"].casefold()])[:12]
            item["id"] = "RB-" + identity
            review_record = {"stage": stage, **copy.deepcopy(original)}
            if identity not in findings:
                item.update(reviews=[review_record], disagreements=[])
                findings[identity] = item
            else:
                existing = findings[identity]
                existing["reviews"].append(review_record)
                for key in ("triage", "confidence", "evidence_class", "severity", "action", "failure_scenario", "owner", "effort", "trigger"):
                    if existing[key] != item[key]:
                        existing["disagreements"].append({"stage": stage, "field": key, "value": item[key]})
                for key in ("evidence", "dependencies", "acceptance_criteria", "components"):
                    for value in item[key]:
                        if value not in existing[key]:
                            existing[key].append(value)
        for item in review["components"]:
            if check_refs(item, item["id"], True):
                if item["id"] in components and components[item["id"]] != item:
                    issues.append({"item": item["id"], "problem": "Component descriptions disagree; first retained", "alternative": item})
                else:
                    components[item["id"]] = item
        for item in review["relationships"]:
            if not check_refs(item, item["label"], True):
                item["verified"] = False
            relationships.append(item)
        for category, destination in (("retries", retries), ("adrs", adrs), ("workflows", workflows)):
            for item in review[category]:
                supported = check_refs(item, item.get("title", item.get("name", item.get("operation"))), True)
                if category == "workflows" and item["status"] == "Verified for the tested scope" and (not supported or not any(r["kind"] == "runtime" for r in item["evidence"])):
                    issues.append({"item": item["name"], "problem": "Verified workflow requires supplied runtime/test evidence"})
                    item["status"] = "Implemented but unverified"
                if not supported:
                    item["validation"] = "Unsupported: invalid or missing evidence"
                destination.append(item)
        questions.extend(review["questions"])
    relationships = [r for r in relationships if r["source"] in components and r["target"] in components]
    # A manual map identifies actual files, without claiming business-domain membership.
    if not components:
        for index, file in enumerate(f for f in snapshot["files"] if f["kind"] == "source"):
            if index >= 12:
                break
            if file["lines"]:
                identifier = f"file{index}"
                components[identifier] = {"id": identifier, "label": file["path"], "kind": "module", "domain": "Unclassified source inventory", "boundary": "Unknown", "evidence": [{"kind": "source", "path": file["path"], "start": 1, "end": file["lines"]}]}
    ordered, blocked = order_findings(list(findings.values()), issues)
    defaults = ["What are the three critical journeys and their durable-success promises?", "What pilot and peak workload, tenant skew and operating limits must be supported?", "Does this revision and configuration match the deployed environment?", "What sanitized concurrency, failure, restore and representative-load results exist?", "Who owns unresolved risks and what downtime/data-loss limits are acceptable?"]
    questions = list(dict.fromkeys(questions + defaults))[:5]
    return {"schema": "rebar.findings/v1", "findings": ordered, "first_three_actions": [f["id"] for f in ordered if f["id"] not in blocked and f["triage"] in ("Fix now", "Investigate next")][:3],
            "blocked_findings": sorted(blocked), "validation_issues": issues, "components": list(components.values()), "relationships": relationships,
            "retries": retries, "adrs": adrs, "workflows": workflows, "questions": questions}


def order_findings(findings, issues):
    by_key = {}
    for item in findings:
        by_key.setdefault(item["key"], []).append(item["id"])
    pending = {f["id"]: f for f in findings}
    blocked = set()
    for item in findings:
        dependencies = []
        for key in item["dependencies"]:
            matches = by_key.get(key, [key] if key in pending else [])
            if len(matches) != 1:
                issues.append({"item": item["id"], "problem": "Missing or ambiguous dependency", "dependency": key})
                blocked.add(item["id"])
            else:
                dependencies.append(matches[0])
        item["dependencies"] = dependencies
    ordered = []
    while pending:
        ready = [f for f in pending.values() if not any(d in pending for d in f["dependencies"]) and f["id"] not in blocked]
        if not ready:
            blocked.update(pending)
            issues.append({"problem": "Cyclic or blocked dependencies; excluded from first actions", "findings": sorted(pending)})
            ordered.extend(sorted(pending.values(), key=lambda f: f["id"]))
            break
        ready.sort(key=lambda f: (TRIAGE.index(f["triage"]), SEVERITY.index(f["severity"]), f["id"]))
        item = ready[0]
        ordered.append(item)
        del pending[item["id"]]
    return ordered, blocked
