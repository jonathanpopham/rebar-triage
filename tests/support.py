"""Deterministic HTTP contract fixture; not evidence of model reasoning quality."""

import copy
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def reference(path="api.py", start=6, end=10):
    return {"kind": "source", "path": path, "start": start, "end": end}


def finding(title="Concurrent reservations overwrite stock", triage="Fix now"):
    return {
        "key": "lost-update", "title": title, "workflow": "Reserve stock",
        "components": ["api", "inventory"], "evidence": [reference()],
        "evidence_class": "Confirmed from code/configuration", "severity": "high",
        "failure_scenario": "Two reservations read the same stock before either writes; the later write loses an allocation.",
        "user_impact": "Accepted reservations can oversell inventory.", "blast_radius": "Concurrent reservations for one product",
        "confidence": "high", "triage": triage,
        "action": "Use a conditional atomic decrement and check the affected row count.",
        "acceptance_criteria": ["Two concurrent reservations for the last unit produce exactly one acceptance."],
        "effort": {"estimate": "1 day", "uncertainty": "Transaction integration and concurrency test setup unknown."},
        "dependencies": [], "owner": "unassigned", "trigger": "",
    }


def response_for(request):
    stage = request["stage"]
    result = {key: [] for key in ("findings", "components", "relationships", "retries", "adrs", "workflows", "questions")}
    if stage == "databases":
        # Match the actual supplied evidence, not a hidden expected fixture name.
        source = next((f["text"] for f in request["files"] if f["path"] == "api.py"), "")
        if "stock - quantity" in source and "SELECT stock" in source:
            result["findings"] = [finding()]
    if stage == "architecture":
        result["components"] = [
            {"id": "api", "label": "Inventory API", "kind": "service", "domain": "Inventory", "boundary": "Application host; trust boundary unknown", "evidence": [reference()]},
            {"id": "inventory", "label": "SQLite inventory", "kind": "store", "domain": "Inventory", "boundary": "Application host", "evidence": [reference("schema.sql", 1, 1)]},
        ]
        result["relationships"] = [
            {"source": "api", "target": "inventory", "label": "Read stock", "mode": "sync", "flow": "read", "verified": True, "evidence": [reference(start=15, end=17)]},
            {"source": "api", "target": "inventory", "label": "Write allocation", "mode": "sync", "flow": "write", "verified": True, "evidence": [reference()]},
            {"source": "api", "target": "inventory", "label": "Response lost: replay semantics unknown", "mode": "sync", "flow": "retry", "verified": False, "evidence": [reference()]},
        ]
    if stage == "failures":
        item = finding("Reservation replay semantics are unknown", "Investigate next")
        item.update(key="replay", evidence_class="Unknown", confidence="low", action="Simulate a lost response in an isolated test and inspect duplicate allocation.", failure_scenario="An allocation commits, the caller loses the response, and a retry may allocate again.", acceptance_criteria=["Record whether replay after a lost response allocates twice; confirm the required behavior with the owner."])
        result["findings"] = [item]
        result["retries"] = [{"operation": "Reserve stock", "owner": "unknown", "conditions": "unknown", "attempts": "unknown", "timeout": "unknown", "delay": "unknown", "duplicate_protection": "unknown", "exhaustion": "unknown", "evidence": [reference()]}]
    if stage == "adrs":
        result["adrs"] = [{"title": "Make stock allocation atomic", "category": "Newly proposed change", "components": ["api", "inventory"], "context": "Accepted reservations must not oversell.", "decision": "Consider conditional atomic updates.", "rationale": "Hypothesis: prevents lost allocations.", "alternatives": "unknown", "consequences": "Requires concurrency validation.", "status": "Candidate for owner review", "evidence": [reference()], "questions": ["What concurrency must the pilot support?"]}]
    if stage == "purpose":
        result["workflows"] = [{"name": "Reserve stock", "promise": "Durably allocate without overselling", "status": "Known gap", "scope": "Code inspection only; no target runtime execution", "evidence": [reference()]}]
    if stage == "security":
        item = finding("Preserve bound SQL parameters", "Keep")
        item.update(key="bound-parameters", severity="low", action="Keep parameter binding when changing the stock update.", failure_scenario="Replacing bound parameters with interpolation could turn product input into SQL.", user_impact="Inventory queries must not interpret user identifiers as SQL.", acceptance_criteria=["A product identifier containing SQL punctuation is treated only as data."])
        result["findings"] = [item]
    if stage == "capacity":
        item = finding("Revisit single-host storage when deployment requirements change", "Defer with a trigger")
        item.update(key="storage-growth", severity="low", evidence_class="Hypothesis", confidence="low", evidence=[reference("docs/adr/0001-sqlite.md", 1, 6)], trigger="A confirmed requirement for multiple application hosts or independent datastore failover.", action="At that trigger, measure the workload and compare storage options against the new recovery requirements.", failure_scenario="A future multi-host deployment may not share the authoritative local SQLite file.", acceptance_criteria=["Before adding hosts, document the supported storage topology and validate consistency and recovery against confirmed requirements."])
        result["findings"] = [item]
    return result


@contextmanager
def provider(transform=None, fail=False):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            request = json.loads(body["messages"][1]["content"])
            requests.append(request)
            if fail:
                self.send_error(503, "Fixture provider unavailable")
                return
            result = response_for(request)
            if transform:
                result = transform(copy.deepcopy(result), request)
            data = json.dumps({"choices": [{"message": {"content": json.dumps(result)}}], "usage": {"prompt_tokens": 100, "completion_tokens": 100}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
