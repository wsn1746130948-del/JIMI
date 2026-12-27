"""Capability effects use disposable assets, accounts and storage on D: only."""
from pathlib import Path
from types import SimpleNamespace
import json
import builtins
import io
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image

from jimi_function_access import FunctionAccessError, FunctionSession
from jimi_function_effects import FunctionEffects, _image_preflight
from jimi_functions_protocol import FUNCTION_PERMISSIONS


class FunctionEffectsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "build")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.scope = "a" * 64
        self.refreshes = 0
        self.ui = SimpleNamespace(_cache_scope=lambda:self.scope, phone="fixture",
            api=SimpleNamespace(base_url="https://example.invalid"), session={}, _stopped=False,
            store=SimpleNamespace(root=self.root / "store"), ui_version="legacy", dark=False,
            palette=SimpleNamespace(accent="#112233"), _refresh_function_effects=self.refresh,
            _function_appearance_override={}, _function_motion_override={},
            _function_pet=None, _function_decoration=None)
        self.package = self.root / "package"
        self.package.mkdir()
        Image.new("RGBA", (32,32), (20,40,60,255)).save(self.package / "pet.png")
        self.effects = FunctionEffects(self.ui)
        self.session, self.opening = self.new_session()

    def refresh(self):
        self.refreshes += 1

    def new_session(self, identifier="example", digest="c"*64):
        session = FunctionSession(self.ui, function_id=identifier, package_digest=digest,
                                  permissions=list(FUNCTION_PERMISSIONS))
        opening = {"id":identifier,"sha256":digest,"root":str(self.package)}
        return session, opening

    def call(self, method, params=None, *, granted=None):
        return self.effects.dispatch(self.session,self.opening,method,params,
            list(FUNCTION_PERMISSIONS) if granted is None else granted)

    def test_permission_and_signed_identity_checked_before_mutation(self):
        with self.assertRaises(FunctionAccessError):
            self.call("ui.appearance.set",{"accent":"#ABCDEF"},granted=[])
        self.opening["sha256"]="e"*64
        with self.assertRaises(FunctionAccessError):
            self.call("ui.appearance.set",{"accent":"#ABCDEF"})
        self.assertEqual(self.ui._function_appearance_override,{})
        self.assertEqual(self.refreshes,0)

    def test_appearance_allowlist_is_reversible_and_does_not_expose_saved_paths(self):
        self.assertEqual(self.call("ui.appearance.get"),
            {"style":"legacy","dark":False,"accent":"#112233","components":{}})
        result=self.call("ui.appearance.set",{"accent":"#abcdef",
            "components":{"card":{"bgcolor":"#FFFFFF","border_radius":24}}})
        self.assertEqual(result,{"ok":True})
        self.assertEqual(self.call("ui.appearance.get")["accent"],"#ABCDEF")
        for invalid in ({"wallpaper":"/private"},{"accent":"red"},
                        {"components":{"password_dialog":{}}},{"components":{"card":{"border_radius":65}}}):
            with self.subTest(invalid=invalid), self.assertRaises(FunctionAccessError):
                self.call("ui.appearance.set",invalid)
        self.call("ui.appearance.reset")
        self.assertEqual(self.ui._function_appearance_override,{})

    def test_motion_and_lifetime_are_scoped_not_retained_by_closed_webview(self):
        self.call("ui.motion.set",{"duration_ms":200,"curve":"easeOutCubic"})
        self.session.close()
        self.assertEqual(self.ui._function_motion_override["duration_ms"],200)
        for invalid in ({"duration_ms":20,"curve":"linear"},{"duration_ms":200,"curve":"eval(...)"},
                        {"duration_ms":200,"curve":"linear","script":"bad"}):
            self.session,self.opening=self.new_session()
            with self.subTest(invalid=invalid), self.assertRaises(FunctionAccessError):
                self.call("ui.motion.set",invalid)
        self.effects.restore(permission="ui.motion.write",function_id="other")
        self.assertTrue(self.ui._function_motion_override)
        self.effects.restore(permission="ui.motion.write",function_id="example")
        self.assertEqual(self.ui._function_motion_override,{})

    def test_restoring_one_function_keeps_other_function_effect(self):
        self.call("ui.appearance.set",{"accent":"#ABCDEF"})
        self.session,self.opening=self.new_session("different")
        self.call("pet.show",{"asset":"pet.png"})
        self.effects.restore(function_id="example")
        self.assertEqual(self.ui._function_appearance_override,{})
        self.assertIsNotNone(self.ui._function_pet)
        self.effects.close()
        self.assertIsNone(self.ui._function_pet)

    def test_verified_image_only_and_pixel_budget(self):
        self.call("ui.decorate.set",{"asset":"pet.png","slot":"bottom_left","opacity":.5})
        value=self.ui._function_decoration
        self.assertEqual(Path(value["src"]),self.package / "pet.png")
        self.assertEqual(value["slot"],"bottom_left")
        (self.package / "fake.png").write_text("not an image",encoding="utf8")
        Image.new("RGB",(2100,2000),(0,0,0)).save(self.package / "large.png")
        for path in ("../pet.png","https://example.invalid/pet.png","fake.png","large.png"):
            with self.subTest(path=path),self.assertRaises(FunctionAccessError):
                self.call("pet.show",{"asset":path})
        self.assertIsNone(self.ui._function_pet)

    def test_standard_library_preflight_accepts_real_raster_formats_and_animations(self):
        frames=[Image.new("RGB",(24,20),color) for color in ("red","green","blue")]
        for fmt in ("PNG","JPEG","GIF","WEBP"):
            with self.subTest(format=fmt):
                output=io.BytesIO()
                frames[0].save(output,format=fmt)
                data=output.getvalue()
                self.assertEqual(_image_preflight(data),(24,20,1))
                with self.assertRaises(ValueError):
                    _image_preflight(data[:-1])
                if fmt != "JPEG":
                    output=io.BytesIO()
                    frames[0].save(output,format=fmt,save_all=True,append_images=frames[1:],
                                   duration=60,loop=0)
                    self.assertEqual(_image_preflight(output.getvalue()),(24,20,3))

    def test_image_header_pixel_frame_and_corruption_limits_are_enforced_without_decoder(self):
        png=bytearray((self.package / "pet.png").read_bytes())
        png[16:24]=struct.pack(">II",4000,4000)
        png[29:33]=struct.pack(">I",zlib.crc32(png[12:29]))
        with self.assertRaises(ValueError):
            _image_preflight(bytes(png))
        png=bytearray((self.package / "pet.png").read_bytes())
        png[28]^=1
        with self.assertRaises(ValueError):
            _image_preflight(bytes(png))
        # Tiny dimensions must not hide a giant DEFLATE stream with valid CRCs.
        original=(self.package / "pet.png").read_bytes()
        pixels=zlib.compress(b"\0"*200000)
        chunk=b"IDAT"+pixels
        bomb=(original[:33]+struct.pack(">I",len(pixels))+chunk+
              struct.pack(">I",zlib.crc32(chunk))+original[-12:])
        with self.assertRaises(ValueError):
            _image_preflight(bomb)
        frames=[Image.new("RGB",(2,2),(index,0,0)) for index in range(241)]
        for fmt in ("GIF","WEBP","PNG"):
            with self.subTest(format=fmt):
                output=io.BytesIO()
                frames[0].save(output,format=fmt,save_all=True,append_images=frames[1:],
                               duration=20,loop=0,lossless=True)
                with self.assertRaises(ValueError):
                    _image_preflight(output.getvalue())
        with self.assertRaises(ValueError):
            _image_preflight(b"<svg width='1' height='1'></svg>")

    def test_mobile_asset_validation_does_not_import_pillow(self):
        original=builtins.__import__
        def importer(name,*args,**kwargs):
            if name=="PIL" or name.startswith("PIL."):
                raise ImportError("Pillow is deliberately absent from the APK")
            return original(name,*args,**kwargs)
        with patch("builtins.__import__",side_effect=importer):
            self.call("pet.show",{"asset":"pet.png"})
        self.assertEqual(self.ui._function_pet["src"],str((self.package / "pet.png").resolve()))

    def test_storage_bound_to_account_function_and_digest_and_persists(self):
        self.assertEqual(self.call("storage.get",{"key":"theme"}),{"value":None})
        self.call("storage.set",{"key":"theme","value":{"accent":"blue"}})
        self.effects=FunctionEffects(self.ui)
        self.assertEqual(self.call("storage.get",{"key":"theme"}),{"value":{"accent":"blue"}})
        self.session,self.opening=self.new_session(digest="d"*64)
        self.assertIsNone(self.call("storage.get",{"key":"theme"})["value"])
        self.session,self.opening=self.new_session("other")
        self.assertIsNone(self.call("storage.get",{"key":"theme"})["value"])
        self.scope="b"*64
        self.session,self.opening=self.new_session()
        self.assertIsNone(self.call("storage.get",{"key":"theme"})["value"])
        self.scope="a"*64
        self.session,self.opening=self.new_session()
        self.call("storage.remove",{"key":"theme"})
        self.assertIsNone(self.call("storage.get",{"key":"theme"})["value"])

    def test_storage_quota_failure_preserves_existing_values(self):
        self.call("storage.set",{"key":"one","value":"x"*32000})
        self.call("storage.set",{"key":"two","value":"y"*32000})
        with self.assertRaises(FunctionAccessError) as found:
            self.call("storage.set",{"key":"three","value":"z"*2000})
        self.assertEqual(found.exception.code,"STORAGE_LIMIT")
        self.assertEqual(len(self.call("storage.get",{"key":"one"})["value"]),32000)
        state=next((self.ui.store.root / "function_storage").rglob("state.json"))
        self.assertLessEqual(state.stat().st_size,65536)
        self.assertNotIn("three",json.loads(state.read_text(encoding="utf8")))
        for value in (float("inf"),{"nested":object()},"x"*33000):
            with self.subTest(value=type(value).__name__), self.assertRaises(FunctionAccessError):
                self.call("storage.set",{"key":"invalid","value":value})

    def test_storage_denial_and_stale_session_never_writes(self):
        with self.assertRaises(FunctionAccessError):
            self.call("storage.set",{"key":"secret","value":1},granted=["storage.read"])
        self.scope="b"*64
        with self.assertRaises(FunctionAccessError):
            self.call("storage.set",{"key":"secret","value":1})
        self.assertFalse(self.ui.store.root.exists())


if __name__ == "__main__":
    unittest.main()
