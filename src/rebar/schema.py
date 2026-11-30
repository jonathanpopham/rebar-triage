"""Version 1 review interchange schema; also exported with each report."""


def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def array(items):
    return {"type": "array", "items": items, "maxItems": 200}


def enum(*values):
    return {"enum": list(values)}


TEXT = {"type": "string", "minLength": 1, "maxLength": 10000}
IDENTIFIER = {"type": "string", "pattern": "^[a-zA-Z][a-zA-Z0-9_-]{0,79}$"}
REFERENCE = obj({"kind": enum("source", "runtime"), "path": TEXT, "start": {"type": "integer"}, "end": {"type": "integer"}})
EVIDENCE = array(REFERENCE)
FINDING = obj({
    "key": IDENTIFIER, "title": TEXT, "workflow": TEXT, "components": array(TEXT),
    "evidence": EVIDENCE,
    "evidence_class": enum("Confirmed from code/configuration", "Observed at runtime", "Hypothesis", "Unknown"),
    "severity": enum("critical", "high", "medium", "low"),
    "failure_scenario": TEXT, "user_impact": TEXT, "blast_radius": TEXT,
    "confidence": enum("high", "medium", "low"),
    "triage": enum("Fix now", "Investigate next", "Defer with a trigger", "Keep"),
    "action": TEXT, "acceptance_criteria": {**array(TEXT), "minItems": 1},
    "effort": obj({"estimate": TEXT, "uncertainty": TEXT}), "dependencies": array(TEXT), "owner": TEXT,
    "trigger": {"type": "string", "maxLength": 10000},
})
COMPONENT = obj({"id": IDENTIFIER, "label": TEXT, "kind": enum("client", "service", "module", "store", "queue", "worker", "external"), "domain": TEXT, "boundary": TEXT, "evidence": EVIDENCE})
RELATIONSHIP = obj({"source": IDENTIFIER, "target": IDENTIFIER, "label": TEXT, "mode": enum("sync", "async", "return"), "flow": enum("read", "write", "retry", "overview"), "verified": {"type": "boolean"}, "evidence": EVIDENCE})
RETRY = obj({**{key: TEXT for key in ("operation", "owner", "conditions", "attempts", "timeout", "delay", "duplicate_protection", "exhaustion")}, "evidence": EVIDENCE})
ADR = obj({"title": TEXT, "category": enum("Observed implementation choice", "Reconstructed or inferred decision", "Newly proposed change"), "components": array(TEXT), **{key: TEXT for key in ("context", "decision", "rationale", "alternatives", "consequences", "status")}, "evidence": EVIDENCE, "questions": array(TEXT)})
WORKFLOW = obj({"name": TEXT, "promise": TEXT, "status": enum("Verified for the tested scope", "Implemented but unverified", "Known gap"), "scope": TEXT, "evidence": EVIDENCE})
REVIEW = {"$schema": "https://json-schema.org/draft/2020-12/schema", **obj({"findings": array(FINDING), "components": array(COMPONENT), "relationships": array(RELATIONSHIP), "retries": array(RETRY), "adrs": array(ADR), "workflows": array(WORKFLOW), "questions": array(TEXT)})}
