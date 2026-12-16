# YouTrack Parser

A read-only YouTrack REST exporter for raw JSONL. It fetches **all projects, issues,
issue comments and knowledge base articles visible to the account**, plus attachment
metadata. It does not anonymize the output. Use a dedicated account limited to the
intended scope. Raw files can contain personal data, secrets and signed links; never
publish or commit them.

## Checked snapshot for downstream processing

Use Python 3.11+ and `uv`. Install the locked dependencies **before** supplying credentials:

```sh
uv sync --locked
umask 077
mkdir -p ../private
# Create a new config only; never overwrite existing credentials.
cp -n .env.example ../private/.env
```

In YouTrack open **Profile → Account Security → Permanent Tokens** (Профиль → Безопасность →
Постоянный токен), create a token for the YouTrack service and save it locally as
`YOUTRACK_TOKEN` in `../private/.env`. Set `YOUTRACK_BASE_URL` to the verified installation
URL, e.g. `https://tracker.example.com/youtrack`, without `/api`. Check that the account's
read permissions cover only the intended data. Never paste the token into chat or put it
on the command line. Keep the environment file outside the repository with mode `0600`.
Do not source it as shell code. Use a clean shell without pre-existing `YOUTRACK_*` overrides.

```sh
uv run --locked --no-sync --env-file ../private/.env youtrack-parser export \
  --fail-fast --no-download-attachments --output-dir ../private/snapshot-001
```

The target must be new or empty. The client verifies TLS, ignores proxy environment
variables and refuses redirects and cross-origin downloads. HTTP is accepted only on
loopback for synthetic tests. After an interrupted or failed run, keep the partial files
private and retry in a new directory. Do not combine snapshots.

### Project-scoped snapshots (one or all)

For metadata-only exports, choose **one** of the commands below. Each needs a fresh
output directory and a private literal `KEY=value` config. The `--one` config must
also include `YOUTRACK_PROJECT=DEV` (use the actual short name). The `--all`
config must contain only the URL and token, never a project selector.

If an editor saves the local `.env` with mode `0644`, `0640` or `0604`, the
snapshot reader automatically sets `0600` before reading it. It checks the owner,
file type, link count and parent directory, and never rewrites the settings.

```sh
.venv/bin/python -I -m youtrack_parser.snapshot --one --env-file ../private/one.env --raw ../private/one
.venv/bin/python -I -m youtrack_parser.snapshot --all --env-file ../private/all.env --raw ../private/all
```

Single mode never lists projects. Both modes page through project-specific issue
and article endpoints, validate project membership, limit linked records to IDs,
and never follow links to other projects. Comments and attachment metadata travel
with their parent records; large issue comment and attachment collections are
re-read via the corresponding paginated subresource. A missing collection or a
visible issue comment count mismatch fails the run. As with other exports,
permissions, concurrent changes and server-side nested limits can affect coverage.
The commands enforce TLS, fail-fast and metadata-only mode. On any nonzero exit
keep the partial directory private and start over in a fresh directory.

### Files and checks

Every JSONL line contains `entity`, `exported_at` (UTC) and `payload`:

| File | Entity | Payload |
| --- | --- | --- |
| `projects.jsonl` | `project` | project object |
| `issues.jsonl` | `issue` | `issue`, `comments` and `attachments` |
| `knowledge_base_articles.jsonl` | `article` | `article` and `attachments` |

Only a **successful** `--fail-fast --no-download-attachments` snapshot produces
`export_manifest.json`. Require both exit code 0 and a valid manifest. The schema is
`youtrack-export/1`, with:

- `complete: true` and `counts` for `projects`, `issues`, `articles`, `comments`
  (issue `payload.comments` only) and `attachments` (issue and article `payload.attachments`
  entries, not nested references or binaries);
- `files` keyed by the three exact filenames above, each with integer `rows` and `sha256`
  (64 lowercase hex characters, raw bytes including line endings);
- `field_fallbacks`: resource names for which a narrower REST field set was used after
  a rejected field probe. Possible values: `projects`, `issues`, `issue_comments`, `articles`;
- `issues_with_comments_count`: number of issues where the returned `commentsCount` was
  checked against the number of visible comments retrieved;
- `deleted_comments_excluded`: number of explicitly soft-deleted issue comments
  omitted from the snapshot. No other comments are dropped to force a match.

Project requests omit the optional `startingNumber` counter because some YouTrack
instances return HTTP 500 when it is requested. This does not filter issues or
change their identifiers (`idReadable` and `numberInProject`).

The exporter follows `$skip` to an empty page even if the server caps `$top`. It rejects
HTTP failures, unexpected response shapes, missing or repeated paginated IDs, comment
count mismatches, and a snapshot with neither projects nor articles. Verify the three
hashes, counts, fallbacks and `commentsCount` coverage before using the data.
`complete` does **not** attest to permissions, unavailable fields, nested collection
completeness or a transactionally consistent server state. Article comments, when present,
are embedded in `payload.article` and are not independently paginated. The export does
not include a complete change history or binary content in this mode.

## Other modes

Without `--fail-fast`, the original incremental mode appends new entities to the chosen
output directory (default `output/raw`) and skips IDs already present. Existing records
are not refreshed. Some failed requests are logged and skipped; do not treat these runs
as verified snapshots. Incremental mode never appends to a completed checked snapshot.
`--download-attachments` additionally writes `attachments/` and `attachments_manifest.jsonl`.
An attachment hosted on another origin is rejected, not followed with a bearer token.

```sh
uv run --locked --no-sync --env-file ../private/.env youtrack-parser export \
  --output-dir ../private/incremental --no-download-attachments
uv run --locked --no-sync youtrack-parser metadata --input-dir ../private/incremental --period month
uv run --locked --no-sync youtrack-parser group-by-project --input-dir ../private/incremental \
  --output-dir ../private/by-project
uv run --locked --no-sync youtrack-parser organize --input-dir ../private/incremental \
  --output-dir ../private/by-week
```

`metadata` supports repeated `--period` values (`all`, `month`, `week`, `day`) and writes
JSONL and CSV reports. The grouping commands operate on trusted local exports only. Keep
all derived reports and logs private as well. See `youtrack-parser export --help` for
page size, timeout and retry settings. The legacy `make export` target downloads binaries;
`make export-no-attachments` is incremental. Both can read a local ignored `.env`.

## Development

```sh
uv sync --locked --extra dev
uv run --no-sync ruff check .
uv run --no-sync pytest -q
```

Tests use synthetic data and mocked HTTP; no real YouTrack credentials are required.
