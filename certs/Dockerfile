FROM alpine:3.25.0

RUN apk add --no-cache openssl

COPY gen-certs.sh /gen-certs.sh

ENTRYPOINT ["sh", "/gen-certs.sh"]
