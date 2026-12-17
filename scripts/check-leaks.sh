#!/usr/bin/env bash
# 커밋 전에 비밀값과 내부 주소(LAN·Tailscale IP, ts.net, NAS 경로, 내부 호스트명)가 들어가지 않았는지 검사한다.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
gitleaks git --staged --config .gitleaks.toml --redact --no-banner "$@"
gitleaks dir . --config .gitleaks.toml --redact --no-banner "$@"
