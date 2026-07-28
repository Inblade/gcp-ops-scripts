#!/usr/bin/env python3
"""Audit project-level IAM bindings for overprivileged grants.

Flags members holding primitive roles (``roles/owner``, ``roles/editor``) and
any extra roles supplied via ``--flag-role``. Highlights particularly risky
combinations: user accounts with owner, service accounts with editor, and
``allUsers`` / ``allAuthenticatedUsers`` in any flagged role.

Reads the policy via ``gcloud projects get-iam-policy`` so the only local
dependency is an authenticated gcloud CLI.

Usage:
    python scripts/iam_audit.py --project my-project
    python scripts/iam_audit.py --project my-project --flag-role roles/iam.securityAdmin
    python scripts/iam_audit.py --project my-project --json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass

DEFAULT_FLAGGED_ROLES: tuple[str, ...] = ("roles/owner", "roles/editor")
PUBLIC_MEMBERS: frozenset[str] = frozenset({"allUsers", "allAuthenticatedUsers"})


@dataclass(frozen=True)
class Finding:
    """A single overprivileged binding."""

    project: str
    role: str
    member: str
    member_type: str
    severity: str
    note: str


def run_gcloud(args: list[str]) -> str:
    """Run a gcloud command and return stdout, exiting with a clear error on failure."""
    cmd = ["gcloud", *args, "--format=json"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    except FileNotFoundError:
        sys.exit("error: gcloud CLI not found on PATH")
    except subprocess.CalledProcessError as exc:
        sys.exit(f"error: {' '.join(cmd)} failed:\n{exc.stderr.strip()}")
    return result.stdout


def fetch_iam_policy(project: str) -> dict[str, object]:
    """Fetch the project-level IAM policy as a dict."""
    raw = run_gcloud(["projects", "get-iam-policy", project])
    policy: dict[str, object] = json.loads(raw)
    return policy


def classify_member(member: str) -> str:
    """Return the member kind: user, serviceAccount, group, domain, public or other."""
    if member in PUBLIC_MEMBERS:
        return "public"
    prefix = member.split(":", 1)[0]
    if prefix in {"user", "serviceAccount", "group", "domain", "deleted"}:
        return prefix
    return "other"


def severity_for(role: str, member_type: str) -> tuple[str, str]:
    """Rate a flagged binding and explain why it matters."""
    if member_type == "public":
        return "CRITICAL", "Public principal must never hold a project-level role"
    if role == "roles/owner":
        if member_type == "serviceAccount":
            return "CRITICAL", "Service account with owner: full takeover if the key leaks"
        return "HIGH", "Owner grants IAM admin + billing; prefer granular roles"
    if role == "roles/editor":
        if member_type == "serviceAccount":
            return "HIGH", "Editor on a service account: classic lateral-movement path"
        return "MEDIUM", "Editor is a primitive role; replace with predefined roles"
    return "MEDIUM", "Custom-flagged role granted at project level"


def audit_project(project: str, flagged_roles: tuple[str, ...]) -> list[Finding]:
    """Return findings for every flagged role binding in the project policy."""
    policy = fetch_iam_policy(project)
    bindings = policy.get("bindings", [])
    findings: list[Finding] = []

    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        role = str(binding.get("role", ""))
        if role not in flagged_roles:
            continue
        if binding.get("condition"):
            # Conditional bindings are lower risk but still worth listing.
            condition_note = " (conditional binding — verify the condition)"
        else:
            condition_note = ""
        for member in binding.get("members", []):
            member_type = classify_member(str(member))
            severity, note = severity_for(role, member_type)
            findings.append(
                Finding(
                    project=project,
                    role=role,
                    member=str(member),
                    member_type=member_type,
                    severity=severity,
                    note=note + condition_note,
                )
            )

    severity_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
    findings.sort(key=lambda f: (severity_order.get(f.severity, 9), f.role, f.member))
    return findings


def print_table(findings: list[Finding]) -> None:
    """Print findings as an aligned plain-text table."""
    headers = ("SEVERITY", "ROLE", "MEMBER", "NOTE")
    rows = [(f.severity, f.role, f.member, f.note) for f in findings]
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows)) if rows else len(headers[i])
        for i in range(len(headers))
    ]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*("-" * w for w in widths)))
    for row in rows:
        print(fmt.format(*row))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, help="GCP project ID to audit")
    parser.add_argument(
        "--flag-role",
        action="append",
        default=[],
        metavar="ROLE",
        help="Additional role to flag (repeatable), e.g. roles/iam.securityAdmin",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON")
    args = parser.parse_args(argv)

    flagged_roles = tuple(dict.fromkeys([*DEFAULT_FLAGGED_ROLES, *args.flag_role]))
    findings = audit_project(args.project, flagged_roles)

    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    elif findings:
        print_table(findings)
        print(f"\n{len(findings)} overprivileged binding(s) in project '{args.project}'")
    else:
        print(f"No bindings for {', '.join(flagged_roles)} in project '{args.project}'")

    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
