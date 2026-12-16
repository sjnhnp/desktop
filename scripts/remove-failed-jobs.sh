#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

set -euo pipefail

gh_bulk_delete_workflow_runs() {
  local repo="${1:-}"

  if [[ -z "$repo" ]]; then
    repo=$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null || true)
  elif [[ "$repo" != */* ]]; then
    repo="sjnhnp/$repo"
  fi

  if [[ -z "$repo" ]]; then
    echo "Usage: $0 [owner/repo]" >&2
    return 1
  fi

  local runs
  runs=$(gh api "repos/${repo}/actions/runs" --paginate \
    | jq -r '.workflow_runs[] |
    select(.conclusion == "cancelled" or
      .conclusion == "failure" or
      .conclusion == "timed_out") |
    .id')

  if [[ -z "$runs" ]]; then
    echo "No workflow runs found for $repo with the specified conclusions."
    return 0
  fi

  while IFS= read -r run; do
    [ -n "$run" ] || continue
    echo "Attempting to delete run: https://github.com/${repo}/actions/runs/${run}"

    if gh api -X DELETE "repos/${repo}/actions/runs/${run}" --silent; then
      echo "Successfully deleted run: $run"
    else
      echo "Error deleting run: $run" >&2
    fi

    sleep 1
  done <<< "$runs"

  echo "Completed deletion process for workflow runs in $repo."
}

gh_bulk_delete_workflow_runs "${1:-}"
