#!/usr/bin/env python3
"""Find idle Compute Engine resources: unattached disks and reserved-but-unused IPs.

Report-only by default. With ``--cleanup`` the script deletes what it found —
still as a dry run unless ``--execute`` is also passed.

Uses aggregated list calls from the google-cloud-compute client, so all zones
and regions are covered in one request per resource type.

Usage:
    python scripts/idle_resources.py --project my-project
    python scripts/idle_resources.py --project my-project --json
    python scripts/idle_resources.py --project my-project --cleanup            # dry run
    python scripts/idle_resources.py --project my-project --cleanup --execute  # delete
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass

from google.cloud import compute_v1


@dataclass(frozen=True)
class IdleResource:
    """A resource that costs money while doing nothing."""

    kind: str  # "disk" | "address"
    name: str
    location: str  # zone for disks, region (or "global") for addresses
    detail: str


def location_from_scope(scope_key: str) -> str:
    """Extract 'us-central1-a' from 'zones/us-central1-a' (or regions/... / global)."""
    _, _, tail = scope_key.rpartition("/")
    return tail or scope_key


def find_unattached_disks(project: str) -> list[IdleResource]:
    """Disks with no attached users (aggregated over all zones)."""
    client = compute_v1.DisksClient()
    request = compute_v1.AggregatedListDisksRequest(project=project)
    idle: list[IdleResource] = []

    for scope_key, scoped_list in client.aggregated_list(request=request):
        for disk in scoped_list.disks:
            if disk.users:
                continue
            idle.append(
                IdleResource(
                    kind="disk",
                    name=disk.name,
                    location=location_from_scope(scope_key),
                    detail=f"{disk.size_gb}GB {disk.type_.rpartition('/')[2]}",
                )
            )
    return idle


def find_idle_addresses(project: str) -> list[IdleResource]:
    """Static IPs with status RESERVED (allocated, unused, billed)."""
    client = compute_v1.AddressesClient()
    request = compute_v1.AggregatedListAddressesRequest(project=project)
    idle: list[IdleResource] = []

    for scope_key, scoped_list in client.aggregated_list(request=request):
        for address in scoped_list.addresses:
            if address.status != compute_v1.Address.Status.RESERVED.name:
                continue
            idle.append(
                IdleResource(
                    kind="address",
                    name=address.name,
                    location=location_from_scope(scope_key),
                    detail=f"{address.address} ({address.address_type})",
                )
            )
    return idle


def cleanup(project: str, resources: list[IdleResource], execute: bool) -> int:
    """Delete idle resources. Dry run unless execute=True. Returns failure count."""
    disks_client = compute_v1.DisksClient()
    addresses_client = compute_v1.AddressesClient()
    failures = 0

    for res in resources:
        label = f"{res.kind} {res.location}/{res.name}"
        if not execute:
            print(f"DRY RUN — would delete {label}")
            continue
        print(f"Deleting {label} ...", flush=True)
        try:
            if res.kind == "disk":
                operation = disks_client.delete(
                    project=project, zone=res.location, disk=res.name
                )
            elif res.location == "global":
                operation = compute_v1.GlobalAddressesClient().delete(
                    project=project, address=res.name
                )
            else:
                operation = addresses_client.delete(
                    project=project, region=res.location, address=res.name
                )
            operation.result(timeout=300)
        except Exception as exc:  # noqa: BLE001 - report and continue with the rest
            failures += 1
            print(f"  FAILED: {exc}", file=sys.stderr)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, help="GCP project ID")
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON")
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Delete found resources (dry run unless --execute is also given)",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="With --cleanup: actually delete instead of dry run",
    )
    args = parser.parse_args(argv)

    if args.execute and not args.cleanup:
        parser.error("--execute requires --cleanup")

    resources = [
        *find_unattached_disks(args.project),
        *find_idle_addresses(args.project),
    ]

    if args.json:
        print(json.dumps([asdict(r) for r in resources], indent=2))
    elif resources:
        print(f"Idle resources in project '{args.project}':\n")
        for res in resources:
            print(f"  [{res.kind:<7}] {res.location:<20} {res.name:<40} {res.detail}")
        disks = sum(1 for r in resources if r.kind == "disk")
        ips = len(resources) - disks
        print(f"\n{disks} unattached disk(s), {ips} idle static IP(s)")
    else:
        print(f"No idle disks or addresses found in project '{args.project}'.")

    if args.cleanup and resources:
        print()
        failures = cleanup(args.project, resources, execute=args.execute)
        if failures:
            print(f"Cleanup completed with {failures} failure(s).", file=sys.stderr)
            return 1

    # Non-zero when idle resources exist and were not (successfully) removed,
    # so the script can act as a check in scheduled jobs.
    if resources and not (args.cleanup and args.execute):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
