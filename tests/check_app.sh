#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd -P)
work=$(mktemp -d)
trap 'rm -f "$work/QueueTest.swift" "$work/QueueTest"; rmdir "$work"' EXIT
cat "$root/app/Muse.swift" "$root/tests/queue.swift" > "$work/QueueTest.swift"
/usr/bin/xcrun swiftc -swift-version 5 -j 1 -parse-as-library -D MUSE_TESTS "$work/QueueTest.swift" -o "$work/QueueTest"
"$work/QueueTest"
