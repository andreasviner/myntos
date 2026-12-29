#!/usr/bin/env bash
# Shared deployment helpers sourced by update.sh.
# Kept generic and free of host-specific values so deploy logic stays modular
# and under the shell file-size guideline.

die()  { echo "error: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }
run()  { if [ "${DRY_RUN:-0}" = 1 ]; then echo "   would run: $*"; else "$@"; fi; }
sq()   { printf '%q' "$1"; }

remote_exec() {
  if [ "${IS_REMOTE:-1}" = 1 ]; then
    ssh -- "$DEPLOY_HOST" 'bash -se' <<< "$1"
  else
    bash -se <<< "$1"
  fi
}

local_python() {
  if [ -x "$REPO/backend/.venv/bin/python" ]; then
    echo "$REPO/backend/.venv/bin/python"
  elif [ "${HAS_KI:-0}" = 1 ] && [ -x "$KI_REPO/.venv/bin/python" ]; then
    echo "$KI_REPO/.venv/bin/python"
  else
    die "No local Python venv found in $REPO/backend/.venv or ${KI_REPO:-<unset>}/.venv."
  fi
}

# Collect branch, full SHA, short SHA, and dirty count for a git repository.
# Prints: "<branch>|<sha>|<short_sha>|<dirty_count>"
git_repo_state() {
  local dir="$1"
  if ! git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "unknown|unknown|unknown|0"
    return 0
  fi
  local branch sha short_sha dirty_count
  branch="$(git -C "$dir" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "detached")"
  sha="$(git -C "$dir" rev-parse HEAD 2>/dev/null || echo "unknown")"
  short_sha="$(git -C "$dir" rev-parse --short HEAD 2>/dev/null || echo "unknown")"
  dirty_count="$(git -C "$dir" status --porcelain 2>/dev/null | wc -l | tr -d ' ')"
  echo "${branch}|${sha}|${short_sha}|${dirty_count}"
}

check_git_cleanliness() {
  local label="$1"
  local dir="$2"
  local allow_dirty="$3"
  local dry_run="$4"

  local state branch sha short_sha dirty_count
  state="$(git_repo_state "$dir")"
  IFS='|' read -r branch sha short_sha dirty_count <<< "$state"

  echo "   $label: ${branch}@${short_sha} (dirty files: ${dirty_count})"
  if [ "$dirty_count" -gt 0 ]; then
    if [ "$dry_run" = 1 ]; then
      echo "   WARNING: $label working tree has $dirty_count uncommitted file(s); live deploy refuses dirty trees unless --allow-dirty is passed."
      git -C "$dir" status --short | sed -n '1,10s/^/     /p'
    elif [ "$allow_dirty" = 1 ]; then
      echo "   WARNING: deploying dirty $label working tree ($dirty_count uncommitted file(s)) due to --allow-dirty."
    else
      echo "Uncommitted files in $label ($dirty_count):" >&2
      git -C "$dir" status --short | sed -n '1,15s/^/  /p' >&2
      die "Refusing to deploy dirty $label working tree ($dirty_count uncommitted file(s)). Commit/stash changes or pass --allow-dirty."
    fi
  fi
}

run_backend_pre_deploy_checks() {
  local repo="$1"
  local full_tests="$2"
  local dry_run="$3"

  step "Pre-deploy backend verification (local)"
  if [ "$dry_run" = 1 ]; then
    echo "   would run: (cd $repo/backend && uv run ruff check .)"
    if [ "$full_tests" = 1 ]; then
      echo "   would run: (cd $repo/backend && uv run pytest)"
    else
      echo "   would run: (cd $repo/backend && uv run pytest -q tests/test_verify_schema.py tests/test_ci_supply_chain.py tests/test_db_commit_timing.py tests/test_db_session_scaling.py)"
    fi
    return 0
  fi

  command -v uv >/dev/null 2>&1 || die "uv is not on PATH (needed for pre-deploy checks; pass --skip-tests to bypass)."
  (cd "$repo/backend" && uv run ruff check .) || die "Pre-deploy ruff check failed (fix lint issues or pass --skip-tests)."
  if [ "$full_tests" = 1 ]; then
    (cd "$repo/backend" && uv run pytest) || die "Pre-deploy full pytest suite failed."
  else
    (cd "$repo/backend" && uv run pytest -q \
      tests/test_verify_schema.py \
      tests/test_ci_supply_chain.py \
      tests/test_db_commit_timing.py \
      tests/test_db_session_scaling.py) || die "Pre-deploy backend smoke tests failed (pass --skip-tests only for emergencies)."
  fi
}

# Install, verify, and build a frontend portal locally BEFORE touching the backend
# so a broken frontend build never leaves a new backend paired with stale frontends.
build_and_verify_portal() {
  local label="$1" dir="$2" check_seo="$3" strict_i18n="$4" skip_tests="$5" dry_run="$6"

  step "Pre-deploy build & verification for $label (before backend deploy)"
  if [ "$dry_run" = 1 ]; then
    echo "   would run: env -C $dir pnpm install --frozen-lockfile"
    if [ "$skip_tests" != 1 ]; then
      echo "   would run: env -C $dir pnpm test"
      echo "   would run: env -C $dir pnpm check"
    fi
    echo "   would run: env -C $dir pnpm build"
    if [ "$skip_tests" != 1 ]; then
      [ "$check_seo" = 1 ] && echo "   would run: env -C $dir pnpm check:seo"
      if [ "$strict_i18n" = 1 ]; then
        echo "   would run: env -C $dir pnpm check:i18n --strict"
      else
        echo "   would run: env -C $dir pnpm check:i18n"
      fi
    fi
    return 0
  fi

  command -v pnpm >/dev/null 2>&1 || die "pnpm is not on PATH."
  env -C "$dir" pnpm install --frozen-lockfile || die "pnpm install failed for $label."
  if [ "$skip_tests" != 1 ]; then
    env -C "$dir" pnpm test  || die "Pre-deploy vitest failed for $label."
    env -C "$dir" pnpm check || die "Pre-deploy astro check failed for $label."
  fi
  env -C "$dir" pnpm build || die "Pre-deploy astro build failed for $label (aborted before backend deploy)."
  if [ "$skip_tests" != 1 ]; then
    if [ "$check_seo" = 1 ]; then
      env -C "$dir" pnpm check:seo || die "Pre-deploy SEO check failed for $label (aborted before backend deploy)."
    fi
    if [ "$strict_i18n" = 1 ]; then
      env -C "$dir" pnpm check:i18n --strict || die "Pre-deploy strict i18n check failed for $label (aborted before backend deploy)."
    else
      env -C "$dir" pnpm check:i18n || die "Pre-deploy i18n check failed for $label (aborted before backend deploy)."
    fi
  fi
}

# Upload the already-built dist/client output to Cloudflare Workers without double-building.
publish_portal() {
  local label="$1" dir="$2" dry_run="$3"

  step "Deploying prebuilt $label to Cloudflare Workers"
  if [ "$dry_run" = 1 ]; then
    echo "   would run: env -C $dir pnpm exec wrangler deploy --config wrangler.deploy.jsonc"
    return 0
  fi
  command -v pnpm >/dev/null 2>&1 || die "pnpm is not on PATH."
  env -C "$dir" pnpm exec wrangler deploy --config wrangler.deploy.jsonc
}

check_remote_migration_immutability() {
  local label="$1"
  local local_versions="$2"
  local remote_versions="$3"
  [ -d "$local_versions" ] || return 0
  if [ "${DRY_RUN:-0}" = 1 ]; then
    echo "   would verify deployed $label migrations on $DEPLOY_HOST were not edited in place"
    return 0
  fi

  local py_bin has_remote rc q_remote_versions
  py_bin="$(local_python)"
  q_remote_versions="$(sq "$remote_versions")"
  has_remote="$(ssh -- "$DEPLOY_HOST" "if [ -d $q_remote_versions ]; then echo yes; else echo no; fi")"
  if [ "$has_remote" != "yes" ]; then
    echo "   (no existing remote $label migrations dir; skipping immutability check)"
    return 0
  fi

  rc=0
  (
    set -o pipefail
    # Bash disables `set -e` inside the LHS of `||`, so every step MUST `|| exit 1`
    # or an ssh/tar failure would fingerprint an empty dir and silently pass.
    tmp_dir="$(mktemp -d)" || exit 1
    trap 'rm -rf "$tmp_dir"' EXIT
    ssh -- "$DEPLOY_HOST" "tar -C $q_remote_versions --exclude='__pycache__' --exclude='*.pyc' -cf - ." \
      | tar -C "$tmp_dir" -xf - || exit 1
    "$py_bin" -m myntos.db.verify_schema --fingerprint-migrations "$tmp_dir" \
      | "$py_bin" -m myntos.db.verify_schema --check-immutable - "$local_versions" || exit 1
  ) || rc=$?
  if [ "$rc" != 0 ]; then
    die "Aborted before sync: deployed $label migration(s) changed locally (pass --allow-migration-edit only for an intentional override)."
  fi
}

# Snapshot currently deployed backend code on the target server ONLY when the
# on-disk release passed health check (marked by `.release-healthy` without an
# interrupted `.deploy-in-progress`), so a failed or never-live sync can never
# overwrite the last-known-good rollback archive. Clears `.release-healthy` and
# touches `.deploy-in-progress` before rsync begins.
snapshot_remote_release() {
  local remote_base="$1"
  local remote_myntos="$2"
  local remote_ki="$3"
  local has_ki="$4"
  local backup_dir="$5"
  local local_api="$6"
  local dry_run="$7"

  local archive="$backup_dir/prev-release.tar.gz"
  step "Snapshotting verified backend release on target ($archive)"
  if [ "$dry_run" = 1 ]; then
    echo "   would archive current backend code into $archive ONLY if $remote_myntos/.release-healthy is set (or initial healthy bootstrap), preserving .env, secrets/, data/, .venv, *.db*"
    echo "   would clear $remote_myntos/.release-healthy and create $remote_myntos/.deploy-in-progress before rsync"
    return 0
  fi

  local script
  script=$(cat <<EOF
set -euo pipefail
r_base=$(sq "$remote_base")
r_myntos=$(sq "$remote_myntos")
r_ki=$(sq "$remote_ki")
r_has_ki=$(sq "$has_ki")
r_backup=$(sq "$backup_dir")
r_api=$(sq "$local_api")
r_archive=$(sq "$archive")
mkdir -p "\$r_backup"
marker_healthy="\$r_myntos/.release-healthy"
marker_wip="\$r_myntos/.deploy-in-progress"
meta_file="\$r_backup/prev-release.meta"

can_snapshot=0
if [ -f "\$marker_healthy" ] && [ ! -f "\$marker_wip" ]; then
  can_snapshot=1
elif [ ! -f "\$marker_wip" ] \
  && ! grep -q '^verified_healthy=1$' "\$meta_file" 2>/dev/null \
  && curl -fsS --max-time 3 "\$r_api/api/v1/health" >/dev/null 2>&1; then
  echo "   (bootstrapping verified rollback snapshot from currently healthy running release)"
  can_snapshot=1
fi

if [ "\$can_snapshot" = 1 ]; then
  targets=()
  for rel in \
    myntos/backend/src \
    myntos/backend/pyproject.toml \
    myntos/backend/uv.lock \
    myntos/backend/alembic.ini \
    myntos/backend/migrations \
    myntos/docs/agents \
    myntos/.deployed-commit; do
    [ -e "\$r_base/\$rel" ] && targets+=("\$rel")
  done
  if [ "\$r_has_ki" = 1 ]; then
    for rel in \
      myntos-ki/src \
      myntos-ki/pyproject.toml \
      myntos-ki/uv.lock \
      myntos-ki/alembic.ini \
      myntos-ki/migrations; do
      [ -e "\$r_base/\$rel" ] && targets+=("\$rel")
    done
  fi
  if [ "\${#targets[@]}" -eq 0 ]; then
    echo "   (nothing deployed yet on target; skipping pre-sync snapshot)"
  else
    tmp_archive="\$(mktemp "\$r_backup/.prev-release.tar.gz.tmp.XXXXXX")"
    trap 'rm -f "\$tmp_archive"' EXIT
    tar -C "\$r_base" \
      --exclude='__pycache__' \
      --exclude='*.pyc' \
      --exclude='.env' \
      --exclude='.env.*' \
      --exclude='secrets' \
      --exclude='*.db' \
      --exclude='*.db-*' \
      -czf "\$tmp_archive" "\${targets[@]}"
    mv -f "\$tmp_archive" "\$r_archive"
    trap - EXIT
    {
      echo "verified_healthy=1"
      echo "snapshot_utc=\$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      if [ -f "\$r_myntos/.deployed-commit" ]; then
        cat "\$r_myntos/.deployed-commit"
      fi
    } > "\$meta_file"
    echo "   verified snapshot saved: \$r_archive"
  fi
else
  echo "   WARNING: On-disk release is not marked healthy (or prior deploy was interrupted)."
  if [ -f "\$r_archive" ]; then
    echo "   Preserving existing last-known-good snapshot at \$r_archive."
  else
    echo "   No prior verified snapshot exists; proceeding without overwriting archive."
  fi
fi

mkdir -p "\$r_myntos"
rm -f "\$marker_healthy"
printf 'started_utc=%s\n' "\$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "\$marker_wip"
EOF
)
  remote_exec "$script"
}

# Emit self-contained bash functions for remote execution:
# - mark_release_healthy        write `.release-healthy` & clear `.deploy-in-progress`
# - restore_release_code        restore archive files + `uv sync` without restarting
# - restore_pre_restart_release restore code + re-mark healthy if running service is OK
# - restore_release_snapshot    restore code + restart service + verify health
emit_remote_restore_function() {
  local remote_base="$1"
  local remote_myntos="$2"
  local remote_ki="$3"
  local has_ki="$4"
  local backup_dir="$5"
  local service="$6"
  local local_api="$7"

  cat <<EOF
_RB_BASE=$(sq "$remote_base")
_RB_MYNTOS=$(sq "$remote_myntos")
_RB_KI=$(sq "$remote_ki")
_RB_HAS_KI=$(sq "$has_ki")
_RB_BACKUP=$(sq "$backup_dir")
_RB_SERVICE=$(sq "$service")
_RB_API=$(sq "$local_api")

mark_release_healthy() {
  rm -f "\$_RB_MYNTOS/.deploy-in-progress"
  {
    echo "healthy_utc=\$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [ -f "\$_RB_MYNTOS/.deployed-commit" ]; then
      cat "\$_RB_MYNTOS/.deployed-commit"
    fi
  } > "\$_RB_MYNTOS/.release-healthy"
}

restore_release_code() {
  local archive="\$_RB_BACKUP/prev-release.tar.gz"
  local archive_list=""
  if [ ! -f "\$archive" ]; then
    echo "ERROR: No rollback snapshot found at \$archive" >&2
    return 1
  fi
  echo "--> Restoring previous verified backend snapshot from \$archive (preserving .env, secrets/, data/)"
  [ -f "\$_RB_BACKUP/prev-release.meta" ] && sed 's/^/   /' "\$_RB_BACKUP/prev-release.meta"
  [ -n "\$_RB_MYNTOS" ] && [ "\$_RB_MYNTOS" != "/" ] || { echo "ERROR: Invalid restore dir: '\$_RB_MYNTOS'" >&2; return 1; }
  archive_list="\$(tar -tzf "\$archive")" || { echo "ERROR: Rollback snapshot \$archive is corrupt; refusing to wipe live code" >&2; return 1; }
  printf '%s\n' "\$archive_list" | grep -q '^myntos/backend/src/' || { echo "ERROR: Snapshot \$archive missing myntos/backend/src/; refusing to wipe live code" >&2; return 1; }
  if [ "\$_RB_HAS_KI" = 1 ]; then
    [ -n "\$_RB_KI" ] && [ "\$_RB_KI" != "/" ] || { echo "ERROR: Invalid KI restore dir: '\$_RB_KI'" >&2; return 1; }
    printf '%s\n' "\$archive_list" | grep -q '^myntos-ki/src/' || { echo "ERROR: Snapshot \$archive missing myntos-ki/src/; refusing to wipe live code" >&2; return 1; }
  fi
  # Callers invoke restore_* on the LHS of \`||\`, which disables \`set -e\` in Bash;
  # every step below must return 1 explicitly on failure.
  rm -rf "\$_RB_MYNTOS/backend/src" "\$_RB_MYNTOS/backend/migrations" "\$_RB_MYNTOS/docs/agents" || return 1
  if [ "\$_RB_HAS_KI" = 1 ]; then
    rm -rf "\$_RB_KI/src" "\$_RB_KI/migrations" || return 1
  fi
  tar -C "\$_RB_BASE" -xzf "\$archive" || return 1

  echo "--> Re-syncing Python dependencies for restored release"
  if [ "\$_RB_HAS_KI" = 1 ]; then
    (cd "\$_RB_KI" && uv sync --frozen --no-dev) || return 1
  else
    (cd "\$_RB_MYNTOS/backend" && uv sync --frozen --no-dev) || return 1
  fi
}

restore_pre_restart_release() {
  restore_release_code || return 1
  if curl -fsS --max-time 3 "\$_RB_API/api/v1/health" >/dev/null 2>&1; then
    mark_release_healthy || return 1
    echo "   Pre-restart restore complete; untouched running service is still healthy."
  else
    echo "   WARNING: On-disk code restored, but running service health check did not respond; keeping .deploy-in-progress." >&2
  fi
  echo "   Note: any forward Alembic DB migrations already applied remain in place (migrations are forward-only)."
  return 0
}

restore_release_snapshot() {
  restore_release_code || return 1
  echo "--> Restarting \$_RB_SERVICE after rollback"
  sudo systemctl restart "\$_RB_SERVICE" || return 1
  local rb_ok=0
  for _ in \$(seq 1 30); do
    if curl -fsS --max-time 2 "\$_RB_API/api/v1/health" >/dev/null 2>&1; then rb_ok=1; break; fi
    sleep 1
  done
  if [ "\$rb_ok" != 1 ]; then
    echo "ERROR: Service \$_RB_SERVICE failed health check even after rollback! Recent logs:" >&2
    sudo journalctl -u "\$_RB_SERVICE" -n 30 --no-pager >&2 || true
    return 1
  fi
  mark_release_healthy || return 1
  echo "   Rollback health OK: \$(curl -fsS --max-time 5 "\$_RB_API/api/v1/health" || echo "(transient read failure)")"
  echo "   Note: any forward Alembic DB migrations already applied remain in place (migrations are forward-only)."
  return 0
}
EOF
}
