#!/bin/sh
# Creates a private CA and one server certificate per TLS hop.
# Extensions follow strict X.509 rules because Python 3.13+ enables
# VERIFY_X509_STRICT by default and rejects certs that lack them.
#
# Each service gets its own folder so it can mount only what it needs; the CA
# key lives in ca/, which no other service mounts, so a compromised service
# cannot issue certificates the client would trust.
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

# Services that verify a peer against our CA, plus the top level for host-side checks.
CA_TRUSTERS='nginx mitmproxy client .'

mkdir -p "$OUT/ca"
cd "$OUT"

if [ ! -f ca/ca.crt ]; then
    echo "certs: creating CA"
    openssl ecparam -name prime256v1 -genkey -noout -out ca/ca.key
    openssl req -x509 -new -key ca/ca.key -sha256 -days "$DAYS_CA" \
        -subj "/CN=llm-guarded-proxy local CA" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -addext "subjectKeyIdentifier=hash" \
        -out ca/ca.crt
    chmod 600 ca/ca.key
fi

for line in $LEAVES; do
    name=${line%%|*}
    san=${line#*|}
    [ -f "$name/tls.crt" ] && continue
    echo "certs: issuing $name ($san)"
    mkdir -p "$name"
    openssl ecparam -name prime256v1 -genkey -noout -out "$name/tls.key"
    openssl req -new -key "$name/tls.key" -subj "/CN=$name" -out "$name/tls.csr"
    cat > "$name/tls.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$san
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
EOF
    openssl x509 -req -in "$name/tls.csr" -CA ca/ca.crt -CAkey ca/ca.key -CAcreateserial \
        -days "$DAYS_LEAF" -sha256 -extfile "$name/tls.ext" -out "$name/tls.crt"
    rm "$name/tls.csr" "$name/tls.ext"
    # Services run as non-root users, so they need read access to their key.
    chmod 644 "$name/tls.key"
    openssl verify -x509_strict -CAfile ca/ca.crt "$name/tls.crt"
done

# mitmproxy's --certs option expects key and certificate in one PEM file.
if [ -f mitmproxy/tls.key ]; then
    cat mitmproxy/tls.key mitmproxy/tls.crt > mitmproxy/tls.pem
    chmod 644 mitmproxy/tls.pem
    rm mitmproxy/tls.key
fi

for dir in $CA_TRUSTERS; do
    mkdir -p "$dir"
    cp ca/ca.crt "$dir/ca.crt"
done

echo "certs: ready in $OUT"
