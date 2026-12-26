#!/usr/bin/env bash
# Convenience launcher for the source checkout.
set -euo pipefail
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/bin/dsh-desktop" "$@"
