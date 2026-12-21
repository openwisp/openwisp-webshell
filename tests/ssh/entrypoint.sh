#!/bin/sh
# This password is only for the disposable loopback test container.
set -eu
printf '%s\n' 'webshell:webshell-test-only' | chpasswd
exec dropbear -F -E -R -p 22
