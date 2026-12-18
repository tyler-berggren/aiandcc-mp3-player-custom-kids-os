#!/bin/sh
# Build a service-mode host tool from the pinned upstream source.
# usage: firmware/ram_probe.sh <path to actions_dump.c at aad4d7c> <output binary> [main.c]
# The default main is the read-only RAM probe. brec_trial.c runs the BREC job trial.
set -eu
src=$1; out=$2; main=${3:-$(dirname "$0")/ram_probe.c}
echo "ca2c5c142f96816601c3a8da81013ae49a6716758afe8c240ce805d9c02e5a11  $src" | shasum -a 256 -c - >/dev/null
tmp=$(mktemp -d)
awk '/^int main\(int argc/{exit} {print}' "$src" > "$tmp/probe.c"
{ echo "#include <sys/stat.h>"; cat "$main"; } >> "$tmp/probe.c"
clang -O2 -std=c99 -Wall -Wextra -Wno-unused -DUSE_LIBUSB=1 \
  -I/opt/homebrew/include "$tmp/probe.c" -L/opt/homebrew/lib -lusb-1.0 -o "$out"
rm -r "$tmp"
