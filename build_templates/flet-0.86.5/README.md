# JIMI pinned Flet app template

This directory vendors the complete Flet **0.86.5** build template, including
Android, iOS, web, Windows, macOS, and Linux files. The starting archive was the
official `flet-build-template.zip` cached by Flet CLI for `v0.86.5`.
Archive SHA-256: `8f95dc20ef6d901d9b5ee59f00e33d19f1d2bc6be8d6d3b800c4aab3d7315b73`.

Upstream: https://github.com/flet-dev/flet/tree/v0.86.5/templates/build

Upstream license: Apache License 2.0, copied verbatim into `LICENSE` from
https://github.com/flet-dev/flet/blob/v0.86.5/LICENSE . Existing upstream notices
and all unmodified template files are retained.

JIMI changes are limited to the Android application manifest: the launcher
intent filter is moved from `MainActivity` to two aliases declared after their
target activity. `JimiClassicIcon` is enabled by default and retains the normal
`ic_launcher`; `JimiCatIcon` starts disabled and references the new cat resource
provided by the local `jimi-update-native` Android plugin. Both use the original
product label and launch the same `MainActivity`. Deep linking, permissions,
providers, Flutter metadata, and all other platforms retain upstream behavior.
Two trailing spaces in upstream `lib/python.dart` are also normalized for Git.

The upstream archive's `build` directory is named `template` here so it is not
mistaken for generated output by the repository's `build/` ignore rule.

The root `pyproject.toml` selects `build_templates/flet-0.86.5/template` using
`tool.flet.template`. Flet resolves local template paths from the process working
directory, so run the existing build command after `cd "D:\ai code"`.
The custom `ref` is a cache revision, not a Git ref for this local directory;
increment it whenever the template changes so Flet regenerates its app shell.

These files are build inputs and need not be embedded in the Python application.
APK commands can add `"build_templates"` to their `--exclude` list. The template
is read before Python packaging, so excluding it does not prevent shell rendering.
