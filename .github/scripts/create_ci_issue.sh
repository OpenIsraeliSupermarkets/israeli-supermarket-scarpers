#!/usr/bin/env bash
# Sync CI issues with the latest pytest log, one issue per test group.
#   - Python helper (classify_ci_failures.py) classifies log outcomes into groups and kinds
#   - Shell owns GitHub issues, streak markers, label escalation, and maintainer webhook
#   - See .github/CI_ISSUE_LABELS.md for the label decision matrix
# Env: GH_TOKEN, GITHUB_WORKFLOW, GITHUB_REF, GITHUB_SHA, GITHUB_SERVER_URL,
#      GITHUB_REPOSITORY, GITHUB_RUN_ID
# Optional: GITHUB_EVENT_NAME (only "schedule" advances streaks),
#           CI_LISTING_FAILED_DAYS (default 2), CI_CHAIN_DRIFT_DAYS (default 3),
#           CI_GOV_IL_DOWN_DAYS (default 3), CI_TODAY_IL (default Israel YYYY-MM-DD),
#           CURSOR_MAINTAINER_WEBHOOK, CURSOR_WEBHOOK_SECRET
# Args: <junit-xml-file> [pytest-log-file]
set -euo pipefail

JUNIT_FILE="${1:-junit.xml}"
LOG_FILE="${2:-pytest-log.txt}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_URL="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
SHORT_SHA="${GITHUB_SHA:0:7}"
EVENT_NAME="${GITHUB_EVENT_NAME:-}"
CI_LISTING_FAILED_DAYS="${CI_LISTING_FAILED_DAYS:-2}"
CI_CHAIN_DRIFT_DAYS="${CI_CHAIN_DRIFT_DAYS:-3}"
CI_GOV_IL_DOWN_DAYS="${CI_GOV_IL_DOWN_DAYS:-3}"
TODAY_IL="${CI_TODAY_IL:-$(TZ=Asia/Jerusalem date +%Y-%m-%d)}"
MAX_LEN=60000

MANAGED_LABELS="bug investigation gov-il-drift gov-il-down chain-website-drift error-at-the-source"

[ -f "$JUNIT_FILE" ] || { echo "No JUnit XML report; nothing to sync."; exit 0; }

CLASSIFIED=$(python3 "${SCRIPT_DIR}/classify_ci_failures.py" "$JUNIT_FILE")

gh label create automation -c "0E8A16" -d "Automation" 2>/dev/null || true
gh label create bug -c "d73a4a" -d "Bug" 2>/dev/null || true
gh label create investigation -c "fbca04" -d "Under CI investigation" 2>/dev/null || true
gh label create gov-il-drift -c "b60205" -d "Gov.il CPFTA registry content changed" 2>/dev/null || true
gh label create gov-il-down -c "d93f0b" -d "Gov.il CPFTA page unreachable or blocked" 2>/dev/null || true
gh label create chain-website-drift -c "b60205" -d "Chain portal drifted from scraper" 2>/dev/null || true
gh label create error-at-the-source -c "e99695" -d "Chain listing failed at the source" 2>/dev/null || true

marker_for() {
  local fp
  fp=$(printf 'workflow=%s|group=%s' "$GITHUB_WORKFLOW" "$1" | shasum -a 256 | cut -c1-12)
  printf '<!-- ci-fingerprint: %s -->' "$fp"
}

# find_issue <marker> <state> -> issue number (newest first)
find_issue() {
  gh issue list --state "$2" --label automation --limit 200 --json number,body \
    --jq ".[] | select(.body | contains(\"$1\")) | .number" | head -n 1
}

notify() {
  [ -n "${CURSOR_MAINTAINER_WEBHOOK:-}" ] || { echo "Webhook unset; skipped."; return 0; }
  local auth=()
  [ -z "${CURSOR_WEBHOOK_SECRET:-}" ] || auth=(-H "Authorization: Bearer ${CURSOR_WEBHOOK_SECRET}")
  local payload
  payload=$(jq -n --arg issue_url "$1" --arg run_url "$RUN_URL" --arg repo "$GITHUB_REPOSITORY" \
    --arg group "$2" --arg kind "ci-failure" \
    '{issue_url:$issue_url,run_url:$run_url,repo:$repo,group:$group,kind:$kind}')
  if ! curl -sS --fail-with-body -X POST "$CURSOR_MAINTAINER_WEBHOOK" ${auth[@]+"${auth[@]}"} \
    -H "Content-Type: application/json" -d "$payload"; then
    echo "::warning::Maintainer webhook failed (check CURSOR_MAINTAINER_WEBHOOK / CURSOR_WEBHOOK_SECRET)."
  fi
}

# desired_labels <kind> <streak> <gov_il_sync_passed> -> "<actionable:true|false> <space-separated labels>"
desired_labels() {
  local kind="$1" streak="$2" gov_ok="$3"
  case "$kind" in
    gov-il-drift)
      echo "true bug gov-il-drift"
      ;;
    other)
      echo "true bug"
      ;;
    gov-il-down)
      if [ "$streak" -ge "$CI_GOV_IL_DOWN_DAYS" ]; then
        echo "true gov-il-down"
      else
        echo "false investigation"
      fi
      ;;
    chain-listing-failed)
      if [ "$streak" -ge "$CI_LISTING_FAILED_DAYS" ]; then
        echo "true error-at-the-source"
      else
        echo "false investigation"
      fi
      ;;
    chain-website)
      if [ "$gov_ok" = "true" ] && [ "$streak" -ge "$CI_CHAIN_DRIFT_DAYS" ]; then
        echo "true bug chain-website-drift"
      else
        echo "false investigation"
      fi
      ;;
    *)
      echo "true bug"
      ;;
  esac
}

extract_marker() {
  local body="$1" key="$2"
  printf '%s\n' "$body" | sed -nE "s/.*<!-- ${key}: ([^ ]+) -->.*/\1/p" | head -n 1
}

update_body_markers() {
  local body="$1" streak="$2" last_date="$3" kind="$4" out_file="$5"
  local cleaned
  cleaned=$(printf '%s\n' "$body" \
    | grep -vE '^<!-- ci-(streak|last-fail-date|kind): .* -->$' || true)
  {
    printf '%s\n' "$cleaned" | head -n 1
    echo "<!-- ci-streak: ${streak} -->"
    echo "<!-- ci-last-fail-date: ${last_date} -->"
    echo "<!-- ci-kind: ${kind} -->"
    printf '%s\n' "$cleaned" | tail -n +2
  } > "$out_file"
}

has_label() {
  local current_csv="$1" needle="$2"
  printf ',%s,' "$current_csv" | grep -q ",${needle},"
}

sync_labels() {
  local issue_num="$1" current_csv="$2" desired_space="$3"
  local edit_args=()
  local lbl

  if ! has_label "$current_csv" "automation"; then
    edit_args+=(--add-label "automation")
  fi

  for lbl in $desired_space; do
    if ! has_label "$current_csv" "$lbl"; then
      edit_args+=(--add-label "$lbl")
    fi
  done

  for lbl in $MANAGED_LABELS; do
    if has_label "$current_csv" "$lbl"; then
      if ! printf ' %s ' "$desired_space" | grep -q " ${lbl} "; then
        edit_args+=(--remove-label "$lbl")
      fi
    fi
  done

  if [ "${#edit_args[@]}" -gt 0 ]; then
    gh issue edit "$issue_num" "${edit_args[@]}" || true
  fi
}

is_already_actionable() {
  local current_csv="$1" desired_space="$2"
  if has_label "$current_csv" "investigation"; then
    return 1
  fi
  local lbl
  for lbl in $desired_space; do
    if ! has_label "$current_csv" "$lbl"; then
      return 1
    fi
  done
  return 0
}

FAILED_COUNT=$(printf '%s' "$CLASSIFIED" | jq '.failed | length')
for ((i = 0; i < FAILED_COUNT; i++)); do
  GROUP=$(printf '%s' "$CLASSIFIED" | jq -r ".failed[$i].group")
  KIND=$(printf '%s' "$CLASSIFIED" | jq -r ".failed[$i].kind")
  GOV_OK=$(printf '%s' "$CLASSIFIED" | jq -r ".failed[$i].gov_il_sync_passed")
  TESTS=$(printf '%s' "$CLASSIFIED" | jq -r ".failed[$i].tests | join(\"\n\")")
  [ -n "$TESTS" ] || TESTS="unknown"
  MARKER=$(marker_for "$GROUP")

  OPEN=$(find_issue "$MARKER" open)
  if [ -n "$OPEN" ]; then
    ISSUE_JSON=$(gh issue view "$OPEN" --json body,labels,createdAt,comments)
    BODY=$(printf '%s' "$ISSUE_JSON" | jq -r '.body // ""')
    CURRENT_LABELS=$(printf '%s' "$ISSUE_JSON" | jq -r '[.labels[].name] | join(",")')

    PREV_STREAK=$(extract_marker "$BODY" "ci-streak")
    PREV_DATE=$(extract_marker "$BODY" "ci-last-fail-date")

    # One-time migration for open issues created before streak markers existed.
    if [ -z "$PREV_STREAK" ]; then
      DATES=$(
        {
          printf '%s' "$ISSUE_JSON" | jq -r '.createdAt[0:10]'
          printf '%s' "$ISSUE_JSON" | jq -r '.comments[] | select(.body | test("Still failing:|Failing again:")) | .createdAt[0:10]'
        } | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' | sort -u || true
      )
      PREV_STREAK=$(printf '%s\n' "$DATES" | grep -c . || true)
      [ "$PREV_STREAK" -ge 1 ] || PREV_STREAK=1
      PREV_DATE=$(printf '%s\n' "$DATES" | tail -n 1 || true)
    fi

    if [ "$EVENT_NAME" = "schedule" ]; then
      if [ "$PREV_DATE" != "$TODAY_IL" ]; then
        NEW_STREAK=$((PREV_STREAK + 1))
        NEW_DATE="$TODAY_IL"
      else
        NEW_STREAK="$PREV_STREAK"
        NEW_DATE="$PREV_DATE"
      fi
    else
      NEW_STREAK="$PREV_STREAK"
      NEW_DATE="${PREV_DATE:-none}"
    fi

    READ_RES=$(desired_labels "$KIND" "$NEW_STREAK" "$GOV_OK")
    ACTIONABLE="${READ_RES%% *}"
    DESIRED="${READ_RES#* }"

    WAS_ACTIONABLE=false
    if is_already_actionable "$CURRENT_LABELS" "$DESIRED"; then
      WAS_ACTIONABLE=true
    fi

    BODY_FILE=$(mktemp)
    update_body_markers "$BODY" "$NEW_STREAK" "$NEW_DATE" "$KIND" "$BODY_FILE"
    gh issue edit "$OPEN" --body-file "$BODY_FILE" || true
    rm -f "$BODY_FILE"

    sync_labels "$OPEN" "$CURRENT_LABELS" "$DESIRED"

    gh issue comment "$OPEN" --body "Still failing (streak: ${NEW_STREAK}, kind: \`${KIND}\`): [run](${RUN_URL}) at ${SHORT_SHA}.

\`\`\`
${TESTS}
\`\`\`" || true

    if [ "$ACTIONABLE" = "true" ] && [ "$WAS_ACTIONABLE" = "false" ]; then
      notify "https://github.com/${GITHUB_REPOSITORY}/issues/${OPEN}" "$GROUP"
    fi
    continue
  fi

  if [ "$EVENT_NAME" = "schedule" ]; then
    NEW_STREAK=1
    NEW_DATE="$TODAY_IL"
  else
    NEW_STREAK=0
    NEW_DATE="none"
  fi

  READ_RES=$(desired_labels "$KIND" "$NEW_STREAK" "$GOV_OK")
  ACTIONABLE="${READ_RES%% *}"
  DESIRED="${READ_RES#* }"

  CLOSED=$(find_issue "$MARKER" closed)
  if [ -n "$CLOSED" ]; then
    ISSUE_JSON=$(gh issue view "$CLOSED" --json body,labels)
    BODY=$(printf '%s' "$ISSUE_JSON" | jq -r '.body // ""')
    CURRENT_LABELS=$(printf '%s' "$ISSUE_JSON" | jq -r '[.labels[].name] | join(",")')

    gh issue reopen "$CLOSED" || true
    BODY_FILE=$(mktemp)
    update_body_markers "$BODY" "$NEW_STREAK" "$NEW_DATE" "$KIND" "$BODY_FILE"
    gh issue edit "$CLOSED" --body-file "$BODY_FILE" || true
    rm -f "$BODY_FILE"

    sync_labels "$CLOSED" "$CURRENT_LABELS" "$DESIRED"

    gh issue comment "$CLOSED" --body "Failing again (streak: ${NEW_STREAK}, kind: \`${KIND}\`): [run](${RUN_URL}) at ${SHORT_SHA}.

\`\`\`
${TESTS}
\`\`\`" || true
    echo "Re-opened #${CLOSED} for ${GROUP}."
    if [ "$ACTIONABLE" = "true" ]; then
      notify "https://github.com/${GITHUB_REPOSITORY}/issues/${CLOSED}" "$GROUP"
    fi
    continue
  fi

  LOG_CONTENT=""
  if [ -f "$LOG_FILE" ]; then
    LOG_CONTENT=$(grep -F "$GROUP" "$LOG_FILE" | grep -vE '^\[gw[0-9]+\] \[ *[0-9]+%\] PASSED' | tail -c "$MAX_LEN" || true)
  fi
  BODY_FILE=$(mktemp)
  {
    echo "$MARKER"
    echo "<!-- ci-streak: ${NEW_STREAK} -->"
    echo "<!-- ci-last-fail-date: ${NEW_DATE} -->"
    echo "<!-- ci-kind: ${KIND} -->"
    echo ""
    echo "**${GROUP}** failed in **${GITHUB_WORKFLOW}** on **${GITHUB_REF}** (${SHORT_SHA})."
    echo "This issue tracks the group's state: CI comments on every failing run, escalates labels per \`.github/CI_ISSUE_LABELS.md\`, and closes it when the group passes."
    echo ""
    echo "[View run](${RUN_URL})"
    echo ""
    echo "### Failed tests"
    echo ""
    echo '```'
    printf '%s\n' "$TESTS"
    echo '```'
    echo ""
    echo "### Pytest output (lines for ${GROUP})"
    echo ""
    echo '```'
    printf '%s\n' "$LOG_CONTENT"
    echo '```'
  } > "$BODY_FILE"

  LABEL_ARGS=(--label automation)
  for lbl in $DESIRED; do
    LABEL_ARGS+=(--label "$lbl")
  done

  ISSUE_URL=$(gh issue create --title "[CI] ${GITHUB_WORKFLOW}: ${GROUP}" \
    --body-file "$BODY_FILE" "${LABEL_ARGS[@]}")
  rm -f "$BODY_FILE"
  echo "Created ${ISSUE_URL}"
  if [ "$ACTIONABLE" = "true" ]; then
    notify "$ISSUE_URL" "$GROUP"
  fi
done

PASSED_GROUPS=$(printf '%s' "$CLASSIFIED" | jq -r '.passed[]')
for GROUP in $PASSED_GROUPS; do
  OPEN=$(find_issue "$(marker_for "$GROUP")" open)
  [ -n "$OPEN" ] || continue
  gh issue close "$OPEN" --comment "Passing again: [run](${RUN_URL}) at ${SHORT_SHA}. Closing; CI re-opens this issue if it fails again." \
    || true
  echo "Closed #${OPEN} for ${GROUP}."
done
