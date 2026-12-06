#!/bin/sh
set -eu

default_port=8000
if [ "${RENDER:-}" = true ]; then
    case "${PAYOPS_ACCESS_MODE:-}" in
        hosted_interactive|hosted_readonly) ;;
        *)
            echo "Render requires a hosted PayOps access mode." >&2
            exit 1
            ;;
    esac
    export PAYOPS_PUBLIC_ORIGIN="${PAYOPS_PUBLIC_ORIGIN:-${RENDER_EXTERNAL_URL:-}}"
    default_port=10000
fi

exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 \
    --port "${PORT:-$default_port}" --workers 1 --no-access-log
