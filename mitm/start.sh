#!/bin/sh
set -eu

# mitmproxy logs a script that fails to load and keeps proxying without it,
# which would mean running unguarded. Import it first and refuse to start instead.
python3 -c 'import sys; sys.path.insert(0, "/addons"); import guard_addon'

exec mitmdump \
    --mode "reverse:${UPSTREAM_URL}@8443" \
    --certs "*=/certs/tls.pem" \
    --scripts /addons/guard_addon.py
