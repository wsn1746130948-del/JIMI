"""Bounded, reversible function appearance effects and account-isolated storage.

This module validates capabilities, not visual controls. The mobile host renders
the four override attributes and can restore them without changing saved themes.
Only a verified opening descriptor and native-granted session may call dispatch.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import struct
import threading
import zlib

from jimi_function_access import FunctionAccessError
from jimi_functions_protocol import package_path
from jimi_update_client import atomic_json

STORAGE_LIMIT = 64 * 1024
VALUE_LIMIT = 32 * 1024
_ATTRIBUTES = {
    "ui.appearance.write": "_function_appearance_override",
    "ui.motion.write": "_function_motion_override",
    "ui.decorate": "_function_decoration",
    "pet.show": "_function_pet",
}


def _image_limits(width, height, frames=1):
    if not 0 < width * height * frames <= 4_000_000 or not 1 <= frames <= 240:
        raise ValueError("image pixel budget")
    return width, height, frames


def _image_preflight(data):
    """Bound raster headers/frames using stdlib; Flutter performs actual decode.

    Parse complete chunk/segment boundaries, rather than trusting extension or
    the first dimension field. No image decoder dependency enters the APK.
    Animated formats are charged for their whole canvas per frame, matching
    composited-frame allocation instead of only tiny changed rectangles.
    """
    if not 0 < len(data) <= 2 * 1024 * 1024:
        raise ValueError("image byte budget")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        offset, width, height, frames, controls = 8, 0, 0, 1, 0
        seen_data = seen_end = animated = False
        next_sequence = 0
        inflater, decoded, decoded_limit = None, 0, 0
        def finish_stream():
            if inflater is not None and (not inflater.eof or inflater.unused_data):
                raise ValueError("incomplete png pixels")
        def feed_pixels(payload):
            nonlocal inflater, decoded
            if inflater is None:
                inflater = zlib.decompressobj()
            try:
                while payload:
                    chunk = inflater.decompress(payload, min(65536, decoded_limit-decoded+1))
                    decoded += len(chunk)
                    if decoded > decoded_limit or inflater.unused_data:
                        raise ValueError("png decompression budget")
                    payload = inflater.unconsumed_tail
            except zlib.error as exc:
                raise ValueError("png compressed pixels") from exc
        while offset < len(data):
            if offset + 12 > len(data):
                raise ValueError("truncated png chunk")
            size = int.from_bytes(data[offset:offset+4], "big")
            kind = data[offset+4:offset+8]
            end = offset + 12 + size
            if end > len(data) or zlib.crc32(data[offset+4:end-4]) != int.from_bytes(data[end-4:end], "big"):
                raise ValueError("png chunk checksum")
            payload = data[offset+8:end-4]
            if offset == 8 and kind != b"IHDR":
                raise ValueError("missing png header")
            if kind == b"IHDR":
                if width or size != 13:
                    raise ValueError("png header")
                width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB",payload)
                depths = {0:{1,2,4,8,16},2:{8,16},3:{1,2,4,8},4:{8,16},6:{8,16}}
                if depth not in depths.get(color,set()) or compression or filtering or interlace not in (0,1):
                    raise ValueError("png encoding")
                _image_limits(width,height)
                # At most RGBA16 plus all Adam7 row filters. Stream-discard
                # output in 64 KiB pieces instead of materializing a bitmap.
                decoded_limit = width*height*8 + height*7 + 128
            elif kind == b"acTL":
                if animated or seen_data or size != 8:
                    raise ValueError("apng control")
                animated = True
                frames = int.from_bytes(payload[:4],"big")
                _image_limits(width,height,frames)
            elif kind == b"fcTL":
                if (not animated or size != 26 or int.from_bytes(payload[:4],"big") != next_sequence
                        or payload[24] > 2 or payload[25] > 1 or (controls and inflater is None)):
                    raise ValueError("apng frame")
                next_sequence += 1
                fw,fh,x,y = struct.unpack(">IIII",payload[4:20])
                if not fw or not fh or x+fw>width or y+fh>height:
                    raise ValueError("apng frame bounds")
                finish_stream()
                inflater, decoded, decoded_limit = None, 0, fw*fh*8 + fh*7 + 128
                controls += 1
            elif kind == b"fdAT":
                if (not animated or size < 5 or not controls
                        or int.from_bytes(payload[:4],"big") != next_sequence):
                    raise ValueError("apng frame data")
                next_sequence += 1
                feed_pixels(payload[4:])
            elif kind == b"IDAT":
                seen_data = seen_data or size > 0
                feed_pixels(payload)
            elif kind == b"IEND":
                if size or end != len(data) or (animated and inflater is None):
                    raise ValueError("png trailer")
                finish_stream()
                seen_end = True
            offset = end
        if not seen_data or not seen_end or (animated and controls != frames):
            raise ValueError("incomplete png")
        return _image_limits(width,height,frames)
    if data[:6] in (b"GIF87a",b"GIF89a"):
        if len(data) < 14:
            raise ValueError("gif header")
        width,height = struct.unpack("<HH",data[6:10])
        _image_limits(width,height)
        offset = 13 + (3 * (1 << ((data[10] & 7)+1)) if data[10]&128 else 0)
        frames = 0
        def blocks(position):
            while position < len(data):
                size = data[position]
                position += 1
                if not size:
                    return position
                position += size
                if position > len(data):
                    break
            raise ValueError("truncated gif sub-block")
        while offset < len(data):
            tag = data[offset]
            offset += 1
            if tag == 0x3B:
                if offset != len(data):
                    raise ValueError("gif trailing bytes")
                return _image_limits(width,height,frames)
            if tag == 0x21:
                if offset >= len(data):
                    raise ValueError("gif extension")
                offset = blocks(offset+1)
            elif tag == 0x2C:
                if offset+10 > len(data):
                    raise ValueError("gif image descriptor")
                x,y,fw,fh,flags = struct.unpack("<HHHHB",data[offset:offset+9])
                if not fw or not fh or x+fw>width or y+fh>height:
                    raise ValueError("gif frame bounds")
                offset += 9 + (3 * (1 << ((flags&7)+1)) if flags&128 else 0)
                if offset >= len(data) or not 2 <= data[offset] <= 8:
                    raise ValueError("gif coding")
                offset = blocks(offset+1)
                frames += 1
                _image_limits(width,height,frames)
            else:
                raise ValueError("gif block")
        raise ValueError("missing gif trailer")
    if data[:2] == b"\xff\xd8":
        offset, width, height, scans = 2, 0, 0, 0
        while offset < len(data):
            if data[offset] != 0xFF:
                raise ValueError("jpeg marker")
            while offset < len(data) and data[offset] == 0xFF:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]
            offset += 1
            if marker == 0xD9:
                if offset != len(data) or not scans:
                    raise ValueError("jpeg trailer")
                return _image_limits(width,height)
            if marker in (0,0xD8) or 0xD0 <= marker <= 0xD7 or offset+2>len(data):
                raise ValueError("unexpected jpeg marker")
            size = int.from_bytes(data[offset:offset+2],"big")
            if size < 2 or offset+size > len(data):
                raise ValueError("truncated jpeg segment")
            segment = data[offset+2:offset+size]
            offset += size
            if marker in {0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF}:
                if width or len(segment)<6 or segment[0] not in (8,12,16) or len(segment)!=6+3*segment[5]:
                    raise ValueError("jpeg dimensions")
                height,width = struct.unpack(">HH",segment[1:5])
                _image_limits(width,height)
            elif marker == 0xDA:
                if not width or len(segment)<4 or len(segment)!=4+2*segment[0]:
                    raise ValueError("jpeg scan")
                scans += 1
                while offset<len(data):
                    next_marker = data.find(b"\xff",offset)
                    if next_marker<0 or next_marker+1>=len(data):
                        raise ValueError("truncated jpeg scan")
                    following=data[next_marker+1]
                    if following==0 or 0xD0<=following<=0xD7:
                        offset=next_marker+2
                    else:
                        offset=next_marker
                        break
        raise ValueError("missing jpeg trailer")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        if len(data)<20 or int.from_bytes(data[4:8],"little")+8!=len(data):
            raise ValueError("webp container")
        def chunks(start,end):
            while start<end:
                if start+8>end:
                    raise ValueError("webp chunk header")
                size=int.from_bytes(data[start+4:start+8],"little")
                stop=start+8+size
                if stop+(size&1)>end:
                    raise ValueError("webp chunk length")
                yield data[start:start+4],start+8,stop
                start=stop+(size&1)
        def frame_dimensions(kind,part):
            if kind==b"VP8 " and len(part)>=10 and not part[0]&1 and part[3:6]==b"\x9d\x01\x2a":
                w,h=struct.unpack("<HH",part[6:10]); return w&0x3FFF,h&0x3FFF
            if kind==b"VP8L" and len(part)>=5 and part[0]==0x2F:
                value=int.from_bytes(part[1:5],"little")
                if value>>29: raise ValueError("webp lossless version")
                return (value&0x3FFF)+1,((value>>14)&0x3FFF)+1
            raise ValueError("webp image header")
        width=height=frames=images=0
        animated=anim_header=False
        for kind,start,end in chunks(12,len(data)):
            part=data[start:end]
            if kind==b"VP8X":
                if width or start!=20 or len(part)!=10 or part[0]&0xC1 or part[1:4]!=b"\0\0\0":
                    raise ValueError("webp extended header")
                width=int.from_bytes(part[4:7],"little")+1
                height=int.from_bytes(part[7:10],"little")+1
                animated=bool(part[0]&2)
                _image_limits(width,height)
            elif kind==b"ANIM":
                if not animated or anim_header or len(part)!=6: raise ValueError("webp animation header")
                anim_header=True
            elif kind==b"ANMF":
                if not animated or not anim_header or len(part)<16: raise ValueError("webp frame header")
                x=int.from_bytes(part[:3],"little")*2; y=int.from_bytes(part[3:6],"little")*2
                fw=int.from_bytes(part[6:9],"little")+1; fh=int.from_bytes(part[9:12],"little")+1
                if x+fw>width or y+fh>height or part[15]&0xFC: raise ValueError("webp frame bounds")
                count=0
                for child,a,b in chunks(start+16,end):
                    if child in {b"VP8 ",b"VP8L"}:
                        if frame_dimensions(child,data[a:b])!=(fw,fh): raise ValueError("webp frame dimensions")
                        count+=1
                    elif child!=b"ALPH": raise ValueError("webp frame chunk")
                if count!=1: raise ValueError("webp frame data")
                frames+=1
                _image_limits(width,height,frames)
            elif kind in {b"VP8 ",b"VP8L"}:
                fw,fh=frame_dimensions(kind,part)
                if animated or images or (width and (width,height)!=(fw,fh)): raise ValueError("webp image bounds")
                width,height,images=fw,fh,1
        if animated:
            return _image_limits(width,height,frames)
        if images==1:
            return _image_limits(width,height)
    raise ValueError("unsupported or incomplete image")


def _invalid(message="接口参数不受支持"):
    raise FunctionAccessError("INVALID_ARGUMENTS", message)


def _fields(value, allowed, *, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or not set(required) <= set(value):
        _invalid()


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        _invalid("数值超过此接口允许的范围")
    return value


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        _invalid("颜色需为 #RRGGBB")
    return value.upper()


def _json_value(value):
    # Bound nesting and nodes before serialization: no executable objects,
    # non-finite floats, unbounded nested graphs, or host object serialization.
    stack, count = [(value, 0)], 0
    while stack:
        item, depth = stack.pop()
        count += 1
        if depth > 16 or count > 4096:
            _invalid("存储内容层级或数量过多")
        if item is None or type(item) in (bool, str):
            continue
        if type(item) is int:
            if item.bit_length() > 64:
                _invalid("整数超出存储范围")
        elif type(item) is float:
            if not math.isfinite(item):
                _invalid("不能保存非有限数值")
        elif type(item) is list:
            if len(item) > 4096:
                _invalid("存储内容数量过多")
            stack.extend((v, depth + 1) for v in item)
        elif type(item) is dict:
            if len(item) > 4096 or any(type(k) is not str or len(k) > 256 for k in item):
                _invalid("存储对象键无效")
            stack.extend((v, depth + 1) for v in item.values())
        else:
            _invalid("仅可保存 JSON 数据")
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(raw.encode("utf8")) > VALUE_LIMIT:
        _invalid("单项存储不能超过 32 KB")
    return json.loads(raw)


class FunctionEffects:
    """One visible override of each kind; no retained webviews or timers."""
    # 效果通过 _ATTRIBUTES 映射到宿主的临时属性，原来保存的主题设置保持不变。
    # 每类效果只记录最后一次设置者。若 A 和 B 先后设置桌宠，撤销 A 的权限时
    # 不应移除 B 的桌宠。新增效果要成对实现 _set 和 restore，并提供合适的空值。
    def __init__(self, ui):
        self.ui = ui
        self._owners = {}
        self._scope = ui._cache_scope()
        self._lock = threading.RLock()

    def _refresh(self):
        refresh = getattr(self.ui, "_refresh_function_effects", None)
        if callable(refresh):
            refresh()

    def restore(self, permission=None, function_id=None):
        """Remove only matching active overrides; other tools remain intact."""
        changed = False
        for candidate, attribute in _ATTRIBUTES.items():
            owner = self._owners.get(candidate)
            if (owner is not None and (permission is None or permission == candidate)
                    and (function_id is None or function_id == owner[1])):
                setattr(self.ui, attribute, {} if candidate in {"ui.appearance.write", "ui.motion.write"} else None)
                self._owners.pop(candidate, None)
                changed = True
        if changed:
            self._refresh()

    def close(self):
        self.restore()

    def _set(self, session, permission, value):
        self._owners[permission] = (session.scope, session.function_id, session.package_digest)
        setattr(self.ui, _ATTRIBUTES[permission], value)
        self._refresh()

    def dispatch(self, session, opening, method, params, granted):
        session.check(method, granted)
        if self._scope != session.scope:
            self.restore()
            self._scope = session.scope
        if (not isinstance(opening, dict) or opening.get("id") != session.function_id
                or opening.get("sha256") != session.package_digest):
            raise FunctionAccessError("INVALID_MANIFEST", "功能包身份已改变，请重新打开")
        params = {} if params is None else params
        if not isinstance(params, dict):
            _invalid("接口参数必须为对象")
        if method == "ui.appearance.get":
            _fields(params, ())
            override = getattr(self.ui, "_function_appearance_override", {}) or {}
            return {"style": self.ui.ui_version, "dark": bool(self.ui.dark),
                    "accent": override.get("accent", self.ui.palette.accent),
                    "components": json.loads(json.dumps(override.get("components", {})))}
        if method == "ui.appearance.set":
            _fields(params, ("accent", "components"))
            if not params:
                _invalid("请指定要修改的颜色或组件")
            value = {}
            if "accent" in params:
                value["accent"] = _color(params["accent"])
            if "components" in params:
                _fields(params["components"], ("card", "icon_button", "primary_button"))
                value["components"] = {}
                for name, component in params["components"].items():
                    _fields(component, ("bgcolor", "border_radius"))
                    value["components"][name] = {}
                    if "bgcolor" in component:
                        value["components"][name]["bgcolor"] = _color(component["bgcolor"])
                    if "border_radius" in component:
                        value["components"][name]["border_radius"] = _number(component["border_radius"], 0, 64)
            self._set(session, "ui.appearance.write", value)
        elif method == "ui.motion.set":
            _fields(params, ("duration_ms", "curve"), required=("duration_ms", "curve"))
            duration = _number(params["duration_ms"], 80, 600)
            if params["curve"] not in ("easeOutCubic", "easeOutQuart", "linear"):
                _invalid("动画曲线不受支持")
            self._set(session, "ui.motion.write", {"duration_ms": duration, "curve": params["curve"]})
        elif method in {"ui.decorate.set", "pet.show"}:
            is_pet = method == "pet.show"
            allowed = ("asset", "width", "height") if is_pet else ("asset", "slot", "width", "height", "opacity")
            _fields(params, allowed, required=("asset",))
            value = {"src": self._asset(opening, params["asset"]),
                     "width": _number(params.get("width", 64), 32 if is_pet else 24, 128),
                     "height": _number(params.get("height", 64), 32 if is_pet else 24, 128)}
            if not is_pet:
                slot = params.get("slot", "top_right")
                if slot not in ("top_left", "top_right", "bottom_left", "bottom_right"):
                    _invalid("装饰位置不受支持")
                value.update(slot=slot, opacity=_number(params.get("opacity", 1), .1, 1))
            session.check(method, granted)  # Image inspection can take measurable time.
            self._set(session, "pet.show" if is_pet else "ui.decorate", value)
        elif method in {"ui.appearance.reset", "ui.motion.reset", "ui.decorate.clear", "pet.hide"}:
            _fields(params, ())
            permission = {"ui.appearance.reset": "ui.appearance.write", "ui.motion.reset": "ui.motion.write",
                          "ui.decorate.clear": "ui.decorate", "pet.hide": "pet.show"}[method]
            self.restore(permission, session.function_id)
        elif method.startswith("storage."):
            return self._storage(session, method, params, granted)
        else:
            raise FunctionAccessError("METHOD_NOT_SUPPORTED", "此操作不属于外观或独立存储接口")
        return {"ok": True}

    def _asset(self, opening, asset):
        # 装饰或桌宠可能长时间留在界面上。文件大小限制控制读取成本，
        # _image_preflight 另查像素与动画帧开销，避免压缩后很小的图片解码占用过高。
        try:
            relative = package_path(asset)
            root = Path(opening["root"])
            path = root / relative
            if (root.is_symlink() or not path.resolve().is_relative_to(root.resolve())
                    or any(p.is_symlink() for p in [path, *path.parents] if p != root.parent)
                    or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
                    or not path.is_file() or not 0 < path.stat().st_size <= 2 * 1024 * 1024):
                _invalid("装饰只能使用功能包内不超过 2 MB 的图片")
            with path.open("rb") as stream:
                _image_preflight(stream.read(2 * 1024 * 1024 + 1))
            return str(path.resolve())
        except FunctionAccessError:
            raise
        except (OSError, ValueError, KeyError, struct.error) as exc:
            raise FunctionAccessError("INVALID_ARGUMENTS", "图片无效或不属于已验证的功能包") from exc

    def _storage_path(self, session):
        # No caller supplied path is used. Scope/id/digest have already been
        # frozen by the verified function session, and every directory is checked.
        if not re.fullmatch(r"[a-f0-9]{64}", session.scope):
            raise FunctionAccessError("SESSION_REVOKED", "账号存储范围无效")
        root = Path(self.ui.store.root).resolve()
        path = root / "function_storage" / session.scope / session.function_id / session.package_digest / "state.json"
        if not path.resolve().is_relative_to(root) or any(p.is_symlink() for p in [path, *path.parents] if p != root.parent):
            raise FunctionAccessError("STORAGE_UNAVAILABLE", "功能独立存储不可用")
        return path

    def _storage(self, session, method, params, granted):
        # 所有键共用当前账号、功能 ID 和包摘要下的 state.json。对同一个 ID 换包后，
        # 摘要会发生变化。排查“升级后看不到旧配置”时先区分包隔离和写入失败。
        _fields(params, ("key", "value") if method == "storage.set" else ("key",),
                required=("key", "value") if method == "storage.set" else ("key",))
        key = params["key"]
        if not isinstance(key, str) or not 1 <= len(key) <= 64 or any(ord(c) < 32 for c in key):
            _invalid("存储键需为 1 到 64 个可见字符")
        value = _json_value(params["value"]) if method == "storage.set" else None
        with self._lock:
            path = self._storage_path(session)
            try:
                if path.exists():
                    if path.stat().st_size > STORAGE_LIMIT:
                        raise FunctionAccessError("STORAGE_UNAVAILABLE", "功能存储已损坏或超过限制")
                    state = json.loads(path.read_text(encoding="utf8"))
                    if not isinstance(state, dict) or len(state) > 32:
                        raise FunctionAccessError("STORAGE_UNAVAILABLE", "功能存储格式无效")
                else:
                    state = {}
                session.check(method, granted)
                if method == "storage.get":
                    return {"value": _json_value(state[key]) if key in state else None}
                if method == "storage.set":
                    state[key] = value
                elif method == "storage.remove":
                    state.pop(key, None)
                else:
                    raise FunctionAccessError("METHOD_NOT_SUPPORTED", "独立存储操作不受支持")
                # Match atomic_json's formatting to bound actual persisted bytes.
                size = len(json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf8"))
                if len(state) > 32 or size > STORAGE_LIMIT:
                    raise FunctionAccessError("STORAGE_LIMIT", "每个功能最多保存 32 项、合计 64 KB")
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_json(path, state)
            except (OSError, json.JSONDecodeError, UnicodeError) as exc:
                raise FunctionAccessError("STORAGE_UNAVAILABLE", "功能独立存储暂时不可用") from exc
        return {"ok": True}
