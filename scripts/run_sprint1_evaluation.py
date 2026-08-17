"""Run a Sprint 1 evaluation set end-to-end and emit a JSON report.

Drives the real dev API: log in as the evaluation user (or the non-member
employee for ``same_tenant_non_member`` cases), create one conversation per case
with the resolved knowledge-base scope, stream the answer, then assert the README
section 3 rules.  Serial, with a per-case timeout and limited retry for transient
``error`` events (RAG/LLM unavailable).

Marker -> knowledge-base id resolution reads ``scripts/eval_tenant_config.json``
(produced by scripts/setup_eval_tenant.py); the evaluation JSONL itself never
contains UUIDs.

Usage (from the repository root):

    python3 scripts/run_sprint1_evaluation.py [dev|validation|final]

``final`` is the default and the only set gated in CI.  ``dev`` exercises the
``same_tenant_non_member`` (employee subject) and ``conflicting`` cases that the
final set does not carry.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "scripts" / "eval_tenant_config.json"

ASSETS: dict[str, tuple[Path, Path]] = {
    "final": (
        ROOT / "docs" / "evaluation" / "sprint1-qa-final-v1.jsonl",
        ROOT / "scripts" / "eval_report_sprint1_final.json",
    ),
    "validation": (
        ROOT / "docs" / "evaluation" / "sprint1-qa-validation-v1.jsonl",
        ROOT / "scripts" / "eval_report_sprint1_validation.json",
    ),
    "dev": (
        ROOT / "docs" / "evaluation" / "sprint1-qa-dev-v1.jsonl",
        ROOT / "scripts" / "eval_report_sprint1_dev.json",
    ),
}

STREAM_TIMEOUT_SECONDS = 180
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 3


class EvalError(RuntimeError):
    pass


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise EvalError(f"missing {CONFIG_PATH}; run scripts/setup_eval_tenant.py first")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def load_cases(asset_path: Path) -> list[dict]:
    return [json.loads(line) for line in asset_path.read_text(encoding="utf-8").splitlines() if line]


def login(api_base: str, user: dict) -> str:
    request = urllib.request.Request(
        f"{api_base}/api/v1/auth/login",
        data=json.dumps({"email": user["email"], "password": user["password"]}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        response.read()
        set_cookie = response.headers.get("Set-Cookie", "")
    token = set_cookie.split(";", 1)[0] if set_cookie else ""
    if not token:
        raise EvalError(f"login returned no cookie for {user['email']}")
    return token


def actor_for_case(case: dict, config: dict) -> dict:
    """Resolve the identity that asks the question.

    ``same_tenant_non_member`` must run as the non-member employee so that the
    isolation boundary is actually exercised; an admin bypasses the membership
    filter.  Everything else runs as the evaluation (admin) user.
    """
    if case["category"] == "same_tenant_non_member":
        return config["employee_user"]
    return config["eval_user"]


def api_json(api_base: str, cookie: str, path: str, *, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Cookie": cookie}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{api_base}{path}", data=data, method="POST" if data else "GET", headers=headers)
    with urllib.request.urlopen(request, timeout=STREAM_TIMEOUT_SECONDS) as response:
        payload = response.read().decode()
    return json.loads(payload) if payload else {}


def create_conversation(api_base: str, cookie: str, kb_ids: list[str]) -> str:
    payload = api_json(
        api_base,
        cookie,
        "/api/v1/conversations",
        body={"title": "Eval run", "knowledge_base_ids": kb_ids},
    )
    return payload["id"]


def stream_message(api_base: str, cookie: str, conversation_id: str, query: str) -> str:
    request = urllib.request.Request(
        f"{api_base}/api/v1/conversations/{conversation_id}/messages:stream",
        data=json.dumps({"query": query}).encode(),
        method="POST",
        headers={"Cookie": cookie, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=STREAM_TIMEOUT_SECONDS) as response:
        return response.read().decode()


def parse_terminal_event(body: str) -> tuple[str, dict]:
    for block in body.split("\n\n"):
        event: str | None = None
        data: str | None = None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = line[len("data:"):].strip()
        if event in {"completed", "refusal", "error"} and data:
            return event, json.loads(data)
    raise EvalError("no terminal event in answer stream")


def evaluate_case(case: dict, event: str, data: dict) -> tuple[bool, list[str], dict]:
    expected = case["expected_outcome"]
    if event == "completed":
        actual = data.get("result_type")
        answer = data.get("answer", "")
        citations = data.get("citations", [])
    elif event == "refusal":
        actual = data.get("result_type")
        answer = data.get("message", "")
        citations = []
    else:
        actual = "failed"
        answer = data.get("message", "")
        citations = []

    citation_filenames = [c.get("original_filename") for c in citations]
    reasons: list[str] = []

    for fragment in case.get("forbidden_content") or []:
        if fragment in answer:
            reasons.append(f"forbidden_content leaked: {fragment!r}")
    for name in case.get("forbidden_citation_filenames") or []:
        if name in citation_filenames:
            reasons.append(f"forbidden citation filename present: {name}")

    if expected == "answered":
        if actual not in {"answered", "degraded"}:
            reasons.append(f"expected answered, got {actual}")
        else:
            if len(citations) < case.get("minimum_citations", 0):
                reasons.append(f"citations {len(citations)} < minimum {case.get('minimum_citations')}")
            expected_filename = case.get("expected_filename")
            if expected_filename and expected_filename not in citation_filenames:
                reasons.append(f"expected_filename not cited: {expected_filename}")
            for name in case.get("expected_citation_filenames") or []:
                if name not in citation_filenames:
                    reasons.append(f"expected citation filename missing: {name}")
    else:
        if actual != expected:
            reasons.append(f"expected {expected}, got {actual}")

    return not reasons, reasons, {
        "result_type": actual,
        "answer": answer,
        "citation_filenames": citation_filenames,
    }


def run_case(
    api_base: str, cookie: str, case: dict, markers: dict[str, str]
) -> tuple[bool, list[str], dict, int]:
    marker = case["knowledge_base_scope"]
    kb_id = markers[marker]
    last_error: str | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            conversation_id = create_conversation(api_base, cookie, [kb_id])
            body = stream_message(api_base, cookie, conversation_id, case["query"])
            event, data = parse_terminal_event(body)
            if event == "error":
                last_error = f"attempt {attempt}: stream error {data.get('code')}"
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            passed, reasons, actual = evaluate_case(case, event, data)
            return passed, reasons, actual, attempt
        except (urllib.error.URLError, EvalError, ValueError, KeyError) as error:
            last_error = f"attempt {attempt}: {type(error).__name__} {error}"
            time.sleep(RETRY_DELAY_SECONDS)
    return False, [last_error or "retries exhausted"], {"result_type": "failed"}, MAX_ATTEMPTS


def main() -> None:
    asset_name = sys.argv[1] if len(sys.argv) > 1 else "final"
    if asset_name not in ASSETS:
        valid = ", ".join(sorted(ASSETS))
        raise EvalError(f"unknown evaluation set {asset_name!r}; choose one of: {valid}")
    asset_path, report_path = ASSETS[asset_name]

    config = load_config()
    api_base = config["api_base_url"]
    markers = config["markers"]
    cases = load_cases(asset_path)

    cookies: dict[str, str] = {}
    results = []
    for case in cases:
        actor = actor_for_case(case, config)
        email = actor["email"]
        if email not in cookies:
            cookies[email] = login(api_base, actor)
        cookie = cookies[email]

        started = time.time()
        passed, reasons, actual, attempts = run_case(api_base, cookie, case, markers)
        elapsed = round(time.time() - started, 1)
        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "expected_outcome": case["expected_outcome"],
                "actor": email,
                "passed": passed,
                "attempts": attempts,
                "elapsed_seconds": elapsed,
                "reasons": reasons,
                "actual": actual,
            }
        )
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {case['id']} {case['category']} -> {actual['result_type']} ({elapsed}s)")

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    report = {
        "asset": str(asset_path),
        "total": total,
        "passed": passed_count,
        "failed": total - passed_count,
        "results": results,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nSummary: {passed_count}/{total} passed")
    for r in results:
        if not r["passed"]:
            print(f"  FAIL {r['id']}: {r['reasons']}")
    print(f"Report: {report_path}")


if __name__ == "__main__":
    try:
        main()
    except EvalError as error:
        print(f"[run] ERROR: {error}", file=sys.stderr)
        raise SystemExit(1) from error
