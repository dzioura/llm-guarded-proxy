#!/bin/sh
# Creates a private CA and one server certificate per TLS hop.
# Extensions follow strict X.509 rules because Python 3.13+ enables
# VERIFY_X509_STRICT by default and rejects certs that lack them.
set -eu

OUT=${OUT:-/out}
DAYS_CA=3650
DAYS_LEAF=825   # longest validity Apple/browser TLS policies still accept

# name | subjectAltName
LEAVES='
nginx|DNS:llm-proxy,DNS:nginx,DNS:localhost,IP:127.0.0.1
mitmproxy|DNS:mitmproxy
vllm|DNS:vllm,DNS:localhost,IP:127.0.0.1
'

certs_missing() {
    [ -f "$OUT/ca.crt" ] || return 0
    for line in $LEAVES; do
        [ -f "$OUT/${line%%|*}.crt" ] || return 0
    done
    return 1
}

if ! certs_missing; then
    echo "certs: all present in $OUT, nothing to do"
    exit 0
fi

command -v openssl >/dev/null || apk add --no-cache --quiet openssl
mkdir -p "$OUT"
cd "$OUT"

if [ ! -f ca.crt ]; then
    echo "certs: creating CA"
    openssl ecparam -name prime256v1 -genkey -noout -out ca.key
    openssl req -x509 -new -key ca.key -sha256 -days "$DAYS_CA" \
        -subj "/CN=llm-guarded-proxy local CA" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -addext "subjectKeyIdentifier=hash" \
        -out ca.crt
    chmod 600 ca.key
fi

for line in $LEAVES; do
    name=${line%%|*}
    san=${line#*|}
    [ -f "$name.crt" ] && continue
    echo "certs: issuing $name ($san)"
    openssl ecparam -name prime256v1 -genkey -noout -out "$name.key"
    openssl req -new -key "$name.key" -subj "/CN=$name" -out "$name.csr"
    cat > "$name.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$san
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
EOF
    openssl x509 -req -in "$name.csr" -CA ca.crt -CAkey ca.key -CAcreateserial \
        -days "$DAYS_LEAF" -sha256 -extfile "$name.ext" -out "$name.crt"
    rm "$name.csr" "$name.ext"
    # Services run as non-root users, so they need read access to their key.
    chmod 644 "$name.key"
    openssl verify -x509_strict -CAfile ca.crt "$name.crt"
done

# mitmproxy's --certs option expects key and certificate in one PEM file.
cat mitmproxy.key mitmproxy.crt > mitmproxy.pem
chmod 644 mitmproxy.pem
