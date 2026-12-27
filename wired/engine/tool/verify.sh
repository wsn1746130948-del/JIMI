#!/usr/bin/env sh
# Run from any directory with Dart and Flutter on PATH.
set -eu
offline=
if [ "${ENGINE_OFFLINE:-0}" = 1 ]; then offline=--offline; fi
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
for package in engine_core engine_performance engine_usage engine_interop engine_vault engine_media engine_scheduler engine_cache engine_network; do
  (
    cd "$root/packages/$package"
    dart pub get $offline
    dart analyze
    dart test --reporter expanded
  )
done
for package in packages/engine_3d packages/engine_character packages/engine_motion packages/engine_media_android packages/engine_usage_android packages/engine_interop_android packages/engine_vault_android packages/engine_database packages/engine_adaptive packages/engine_resources packages/engine_network_android example consumer custom_host; do
  (
    cd "$root/$package"
    flutter pub get $offline
    dart analyze
    flutter test --no-pub --reporter expanded
  )
done

(
  cd "$root/example"
  dart tool/verify_manual.dart
  flutter test --no-pub tool/verify_glass_routes_test.dart tool/verify_media_foreground_test.dart tool/verify_fusion_test.dart tool/verify_tabs_test.dart tool/verify_scroll_test.dart --reporter expanded
)
