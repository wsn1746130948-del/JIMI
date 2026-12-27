# Pinned llama.cpp C API

These public headers are from commit `2da668617612d2df773f966e3b0ee22dc2beef7b`
of [llama.cpp](https://github.com/ggml-org/llama.cpp/tree/2da668617612d2df773f966e3b0ee22dc2beef7b),
the exact submodule used by llama-android v0.1.1. Gradle packages that release's
arm64 shared libraries. The JIMI shim uses its exported C API to prefill an
assistant turn. Keep the headers and Maven revision in sync when upgrading.
The Android assets include the MIT license notice.
