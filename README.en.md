# JIMI

[简体中文](README.md) · [Architecture](docs/ARCHITECTURE.md) · [Source map](docs/SOURCE_GUIDE.md) · [Changes](CHANGELOG.md)

JIMI combines messaging, group conversations, search, optional AI assistance, and saved items in a self-hosted system. Its Android client offers two modes. Hydrogen focuses on chat and search. Oxygen adds a feed, weather and music.

| Component | Source | Stack |
| --- | --- | --- |
| Android client | [jimitalk_phone.py](jimitalk_phone.py) | Python, Flet, Flutter, Kotlin |
| Windows client | [jimitalk(refresh).py](jimitalk%28refresh%29.py) | Python, PySide6 |
| Windows server | [123.py](123.py) | Flask, CustomTkinter |
| Android administration | [jimi_remote_control.py](jimi_remote_control.py) | Flet and paired devices |

## Try the offline tests

From the repository root on Windows, use Python 3.12 and Node.js.

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-server.txt -r requirements-desktop.txt beautifulsoup4==4.14.3 soupsieve==2.8.3
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "$PWD;$PWD\tests;$PWD\extensions\jimi-liquid-glass\src;$PWD\extensions\jimi-update-native\src"
& $py -B -m unittest -q test_source_installation test_server_connection test_account_access_server
node --test tests/music_lx_host.test.cjs tests/music_provider_host.test.cjs tests/musicfree_lyrics.test.cjs
```

## Set up a deployment

Read the [setup notes](docs/SETUP.md) before launching or packaging. This source snapshot uses example addresses, an empty initial user database and a separate local cache key for each installation. Supply your own server identity, deployment credentials, model weights, artwork and welcome video. Never replace a live server's trust material with a test key. The server entry starts services when loaded.

The music feature accepts local files, connected personal libraries and compatible source scripts. Catalog access does not grant permission to play every recording.

## Maintenance and licensing

See [contributing](CONTRIBUTING.md), [security](SECURITY.md), and [third-party notices](THIRD_PARTY.md). No public redistribution license has been granted for project-owned code. Files with their own licenses retain those terms.
