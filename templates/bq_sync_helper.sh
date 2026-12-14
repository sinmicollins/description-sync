# description-sync: BigQuery allows about 5 metadata updates per table in 10 seconds,
# so run each statement on its own, pause between them and retry on a rate limit
bq_sync_run() {
  local stmt="$1" out rc attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    out=$(bq query --use_legacy_sql=false "$stmt" 2>&1) && rc=0 || rc=$?
    echo "$out"
    if [ "$rc" -eq 0 ]; then
      sleep 3
      return 0
    fi
    if echo "$out" | grep -qiE "rate limit|ratelimit|too many|quota exceeded"; then
      echo "Rate limited (attempt $attempt of 8), waiting $((attempt * 30)) seconds"
      sleep $((attempt * 30))
      continue
    fi
    return "$rc"
  done
  echo "GIVING UP after 8 rate limited attempts: ${stmt:0:120}"
  return 1
}

bq_sync_retry() {
  local line trimmed stmt="" status=0
  while IFS= read -r line || [ -n "$line" ]; do
    trimmed="${line%"${line##*[![:space:]]}"}"
    if [ -z "$stmt" ] && [ -z "$trimmed" ]; then
      continue
    fi
    stmt="${stmt:+$stmt$'\n'}$trimmed"
    if [[ "$trimmed" == *';' ]]; then
      bq_sync_run "$stmt" || status=1
      stmt=""
    fi
  done
  if [ -n "$stmt" ]; then
    bq_sync_run "$stmt" || status=1
  fi
  return "$status"
}
