#!/usr/bin/env bash
# Offline JVM tests only. Use JDK 17+ and Kotlin 2.2+, or this project's cached compiler.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
src="$here/../../packages/engine_vault_android/android/src/main/kotlin/dev/wired/vault/VaultStore.kt"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
if command -v kotlinc >/dev/null; then
  kotlinc "$src" "$here/VaultStoreTest.kt" -jvm-target 17 -include-runtime -d "$tmp/test.jar"
  java -jar "$tmp/test.jar"
else
  cache="${GRADLE_USER_HOME:-$HOME/.gradle}/caches/modules-2/files-2.1"
  if [[ ! -d "$cache" ]]; then
    echo 'Install Kotlin 2.2+ or set GRADLE_USER_HOME to a populated build cache.' >&2
    exit 1
  fi
  # Resolve only the embeddable compiler and its runtime, not the app or its plugins.
  deps=()
  for artifact in kotlin-stdlib-2.3.20 kotlin-compiler-embeddable-2.3.20 \
      kotlin-script-runtime-2.3.20 kotlin-daemon-embeddable-2.3.20 kotlin-reflect-1.6.10 \
      kotlinx-coroutines-core-jvm-1.8.0 annotations-13.0; do
    file=$(find "$cache" -name "$artifact.jar" -print -quit)
    [[ -n "$file" ]] || { echo "Missing $artifact. Install Kotlin 2.2+." >&2; exit 1; }
    deps+=("$file")
  done
  classpath=$(IFS=:; echo "${deps[*]}")
  java -Xmx384m -cp "$classpath" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler \
    -jvm-target 17 -no-stdlib -no-reflect -cp "${deps[0]}" -d "$tmp/classes" \
    "$src" "$here/VaultStoreTest.kt"
  java -cp "$tmp/classes:${deps[0]}" dev.wired.vault.VaultStoreTestKt
fi
