# GCP Ops Scripts

A small Python toolkit for recurring GCP operations work — IAM hygiene, snapshot lifecycle, and cost cleanup — generalized from scripts I have run in production environments. Every destructive action is **dry-run by default** and requires an explicit `--execute` flag.

## Structure

```
.
├── scripts/
│   ├── iam_audit.py           # Flag project-level roles/owner & roles/editor bindings
│   ├── snapshot_lifecycle.py  # Delete disk snapshots older than N days (dry-run default)
│   └── idle_resources.py      # Find unattached disks and idle static IPs; optional cleanup
└── pyproject.toml
```

## Setup

Python 3.11+ and an authenticated environment (`gcloud auth login` for humans, Application Default Credentials or a service account for automation):

```bash
python -m venv .venv && source .venv/bin/activate
pip install .
gcloud auth application-default login   # for the google-cloud-compute scripts
```

`iam_audit.py` shells out to `gcloud`, the other two use the `google-cloud-compute` client library.

## Usage

### IAM audit

```bash
python scripts/iam_audit.py --project my-project
python scripts/iam_audit.py --project my-project --flag-role roles/iam.securityAdmin --json
```

Lists every member holding `roles/owner` / `roles/editor` (plus any `--flag-role`) at project level, rated by severity: public principals and owner-bearing service accounts are CRITICAL. Exit code `1` when findings exist, so it drops straight into a scheduled check.

### Snapshot lifecycle

```bash
# Dry run — prints candidates, deletes nothing:
python scripts/snapshot_lifecycle.py --project my-project --older-than-days 30

# Actually delete:
python scripts/snapshot_lifecycle.py --project my-project --older-than-days 30 --execute
```

Snapshots labeled `keep=true` (configurable via `--keep-label`) are never touched; `--name-prefix` narrows the scope to e.g. `adhoc-` snapshots only.

### Idle resources

```bash
python scripts/idle_resources.py --project my-project            # report
python scripts/idle_resources.py --project my-project --json     # machine-readable
python scripts/idle_resources.py --project my-project --cleanup            # deletion dry run
python scripts/idle_resources.py --project my-project --cleanup --execute  # delete
```

Finds unattached persistent disks and `RESERVED` (allocated but unused) static IPs across all zones/regions via aggregated list calls. Exit code `2` when idle resources exist and were not removed — useful as a scheduled cost check.

## Required IAM roles

Grant the narrowest role that covers the scripts you run:

| Script | Action | Minimal role |
|---|---|---|
| `iam_audit.py` | Read project IAM policy | `roles/iam.securityReviewer` (or `roles/viewer`) |
| `snapshot_lifecycle.py` | List snapshots (dry run) | `roles/compute.viewer` |
| `snapshot_lifecycle.py` | Delete snapshots (`--execute`) | `roles/compute.storageAdmin` |
| `idle_resources.py` | List disks/addresses (report) | `roles/compute.viewer` |
| `idle_resources.py` | Delete disks (`--cleanup --execute`) | `roles/compute.storageAdmin` |
| `idle_resources.py` | Delete addresses (`--cleanup --execute`) | `roles/compute.networkAdmin` |

For scheduled runs, use a dedicated service account per script with only the corresponding role, not a shared admin account.

## Design notes

- **Dry run is the default everywhere.** Nothing is deleted without `--execute`; the dry-run output is the exact list the destructive run would act on.
- **Meaningful exit codes** (`0` clean, `1` findings/failures, `2` idle resources present) so the scripts compose with cron, Cloud Run jobs, or CI without output parsing.
- **`--json` flags** on the read-only reports for feeding dashboards or ticket automation.
- Type-hinted throughout; `ruff` and `mypy --strict` configs are included in `pyproject.toml`.

## License

MIT — see [LICENSE](LICENSE).
