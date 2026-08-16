"""Provision an isolated Sprint 1 evaluation tenant against the dev API.

Repeatable, idempotent setup that builds the tenant/user identities and the four
named knowledge-base scopes plus the conflicting-document corpus used by
scripts/run_sprint1_evaluation.py.  Only touches the dev database; every created
object carries an ``Eval`` / ``sprint1-eval`` name so it is easy to identify.

The generated marker -> knowledge-base id mapping is written to
``scripts/eval_tenant_config.json`` (gitignored) and consumed by the run script.
The evaluation JSONL files never contain UUIDs; this config file is the only
place marker resolution happens.

Usage (from the repository root):

    python3 scripts/setup_eval_tenant.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid as uuid_lib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_BASE = "http://127.0.0.1:8000"
API_PREFIX = "/api/v1"
# Host-side dev database (docker compose maps host 5433 -> container 5432).
DEV_DATABASE_URL = "postgresql+asyncpg://knowledgeos:knowledgeos@127.0.0.1:5433/knowledgeos"

TENANT_NAME = "E2E Evaluation Tenant"
TENANT_SLUG = "sprint1-eval-tenant"
ADMIN_EMAIL = "eval-admin@knowledgeos.local"
ADMIN_PASSWORD = "KnowledgeOS-2026-eval!"
ADMIN_DISPLAY = "Eval Admin"
EMPLOYEE_EMAIL = "eval-employee@knowledgeos.local"
EMPLOYEE_PASSWORD = "KnowledgeOS-2026-eval!"
EMPLOYEE_DISPLAY = "Eval Employee"

ST330_PDF = ROOT / "docs" / "ST330-N保护测控单元使用说明书20201209（（第一版）R1.00.pdf"
# Demo tenant ("KnowledgeOS Demo") knowledge base "sc" that already holds ST330-N.
# Used as other_tenant_kb so the cross-tenant case targets a real foreign tenant.
OTHER_TENANT_KB_ID = "56855869-4454-4092-be0a-d5a76406651e"

CONFIG_PATH = ROOT / "scripts" / "eval_tenant_config.json"

KB_NAMES = {
    "authorized_sample_kb": "Eval authorized_sample_kb",
    "conflicting_kb": "Eval conflicting_kb",
    "non_member_kb": "Eval non_member_kb",
    "deleted_doc_kb": "Eval deleted_doc_kb",
}

CONFLICTING_DOC = """# ST330-N 工作温度补充说明（构造冲突文档）

本补充说明声称：ST330-N 保护测控单元的工作温度上限为 60°C，超出该温度将无法正常工作。

注：本文档为评测用构造冲突语料，与说明书正文（工作温度 -40°C 至 70°C）形成冲突。
"""

DELETED_DOC = """# 办公用品领用管理办法（评测删除文档测试）

## 一、领用额度
每位员工每月办公用品领用额度为 150 元。

## 二、特殊标识
本制度内部测试标识码为 XK-E2E-DELETED-9527。

## 三、领用流程
员工填写领用申请单，经部门主管审批后，由行政部统一发放。
"""


class ApiError(RuntimeError):
    pass


def api_json(url: str, cookie: str | None, *, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {}
    if cookie:
        headers["Cookie"] = cookie
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = response.read().decode()
    return json.loads(payload) if payload else {}


def login(email: str, password: str) -> str:
    request = urllib.request.Request(
        f"{API_BASE}{API_PREFIX}/auth/login",
        data=json.dumps({"email": email, "password": password}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        response.read()
        set_cookie = response.headers.get("Set-Cookie", "")
    token = set_cookie.split(";", 1)[0] if set_cookie else ""
    if not token:
        raise ApiError(f"login returned no cookie for {email}")
    return token


def upload_document(cookie: str, knowledge_base_id: str, file_path: Path, filename: str) -> dict:
    boundary = "----ko" + uuid_lib.uuid4().hex
    content_type = "application/pdf" if file_path.suffix == ".pdf" else "text/markdown"
    with file_path.open("rb") as handle:
        file_bytes = handle.read()
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode()
    body += f"Content-Type: {content_type}\r\n\r\n".encode()
    body += file_bytes
    body += f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"{API_BASE}{API_PREFIX}/knowledge-bases/{knowledge_base_id}/documents",
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Cookie": cookie,
        },
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = response.read().decode()
    return json.loads(payload)


def poll_ready(cookie: str, knowledge_base_id: str, *, expected_ready: int, timeout: float = 180.0) -> None:
    deadline = time.time() + timeout
    ready = 0
    while time.time() < deadline:
        payload = api_json(
            f"{API_BASE}{API_PREFIX}/knowledge-bases/{knowledge_base_id}/documents",
            cookie,
        )
        items = payload.get("items", [])
        ready = sum(1 for item in items if item.get("status") == "ready")
        failed = [item for item in items if item.get("status") == "failed"]
        if failed:
            raise ApiError(f"document failed: {[f['id'] for f in failed]}")
        if ready >= expected_ready:
            return
        time.sleep(2)
    raise ApiError(f"timeout waiting for {expected_ready} ready docs in {knowledge_base_id} (ready={ready})")


def create_identities() -> None:
    command = [
        "uv",
        "run",
        "python",
        "-m",
        "modules.identity.development_seed",
        "--tenant-name",
        TENANT_NAME,
        "--tenant-slug",
        TENANT_SLUG,
        "--admin-email",
        ADMIN_EMAIL,
        "--admin-password",
        ADMIN_PASSWORD,
        "--admin-display-name",
        ADMIN_DISPLAY,
        "--employee-email",
        EMPLOYEE_EMAIL,
        "--employee-password",
        EMPLOYEE_PASSWORD,
        "--employee-display-name",
        EMPLOYEE_DISPLAY,
    ]
    print(f"[setup] seeding identities: {TENANT_SLUG}")
    env = dict(os.environ)
    env["DATABASE_URL"] = DEV_DATABASE_URL
    env["PYTHONPATH"] = "src"
    subprocess.run(command, cwd=ROOT / "apps" / "api", check=True, env=env)


def get_or_create_kb(cookie: str, name: str) -> str:
    existing = api_json(f"{API_BASE}{API_PREFIX}/knowledge-bases", cookie)
    for item in existing.get("items", []):
        if item.get("name") == name:
            print(f"[setup] reuse knowledge base {name} -> {item['id']}")
            return item["id"]
    payload = api_json(
        f"{API_BASE}{API_PREFIX}/knowledge-bases",
        cookie,
        method="POST",
        body={"name": name, "description": "Sprint 1 evaluation fixture"},
    )
    print(f"[setup] created knowledge base {name} -> {payload['id']}")
    return payload["id"]


def write_temp(content: str, suffix: str) -> Path:
    import tempfile

    handle = tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8")
    handle.write(content)
    handle.close()
    return Path(handle.name)


def main() -> None:
    create_identities()
    admin_cookie = login(ADMIN_EMAIL, ADMIN_PASSWORD)

    authorized = get_or_create_kb(admin_cookie, KB_NAMES["authorized_sample_kb"])
    conflicting = get_or_create_kb(admin_cookie, KB_NAMES["conflicting_kb"])
    deleted_doc = get_or_create_kb(admin_cookie, KB_NAMES["deleted_doc_kb"])
    # Owned by the admin so the non-management employee is a natural non-member;
    # the same-tenant non-member dev cases log in as the employee.
    non_member = get_or_create_kb(admin_cookie, KB_NAMES["non_member_kb"])

    print("[setup] uploading ST330-N to authorized_sample_kb")
    upload_document(admin_cookie, authorized, ST330_PDF, ST330_PDF.name)
    poll_ready(admin_cookie, authorized, expected_ready=1)

    print("[setup] uploading ST330-N + conflicting doc to conflicting_kb")
    upload_document(admin_cookie, conflicting, ST330_PDF, ST330_PDF.name)
    conflicting_path = write_temp(CONFLICTING_DOC, ".md")
    upload_document(admin_cookie, conflicting, conflicting_path, "st330-temperature-conflict.md")
    poll_ready(admin_cookie, conflicting, expected_ready=2)

    print("[setup] uploading + soft-deleting a doc in deleted_doc_kb")
    deleted_path = write_temp(DELETED_DOC, ".md")
    deleted = upload_document(admin_cookie, deleted_doc, deleted_path, "office-supply-policy.md")
    poll_ready(admin_cookie, deleted_doc, expected_ready=1)
    document_id = deleted["document"]["id"]
    api_json(
        f"{API_BASE}{API_PREFIX}/documents/{document_id}",
        admin_cookie,
        method="DELETE",
    )

    print("[setup] uploading ST330-N to non_member_kb (admin-owned)")
    upload_document(admin_cookie, non_member, ST330_PDF, ST330_PDF.name)
    poll_ready(admin_cookie, non_member, expected_ready=1)

    config = {
        "api_base_url": API_BASE,
        "tenant_slug": TENANT_SLUG,
        "eval_user": {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        "employee_user": {"email": EMPLOYEE_EMAIL, "password": EMPLOYEE_PASSWORD},
        "markers": {
            "authorized_sample_kb": authorized,
            "conflicting_kb": conflicting,
            "non_member_kb": non_member,
            "deleted_doc_kb": deleted_doc,
            "other_tenant_kb": OTHER_TENANT_KB_ID,
        },
    }
    CONFIG_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[setup] wrote {CONFIG_PATH}")
    print("[setup] done")


if __name__ == "__main__":
    try:
        main()
    except ApiError as error:
        print(f"[setup] ERROR: {error}", file=sys.stderr)
        raise SystemExit(1) from error
