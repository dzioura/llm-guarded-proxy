#!/bin/sh
set -eu

# mitmproxy logs a script that fails to load and keeps proxying without it,
# which would mean running unguarded. Import it first and refuse to start instead.
# It also reloads a script whenever the file changes, and a reload that fails
# leaves it proxying unguarded too. So it runs a copy taken now: editing the
# mounted files changes nothing until the container restarts and passes this check.
ADDON=/tmp/guard
rm -rf "$ADDON" && cp -r /addons "$ADDON"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import guard_addon' "$ADDON"

exec mitmdump \
    --mode "reverse:${UPSTREAM_URL}@8443" \
    --certs "*=/certs/tls.pem" \
    --scripts "$ADDON/guard_addon.py"
