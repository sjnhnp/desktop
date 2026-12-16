#!/usr/bin/env bash
set -euo pipefail

RELEASE_NOTES_URL="https://raw.githubusercontent.com/zen-browser/www/refs/heads/main/src/release-notes/stable.json"
REPO_SLUG="${GITHUB_REPOSITORY:-sjnhnp/desktop}"
RELEASE_VERSION="${RELEASE_VERSION:-}"

if [ "${RELEASE_BRANCH:-release}" = "release" ]; then
  RELEASE_TYPE="Stable"

  RELEASE_NOTES_JSON=""
  if [ "$REPO_SLUG" = "zen-browser/desktop" ]; then
    echo "Fetching release notes from GitHub..."
    RELEASE_NOTES_JSON=$(curl -fsSL --retry 5 --retry-delay 5 "$RELEASE_NOTES_URL" || true)
  fi

  if [ -n "$RELEASE_NOTES_JSON" ]; then
    LATEST_RELEASE=$(echo "$RELEASE_NOTES_JSON" | jq -r 'last')
    EXTRA_NOTES=$(echo "$LATEST_RELEASE" | jq -r '.extra // ""')
  else
    LATEST_RELEASE=""
    EXTRA_NOTES=""
  fi
else
  RELEASE_TYPE="Twilight"
  LATEST_RELEASE=""
  EXTRA_NOTES=""
fi

{
  if [ -n "$RELEASE_VERSION" ]; then
    echo "# Zen ${RELEASE_TYPE} Release ${RELEASE_VERSION}"
  else
    echo "# Zen ${RELEASE_TYPE} Release"
  fi

  if [ "$RELEASE_TYPE" = "Twilight" ]; then
    echo
    echo "> [!NOTE]"
    echo "> You're currently in Twilight mode, this means you're downloading the latest experimental features and updates."
    echo ">"
    echo "> If you encounter any issues, please report them on the [issues page](https://github.com/${REPO_SLUG}/issues)."
  fi

  if [ "$RELEASE_TYPE" = "Stable" ]; then
    if [ -n "$LATEST_RELEASE" ]; then
      echo "${EXTRA_NOTES}"

      if echo "$LATEST_RELEASE" | jq -e '.security != null and .security != ""' > /dev/null; then
        echo
        echo "## Security"
        echo "$LATEST_RELEASE" | jq -r 'if (.security | type) == "string" then "- " + .security else .security[] | "- " + . end'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.features // []) | length > 0' > /dev/null; then
        echo
        echo "## New Features"
        echo "$LATEST_RELEASE" | jq -r '.features[] | "- " + .'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.fixes // []) | length > 0' > /dev/null; then
        echo
        echo "## Fixes"
        echo "$LATEST_RELEASE" | jq -r --arg repo "$REPO_SLUG" '.fixes[] | if type=="object" then "- " + .description + " ([#" + (.issue|tostring) + "](" + "https://github.com/" + $repo + "/issues/" + (.issue|tostring) + "))" else "- " + . end'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.breakingChanges // []) | length > 0' > /dev/null; then
        echo
        echo "## Breaking Changes"
        echo "$LATEST_RELEASE" | jq -r '.breakingChanges[] | if type=="string" then "- " + . else "- " + .description + " [Learn more](" + .link + ")" end'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.themeChanges // []) | length > 0' > /dev/null; then
        echo
        echo "## Theme Changes"
        echo "$LATEST_RELEASE" | jq -r '.themeChanges[] | "- " + .'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.changes // []) | length > 0' > /dev/null; then
        echo
        echo "## Changes"
        echo "$LATEST_RELEASE" | jq -r '.changes[] | "- " + .'
      fi

      if echo "$LATEST_RELEASE" | jq -e '(.knownIssues // []) | length > 0' > /dev/null; then
        echo
        echo "## Known Issues"
        echo "$LATEST_RELEASE" | jq -r '.knownIssues[] | "- " + .'
      fi
    else
      echo
      echo "Automated desktop client build published from \`${REPO_SLUG}\`."
      if [ -n "${GITHUB_SHA:-}" ]; then
        echo
        echo "- Commit: \`${GITHUB_SHA}\`"
      fi
      if [ -n "${GITHUB_RUN_ID:-}" ]; then
        echo "- Workflow Run: https://github.com/${REPO_SLUG}/actions/runs/${GITHUB_RUN_ID}"
      fi
    fi
  fi
} > "release_notes.md"

echo "Release notes generated: release_notes.md"
