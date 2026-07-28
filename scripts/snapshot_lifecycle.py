#!/usr/bin/env python3
"""Delete Compute Engine disk snapshots older than N days.

Dry run by default: prints what would be deleted and exits. Pass ``--execute``
to actually delete. Snapshots can be protected from deletion with a label
(``--keep-label``, default ``keep=true``) or a name prefix filter.

Uses the google-cloud-compute client library.

Usage:
    python scripts/snapshot_lifecycle.py --project my-project --older-than-days 30
    python scripts/snapshot_lifecycle.py --project my-project --older-than-days 30 --execute
    python scripts/snapshot_lifecycle.py --project my-project --older-than-days 14 \\
        --name-prefix adhoc- --execute
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from google.cloud import compute_v1


def parse_keep_label(raw: str) -> tuple[str, str]:
    """Parse a KEY=VALUE label spec."""
    key, sep, value = raw.partition("=")
    if not sep or not key or not value:
        raise argparse.ArgumentTypeError(f"expected KEY=VALUE, got {raw!r}")
    return key, value


def snapshot_age(snapshot: compute_v1.Snapshot, now: datetime) -> timedelta:
    """Age of a snapshot based on its RFC 3339 creation timestamp."""
    created = datetime.fromisoformat(snapshot.creation_timestamp)
    return now - created


def find_expired_snapshots(
    client: compute_v1.SnapshotsClient,
    project: str,
    older_than: timedelta,
    keep_label: tuple[str, str],
    name_prefix: str,
) -> list[tuple[compute_v1.Snapshot, timedelta]]:
    """List snapshots exceeding the age threshold that are not protected."""
    now = datetime.now(timezone.utc)
    keep_key, keep_value = keep_label
    expired: list[tuple[compute_v1.Snapshot, timedelta]] = []

    for snapshot in client.list(project=project):
        if name_prefix and not snapshot.name.startswith(name_prefix):
            continue
        if dict(snapshot.labels).get(keep_key) == keep_value:
            continue
        age = snapshot_age(snapshot, now)
        if age > older_than:
            expired.append((snapshot, age))

    expired.sort(key=lambda item: item[1], reverse=True)
    return expired


def delete_snapshots(
    client: compute_v1.SnapshotsClient,
    project: str,
    expired: list[tuple[compute_v1.Snapshot, timedelta]],
) -> int:
    """Delete the given snapshots, waiting for each operation. Returns failure count."""
    failures = 0
    for snapshot, age in expired:
        print(f"Deleting {snapshot.name} (age: {age.days}d) ...", flush=True)
        try:
            operation = client.delete(project=project, snapshot=snapshot.name)
            operation.result(timeout=300)
        except Exception as exc:  # noqa: BLE001 - report and continue with the rest
            failures += 1
            print(f"  FAILED: {exc}", file=sys.stderr)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, help="GCP project ID")
    parser.add_argument(
        "--older-than-days",
        type=int,
        required=True,
        metavar="N",
        help="Delete snapshots older than N days",
    )
    parser.add_argument(
        "--keep-label",
        type=parse_keep_label,
        default=("keep", "true"),
        metavar="KEY=VALUE",
        help="Snapshots carrying this label are never deleted (default: keep=true)",
    )
    parser.add_argument(
        "--name-prefix",
        default="",
        help="Only consider snapshots whose name starts with this prefix",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete. Without this flag the script is a dry run.",
    )
    args = parser.parse_args(argv)

    if args.older_than_days < 1:
        parser.error("--older-than-days must be >= 1")

    client = compute_v1.SnapshotsClient()
    expired = find_expired_snapshots(
        client=client,
        project=args.project,
        older_than=timedelta(days=args.older_than_days),
        keep_label=args.keep_label,
        name_prefix=args.name_prefix,
    )

    if not expired:
        print(
            f"No snapshots older than {args.older_than_days}d "
            f"in project '{args.project}' (after filters)."
        )
        return 0

    total_gb = sum(int(s.disk_size_gb) for s, _ in expired)
    mode = "DELETING" if args.execute else "DRY RUN — would delete"
    print(f"{mode} {len(expired)} snapshot(s), {total_gb} GB source disk size total:\n")
    for snapshot, age in expired:
        print(f"  {snapshot.name:<50} age={age.days:>4}d  disk={snapshot.disk_size_gb}GB")
    print()

    if not args.execute:
        print("Dry run. Re-run with --execute to delete.")
        return 0

    failures = delete_snapshots(client, args.project, expired)
    if failures:
        print(f"Completed with {failures} failure(s).", file=sys.stderr)
        return 1
    print("All snapshots deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
