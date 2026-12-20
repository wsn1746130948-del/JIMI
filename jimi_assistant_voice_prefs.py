"""Per-account playback preferences. Model selection belongs to the administrator."""

VOICE_NAMES = {"Vivian": "十三", "Ono_Anna": "小野杏", "Ono Anna": "小野杏",
               "Serena": "苏瑶", "Cherry": "芊悦"}
_KEY = "assistant_read_aloud"


def public_config(value):
    # Keep only bounded display data. Server credentials are never phone settings.
    if not isinstance(value, dict):
        return None
    name, voices = value.get("name"), value.get("voices")
    if (not isinstance(name, str) or not 0 < len(name) <= 80 or not name.isprintable()
            or not isinstance(voices, list) or not 0 < len(voices) <= 12
            or any(not isinstance(v, str) or not 0 < len(v) <= 100 or not v.isprintable() for v in voices)
            or len(set(voices)) != len(voices)):
        return None
    return {"name": name, "voices": list(voices)}


def voice_options(ui):
    return (getattr(ui, "_speech_config", None) or {}).get("voices", [])


def _preferences(ui):
    accounts = ui.store.settings.get(_KEY)
    if not ui.phone or not isinstance(accounts, dict):
        return {}
    record = accounts.get(ui._cache_scope())
    return record if isinstance(record, dict) else {}


def get_voice(ui):
    # 保存的是音色标识，不能保存列表下标。管理员可能重排或删除音色；
    # 先兼容旧拼写，再以本次服务端实际公布的可用项为准。
    value = _preferences(ui).get("voice")
    voices = voice_options(ui)
    if value in ("Ono Anna", "Ono_Anna") and value not in voices:
        value = "Ono Anna" if value == "Ono_Anna" else "Ono_Anna"
    return value if value in voices else (voices[0] if voices else "")


def auto_enabled(ui):
    # Enabling offline playback did not authorize sending future answers to a provider.
    return _preferences(ui).get("cloud_auto") is True


def _save(ui, key, value):
    if not ui.phone:
        return False
    settings = ui.store.settings
    previous = settings.get(_KEY)
    record = _preferences(ui)
    if record.get(key) == value:
        return True
    accounts = dict(previous) if isinstance(previous, dict) else {}
    accounts[ui._cache_scope()] = {**record, key: value}
    settings[_KEY] = accounts
    try:
        ui.store.save_settings()
    except (OSError, ValueError, TypeError):
        if previous is None:
            settings.pop(_KEY, None)
        else:
            settings[_KEY] = previous
        return False
    return True


def set_voice(ui, voice):
    return isinstance(voice, str) and voice in voice_options(ui) and _save(ui, "voice", voice)


def set_auto(ui, enabled):
    return type(enabled) is bool and _save(ui, "cloud_auto", enabled)
