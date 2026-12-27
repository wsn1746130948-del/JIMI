# 仅数据驱动的本地皮肤覆盖层；可改已登记表面和图标，不负责导航、业务或动画状态。
# 配置与素材在显式加载/刷新时验证；控件拥有绑定状态，弱引用注册表避免关闭页面仍被皮肤系统持有。

"""Data-only overrides for retained UI surfaces; no navigation or animation code.

``assets/skins/<style>.json`` uses schema 1 and a matching ``style`` key. Optional
``light`` and ``dark`` objects contain ``components`` (card, icon_button,
primary_button) and ``icons`` (Flet symbolic icon names to local skins/ artwork).
Component fields are limited to bgcolor, border_color (#RRGGBB or #AARRGGBB,
matching Flet), and border_radius (0..64). Empty sections preserve today's UI.

Bindings keep the same controls, events, geometry, content and motion. Callers
own UI-thread scheduling and updates: this module never calls page.update(),
reads a network URL, executes a config expression, or reloads a Python module.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field, fields
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Callable
import weakref
import xml.etree.ElementTree as ET

import flet as ft

STYLES = frozenset(("legacy", "new", "millennium", "liquid"))
ROLES = frozenset(("card", "icon_button", "primary_button"))
MAX_CONFIG_BYTES = 64 * 1024
MAX_ART_BYTES = 2 * 1024 * 1024
_COLOR = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\Z")
_ICON = re.compile(r"[A-Z][A-Z0-9_]{0,79}\Z")
_PATH = re.compile(r"skins/[A-Za-z0-9_./-]{1,160}\Z")
_PROPS = frozenset(("bgcolor", "border_radius", "border_color"))
_EMPTY_MODE = {"components": {}, "icons": {}}
_BINDING = "_jimi_data_skin_binding"


class SkinError(ValueError):
    """Invalid skin data; the previous valid presentation remains installed."""


@dataclass
class _Binding:
    owner: weakref.ReferenceType
    role: str
    version: str
    dark: bool
    icon_key: str | None
    baseline: dict[str, Any] = field(default_factory=dict)
    applied: dict[str, Any] = field(default_factory=dict)
    original_art: ft.Control | None = None
    current_art: ft.Control | None = None
    art_token: tuple[str, str] | None = None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SkinError("Duplicate skin key")
        result[key] = value
    return result


def _reject_number(value):
    raise SkinError("Non-finite skin number")


def _keys(value, allowed):
    if type(value) is not dict or not set(value) <= allowed:
        raise SkinError("Unknown skin field")


def _style(value):
    if value not in STYLES:
        raise SkinError("Unknown UI style")
    return value


def _key(value):
    name = getattr(value, "name", value)
    if not isinstance(name, str) or not _ICON.fullmatch(name):
        return None
    try:
        getattr(ft.Icons, name)
    except AttributeError:
        return None
    return name


def _tint_border(border, color):
    if border is None:
        return ft.Border.all(1, color)
    result = copy.deepcopy(border)
    if not isinstance(result, ft.Border):
        raise SkinError("Unsupported border surface")
    for edge in ("top", "right", "bottom", "left"):
        side = getattr(result, edge)
        if side is not None:
            side.color = color
    return result


class SkinRuntime:
    """Validate/cache local skins and patch only bound surface properties.

    Invalid reloads return [] and populate last_error; they do not replace the
    last valid config. reload() is an explicit disk refresh, not a per-frame read.
    Binding state is owned by the control, not the runtime, so closed page trees
    (including an original artwork retained for restoration) can be collected.
    """

    def __init__(self, asset_resolver: Callable[[str], str] | None = None):
        if asset_resolver is None:
            from jimi_update_boot import asset_path
            asset_resolver = asset_path
        self._asset = asset_resolver
        self._configs: dict[str, dict] = {}
        self._surfaces = weakref.WeakValueDictionary()
        self.last_error = ""

    def _local(self, relative):
        # 皮肤素材必须留在 assets/skins 内；拒绝路径穿越及越界符号链接。
        if (not isinstance(relative, str) or not _PATH.fullmatch(relative)
                or any(part in ("", ".", "..") for part in relative.split("/"))):
            raise SkinError("Skin artwork must stay inside assets/skins")
        root = Path(self._asset("skins")).resolve()
        path = Path(self._asset(relative))
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise SkinError("Skin path escapes assets/skins")
        return path

    def _read(self, relative, maximum):
        path = self._local(relative)
        if not path.is_file() or not 0 < path.stat().st_size <= maximum:
            raise SkinError("Missing or oversized skin file")
        with path.open("rb") as stream:
            value = stream.read(maximum + 1)
        if not value or len(value) > maximum:
            raise SkinError("Oversized skin file")
        return path, value

    def _art(self, relative):
        # 按文件魔数和扩展名验证素材；SVG 只允许本地静态图形，排除脚本、外链和动画。
        path, data = self._read(relative, MAX_ART_BYTES)
        suffix = path.suffix.lower()
        if suffix == ".svg":
            if b"<!doctype" in data.lower() or b"<!entity" in data.lower():
                raise SkinError("External SVG entities are not allowed")
            try:
                tree = ET.fromstring(data)
            except ET.ParseError as error:
                raise SkinError("Invalid SVG artwork") from error
            if tree.tag.rsplit("}", 1)[-1] != "svg":
                raise SkinError("Invalid SVG root")
            for index, element in enumerate(tree.iter()):
                if index > 4096 or element.tag.rsplit("}", 1)[-1].lower() in {
                    "script", "foreignobject", "image", "feimage", "style", "animate",
                    "animatemotion", "animatetransform", "set",
                }:
                    raise SkinError("SVG must be static local artwork")
                for key, value in element.attrib.items():
                    name = key.rsplit("}", 1)[-1].lower()
                    if (name.startswith("on") or (name == "href" and not value.startswith("#"))
                            or re.search(r"(?:https?:|file:|data:|javascript:)", value, re.I)
                            or any(not match.strip(" '\"").startswith("#")
                                   for match in re.findall(r"url\((.*?)\)", value, re.I))):
                        raise SkinError("External SVG content is not allowed")
        elif suffix == ".png":
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise SkinError("Invalid PNG artwork")
        elif suffix in (".jpg", ".jpeg"):
            if not data.startswith(b"\xff\xd8\xff"):
                raise SkinError("Invalid JPEG artwork")
        elif suffix == ".webp":
            if not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
                raise SkinError("Invalid WebP artwork")
        else:
            raise SkinError("Unsupported skin artwork")
        return str(path.resolve()), hashlib.sha256(data).hexdigest()

    def _load(self, version):
        # 严格白名单校验 schema、主题、属性和值范围；所有图标先验证，才能构建可应用配置。
        _, raw = self._read(f"skins/{version}.json", MAX_CONFIG_BYTES)
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                              parse_constant=_reject_number)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise SkinError("Invalid skin JSON") from error
        _keys(data, {"schema", "style", "light", "dark"})
        if type(data.get("schema")) is not int or data["schema"] != 1 or data.get("style") != version:
            raise SkinError("Unsupported skin schema or style")
        result = {}
        for mode in ("light", "dark"):
            section = data.get(mode, {})
            _keys(section, {"components", "icons"})
            components, icons = section.get("components", {}), section.get("icons", {})
            # 数据皮肤只接收明确允许的装饰属性。新增一个可配置项时，除了扩展 _PROPS 还需
            # 补上具体类型和取值校验，并确认 _prepare 能在配置被撤回后恢复原值。
            _keys(components, ROLES)
            if type(icons) is not dict or len(icons) > 128:
                raise SkinError("Invalid skin icons")
            for props in components.values():
                _keys(props, _PROPS)
                for key, value in props.items():
                    if key == "border_radius":
                        if (type(value) not in (int, float) or not math.isfinite(value)
                                or not 0 <= value <= 64):
                            raise SkinError("Invalid skin corner radius")
                    elif not isinstance(value, str) or not _COLOR.fullmatch(value):
                        raise SkinError("Invalid skin color")
            artwork = {}
            for key, relative in icons.items():
                if _key(key) != key:
                    raise SkinError("Unknown Flet icon name")
                artwork[key] = self._art(relative)
            result[mode] = {"components": components, "icons": artwork}
        return result

    def _config(self, version):
        if version not in self._configs:
            try:
                self._configs[version] = self._load(version)
                self.last_error = ""
            except (SkinError, OSError) as error:
                self.last_error = str(error)
                self._configs[version] = {"light": _EMPTY_MODE, "dark": _EMPTY_MODE}
        return self._configs[version]

    def icon(self, original: ft.Icon, *, version: str, dark: bool) -> ft.Control:
        """Resolve a classic icon when its existing page is constructed.

        Signed resource updates activate on the next launch. Keep these leaves
        stable during that page's lifetime: navigation may retain and recolor
        them directly. A missing mapping returns the exact original control.
        IconTheme-driven leaves (notably TabBar) stay native so their inherited
        color interpolation is never lost by replacing them with an Image.
        Artwork is an alpha mask tinted exactly like the original explicit color.
        """
        if version != "legacy" or original.color is None:
            return original
        _style(version)
        if type(dark) is not bool:
            raise SkinError("Invalid UI skin mode")
        token = self._config(version)["dark" if dark else "light"]["icons"].get(_key(original.icon))
        if token is None:
            return original
        # Only copy properties common to layout controls; no wrappers, handlers
        # on parent controls, animation objects or theme surfaces are replaced.
        properties = {item.name: getattr(original, item.name)
                      for item in fields(ft.LayoutControl) if not item.name.startswith("_")}
        properties.update(width=original.width or original.size or 24,
                          height=original.height or original.size or 24)
        return ft.Image(src=token[0], fit=ft.BoxFit.CONTAIN, color=original.color,
                        color_blend_mode=ft.BlendMode.SRC_IN, gapless_playback=True,
                        semantics_label=original.semantics_label,
                        exclude_from_semantics=original.semantics_label is None,
                        error_content=original, **properties)

    def bind(self, surface, role, *, version, dark, icon_key=None):
        # 把原始值和最后应用值绑定到控件；同一控件不得由两个皮肤运行时共同管理。
        _style(version)
        if role not in ROLES or type(dark) is not bool:
            raise SkinError("Invalid UI skin binding")
        binding = getattr(surface, _BINDING, None)
        if binding is not None and binding.owner() is not self:
            raise SkinError("Surface already belongs to another skin runtime")
        if binding is None:
            binding = _Binding(weakref.ref(self), role, version, dark, _key(icon_key))
            setattr(surface, _BINDING, binding)
            self._surfaces[id(surface)] = surface
        else:
            binding.role, binding.version, binding.dark = role, version, dark
            binding.icon_key = _key(icon_key)
        self._commit([self._prepare(surface, binding, self._config(version), dark)])
        return surface

    def _prepare(self, surface, binding, config, dark):
        # 先生成变更计划，不立即写控件；若业务层已改动同一属性，更新基线而非恢复陈旧值。
        mode = config["dark" if dark else "light"]
        props = mode["components"].get(binding.role, {})
        desired = {("border" if key == "border_color" else key): value for key, value in props.items()}
        baseline, applied = dict(binding.baseline), dict(binding.applied)
        changes = []
        for name in applied.keys() | desired.keys():
            current = getattr(surface, name)
            if name in desired:
                if name not in baseline or current != applied.get(name):
                    baseline[name] = copy.deepcopy(current)
                value = (_tint_border(current, desired[name]) if name == "border" else desired[name])
                applied[name] = copy.deepcopy(value)
            else:
                previous = baseline.pop(name)
                value = previous if current == applied[name] else current
                applied.pop(name)
            if current != value:
                changes.append((surface, name, current, value))
        original, current_art = binding.original_art, binding.current_art
        art_token = mode["icons"].get(binding.icon_key) if binding.role == "icon_button" else None
        content = getattr(surface, "content", None)
        if art_token:
            art_path, art_hash = art_token
            # 记录真实图标作为移除装饰时的还原目标。如果业务已经把播放图标切成暂停，
            # 下一次换肤应保留新的暂停图标，不能用首次绑定时的旧图标覆盖它。
            if content is not current_art and isinstance(content, (ft.Icon, ft.Image)):
                original, current_art = content, None
            if original is None and isinstance(content, (ft.Icon, ft.Image)):
                original = content
            if original is not None and (current_art is None or binding.art_token != art_token):
                size = getattr(original, "size", None) or 21
                source = art_path
                # Explicit in-place artwork reload must bypass Flutter's path
                # image cache. New signed release directories need no bypass.
                if (binding.art_token and binding.art_token != art_token
                        and binding.art_token[0] == art_path):
                    _, source = self._read("skins/" + str(Path(art_path).relative_to(
                        Path(self._asset("skins")).resolve())).replace("\\", "/"), MAX_ART_BYTES)
                    if hashlib.sha256(source).hexdigest() != art_hash:
                        raise SkinError("Skin artwork changed while loading")
                replacement = ft.Image(src=source, fit=ft.BoxFit.CONTAIN,
                    width=getattr(original, "width", None) or size,
                    height=getattr(original, "height", None) or size,
                    color=getattr(original, "color", None) if binding.version == "legacy" else None,
                    color_blend_mode=ft.BlendMode.SRC_IN if binding.version == "legacy" else None,
                    gapless_playback=True, exclude_from_semantics=True,
                    error_content=original)
                changes.append((surface, "content", content, replacement))
                current_art = replacement
        elif current_art is not None:
            if content is current_art:
                changes.append((surface, "content", content, original))
            original, current_art = None, None
        return (surface, binding, baseline, applied, original, current_art, art_token, dark, changes)

    @staticmethod
    def _commit(plans):
        # 顺序应用全部计划，任一设置失败则反向恢复已改属性；绑定状态仅在控件提交成功后更新。
        completed = []
        try:
            for plan in plans:
                for control, name, old, new in plan[-1]:
                    setattr(control, name, new)
                    completed.append((control, name, old))
        except Exception:
            for control, name, old in reversed(completed):
                setattr(control, name, old)
            raise
        changed = []
        for surface, binding, baseline, applied, original, current_art, art_token, dark, changes in plans:
            binding.baseline, binding.applied = baseline, applied
            binding.original_art, binding.current_art, binding.dark = original, current_art, dark
            binding.art_token = art_token
            if changes:
                changed.append(surface)
        return changed

    def reapply(self, surface):
        binding = getattr(surface, _BINDING, None)
        if binding is not None and binding.owner() is self:
            self._commit([self._prepare(surface, binding, self._config(binding.version), binding.dark)])
        return surface

    def reload(self, version, dark):
        # 完整验证与计划成功后才替换缓存；刷新失败保留上一份有效外观并返回空变更列表。
        _style(version)
        if type(dark) is not bool:
            raise SkinError("Invalid UI skin mode")
        try:
            config = self._load(version)
            plans = [self._prepare(surface, getattr(surface, _BINDING), config, dark)
                     for surface in list(self._surfaces.values())
                     if getattr(surface, _BINDING).version == version]
            changed = self._commit(plans)
        except (SkinError, OSError, TypeError, ValueError, AttributeError, RuntimeError) as error:
            self.last_error = str(error)
            return []
        self._configs[version] = config
        self.last_error = ""
        return changed
