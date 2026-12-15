#!/usr/bin/env bash
# Publish sqliteplan 0.1.0 to github.com/davidpluharik-wq/sqliteplan.
#
# Safe to run twice: each step checks whether it already happened. It never
# force-pushes and never touches any other repository.

set -euo pipefail

cd "$(dirname "$0")"

REPO="davidpluharik-wq/sqliteplan"
DESCRIPTION="Offline SQLite EXPLAIN QUERY PLAN interpreter: parse plan trees, flag full scans and temp B-trees, and enrich with ANALYZE estimates."
TOPICS='{"names":["sqlite","query-plan","explain","database","performance","static-analysis","cli","sql"]}'
TAG="v0.1.0"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()  { printf '  ok  %s\n' "$*"; }
skip() { printf '  --  %s\n' "$*"; }

say "Checking local repository"
if [ "$(git branch --show-current)" != "main" ] || [ -n "$(git status --porcelain)" ]; then
  echo "  Publish requires main with all changes committed." >&2
  exit 1
fi
EXPECTED_REMOTE="https://github.com/$REPO.git"
if [ "$(git remote get-url --push origin)" != "$EXPECTED_REMOTE" ]; then
  echo "  Expected origin push URL: $EXPECTED_REMOTE" >&2
  exit 1
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  if [ "$(git rev-parse "$TAG^{commit}")" != "$(git rev-parse HEAD)" ]; then
    echo "  $TAG points to a different commit; review the release version before publishing." >&2
    exit 1
  fi
fi

say "Checking authentication"
LOGIN=$(gh api user --jq .login)
if [ "$LOGIN" != "davidpluharik-wq" ]; then
  echo "  Logged in as $LOGIN, expected davidpluharik-wq." >&2
  echo "  Run: gh auth login -h github.com" >&2
  exit 1
fi
ok "authenticated as $LOGIN"

say "Checking the repository exists"
if gh repo view "$REPO" >/dev/null 2>&1; then
  ok "repository exists"
else
  gh repo create "$REPO" --public --description "$DESCRIPTION"
  ok "created public repository $REPO"
fi

say "Pushing main"
git push -u origin main
ok "main pushed"

say "Setting repository metadata"
gh api -X PATCH "repos/$REPO" -f description="$DESCRIPTION" >/dev/null
ok "description set"
gh api -X PUT "repos/$REPO/topics" --input - <<<"$TOPICS" >/dev/null
ok "8 topics set"

say "Tagging $TAG"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  skip "tag $TAG already exists locally"
else
  git tag -a "$TAG" -m "sqliteplan 0.1.0"
  ok "tagged $TAG"
fi
git push origin "$TAG"
ok "tag pushed"

say "Creating the release"
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1; then
  skip "release $TAG already exists"
else
  gh release create "$TAG" --verify-tag -R "$REPO" --title "sqliteplan 0.1.0" --notes-file - <<'NOTES'
First release. Offline SQLite EXPLAIN QUERY PLAN interpreter: parse plan trees, flag full
scans and temp B-trees, and enrich with ANALYZE estimates.

### What it does

- `sqliteplan show FILE [--db DB] [--json]`: parse saved `EXPLAIN QUERY PLAN` tree text
  and print the plan with a summary; `--db` adds row estimates from `sqlite_stat1`.
- `sqliteplan check FILE [--db DB] [--json]`: report `full-scan`, `automatic-index` and
  `temp-btree` warnings plus `missing-statistics` info findings; exits 1 on warnings or
  errors.
- `sqliteplan query DB SQL [--json]`: plan one `SELECT`/`WITH` statement against a
  database opened read-only (never executed) and check the result.
- Deterministic example plans, README drift check and Python 3.9 compatibility guard.

### Notes

- Python 3.9+, zero runtime dependencies (stdlib `sqlite3` only), 199 unit tests,
  MIT licensed.
- Estimates are coarse heuristics over `sqlite_stat1`, not a cost model. Saved plan text
  is parsed as the `sqlite3` shell prints it; aliases in saved plans are not resolved for
  statistics. `query` rejects mutating and multiple statements.
NOTES
  ok "release published"
fi

say "Done"
printf '  repo     https://github.com/%s\n' "$REPO"
printf '  release  https://github.com/%s/releases/tag/%s\n' "$REPO" "$TAG"
printf '  actions  https://github.com/%s/actions\n' "$REPO"
cat <<'NEXT'

Next: wait for CI to finish on Python 3.9, 3.11, 3.13 and 3.14. Once it is green,
add this line under the first heading in README.md and commit:

  [![CI](https://github.com/davidpluharik-wq/sqliteplan/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/sqliteplan/actions/workflows/ci.yml)

Only add the badge if the run passed; a red badge is worse than no badge.
NEXT
