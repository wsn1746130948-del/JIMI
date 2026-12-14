#!/bin/sh
# Compare two source trees in a single Flutter test isolate.
set -eu
if [ "$#" -ne 1 ] || ! test -f "$1/engine_3d.dart"; then
  echo 'Usage: sh tool/compare_rotation.sh <previous-engine_3d-lib-directory>' >&2
  exit 2
fi
reference=$(CDPATH='' cd -- "$1" && pwd)
cd "$(dirname "$0")/.."
mkdir -p build
work=$(mktemp -d build/rotation.XXXXXX)
trap 'rm -r -- "$work"' EXIT
cp -R "$reference" "$work/before"
cp tool/rotation_test.dart.in "$work/rotation_test.dart"
flutter test --no-pub -r expanded "$work/rotation_test.dart"
