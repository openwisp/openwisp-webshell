# Minimal disposable SSH device for browser end-to-end tests.
FROM alpine:3.22
RUN apk add --no-cache dropbear && adduser -D -s /bin/sh webshell
COPY tests/ssh/entrypoint.sh /entrypoint.sh
RUN chmod 0755 /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
