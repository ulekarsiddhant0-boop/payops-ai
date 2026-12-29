#!/bin/sh
set -eu

default_port=8000
forwarded_allow_ips="${PAYOPS_FORWARDED_ALLOW_IPS:-127.0.0.1}"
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
    # Render terminates TLS at its reverse proxy before forwarding to the container;
    # honor X-Forwarded-For only from the configured proxy allowlist (set
    # PAYOPS_FORWARDED_ALLOW_IPS to Render's trusted proxy CIDRs or '*' when
    # direct container ingress is disabled by the platform).
    forwarded_allow_ips="${PAYOPS_FORWARDED_ALLOW_IPS:-*}"
fi

exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 \
    --port "${PORT:-$default_port}" --workers 1 --no-access-log \
    --proxy-headers --forwarded-allow-ips "$forwarded_allow_ips"
