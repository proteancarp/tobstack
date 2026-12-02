#!/usr/bin/env bash
# Apply the bootstrap SQL. Usage: apply.sh roles|grants
#   roles : needs ADMIN_URL (superuser) and the five LAB_*_PASSWORD variables; run before migrations.
#   grants: needs DB_URL_MIGRATOR (or ADMIN_URL); run after migrations.
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
case "${1:-}" in
  roles)
    : "${ADMIN_URL:?}" "${LAB_MIGRATOR_PASSWORD:?}" "${LAB_APP_PASSWORD:?}" \
      "${LAB_LEARNER_RO_PASSWORD:?}" "${LAB_REFERENCE_RO_PASSWORD:?}" "${LAB_MAINTENANCE_PASSWORD:?}"
    psql "$ADMIN_URL" -X -v ON_ERROR_STOP=1 \
      -v migrator_pw="$LAB_MIGRATOR_PASSWORD" -v app_pw="$LAB_APP_PASSWORD" \
      -v learner_pw="$LAB_LEARNER_RO_PASSWORD" -v reference_pw="$LAB_REFERENCE_RO_PASSWORD" \
      -v maintenance_pw="$LAB_MAINTENANCE_PASSWORD" -f "$dir/01_roles.sql"
    ;;
  grants)
    psql "${DB_URL_MIGRATOR:-${ADMIN_URL:?}}" -X -v ON_ERROR_STOP=1 -f "$dir/02_grants.sql"
    ;;
  *) echo "usage: $0 roles|grants" >&2; exit 2 ;;
esac
