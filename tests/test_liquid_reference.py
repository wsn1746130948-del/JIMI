# 测试阅读说明：本文件覆盖“液态玻璃上游效果参数映射”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline contracts for the Kyant optical port and native capability gate.

The scalar shader expression is evaluated from the actual GLSL source. Startup
tests use the existing inert Flet transport; no client, account, server or AI
request is started. Runtime data stays in a temporary directory on D:.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import json
import math
import re
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_ui_versions import FakePage, app, ft, labels, walk


REPOSITORY = Path(__file__).resolve().parents[1]
EXTENSION = REPOSITORY / "extensions" / "jimi-liquid-glass"
NATIVE_SOURCE = EXTENSION / "src" / "flutter" / "jimi_liquid_glass"
REFERENCE_COMMIT = "65ab177e90e5c1d8c62e70cf7755841982da65f6"


def function_body(source: str, name: str) -> str:
    """Read one source function without confusing nested GLSL braces."""
    match = re.search(r"\b" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if match is None:
        raise AssertionError(f"Missing native shader function {name}")
    start, depth = match.end(), 1
    for index in range(start, len(source)):
        depth += (source[index] == "{") - (source[index] == "}")
        if depth == 0:
            return source[start:index]
    raise AssertionError(f"Unclosed shader function {name}")


def scalar_expression(expression: str, *, extra_functions=None, **values: float) -> float:
    """Evaluate arithmetic-only GLSL scalars, never arbitrary source code."""
    functions = {"sqrt": math.sqrt, "abs": abs, "min": min, "max": max,
                 "clamp": lambda value, low, high: max(low, min(value, high))}
    functions.update(extra_functions or {})
    tree = ast.parse("(" + expression.strip() + ")", mode="eval")
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub,
               ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub, ast.Constant,
               ast.Name, ast.Load, ast.Call)
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise AssertionError(f"Unsupported shader scalar syntax: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in values and node.id not in functions:
            raise AssertionError(f"Unexpected scalar variable: {node.id}")
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name)
                                        or node.func.id not in functions):
            raise AssertionError("Unexpected scalar function")
    return float(eval(compile(tree, "<liquid scalar>", "eval"),
                      {"__builtins__": {}}, {**functions, **values}))


def split_arguments(expression: str) -> list[str]:
    arguments, start, depth = [], 0, 0
    for index, char in enumerate(expression):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append(expression[start:index].strip())
            start = index + 1
    arguments.append(expression[start:].strip())
    return arguments


class LiquidShaderReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shader_path = NATIVE_SOURCE / "shaders" / "liquid.frag"
        if not cls.shader_path.is_file():
            raise AssertionError("The registered native liquid.frag source must exist")
        cls.shader = cls.shader_path.read_text(encoding="utf-8")

    def circle_map(self, x: float) -> float:
        body = function_body(self.shader, "circleMap")
        returned = re.search(r"\breturn\s+([^;]+);", body)
        self.assertIsNotNone(returned)
        return scalar_expression(returned.group(1), x=x)

    def test_actual_shader_has_reference_circular_edge_profile(self):
        for x, expected in ((0.0, 0.0), (0.5, 0.1339745962155614),
                            (0.75, 0.3385621722338523), (1.0, 1.0)):
            with self.subTest(x=x):
                self.assertAlmostEqual(self.circle_map(x), expected, places=10)

    def test_refraction_profile_is_convex_and_finite_through_edge(self):
        values = [self.circle_map(index / 100.0) for index in range(101)]
        self.assertTrue(all(math.isfinite(value) for value in values))
        slopes = [right - left for left, right in zip(values, values[1:])]
        self.assertTrue(all(slope >= 0.0 for slope in slopes))
        self.assertTrue(all(right >= left for left, right in zip(slopes, slopes[1:])))

    def test_actual_displacement_uses_negative_amount_and_exact_edge_band(self):
        body = function_body(self.shader, "refractedColor")
        returned = re.search(r"float\s+d\s*=\s*([^;]+);", body)
        self.assertIsNotNone(returned)
        self.assertRegex(body, r"-sd\s*>=\s*u_lensHeight")
        for distance, expected in ((0.0, -24.0), (12.0, -3.215390309173474),
                                   (24.0, 0.0)):
            with self.subTest(distance=distance):
                displacement = scalar_expression(returned.group(1),
                    extra_functions={"circleMap": self.circle_map}, sd=-distance,
                    u_lensHeight=24.0, u_lensAmount=24.0)
                self.assertAlmostEqual(displacement, expected, places=10)

    def test_actual_seven_tap_offsets_and_spectral_weights(self):
        body = function_body(self.shader, "refractedColor")
        names = ("red", "orange", "yellow", "green", "cyan", "blue", "purple")
        offsets = (1.0, 2 / 3, 1 / 3, 0.0, -1 / 3, -2 / 3, -1.0)
        for name, expected in zip(names, offsets):
            assignment = re.search(r"vec4\s+" + name + r"\s*=\s*sampleBackdrop\(([^;]+)\);", body)
            self.assertIsNotNone(assignment, name)
            offset = scalar_expression(assignment.group(1), refractedCoord=0.0,
                                       dispersedCoord=1.0)
            self.assertAlmostEqual(offset, expected, places=12)
        returned = re.search(r"return\s+vec4\((.+)\);", body, re.S)
        self.assertIsNotNone(returned)
        expressions = split_arguments(returned.group(1))
        self.assertEqual(len(expressions), 4)
        expressions = [re.sub(r"\b(" + "|".join(names) + r")\.([rgba])\b",
                               r"\1_\2", expression) for expression in expressions]
        expected_weights = ((2 / 7, 2 / 7, 2 / 7, 0, 0, 0, 1 / 7),
                            (0, 1 / 7, 2 / 7, 2 / 7, 2 / 7, 0, 0),
                            (0, 0, 0, 0, 1 / 3, 1 / 3, 1 / 3),
                            (1 / 7,) * 7)
        # Impulses detect both lost channels and unwanted channel mixing.
        for output, weights in zip(range(4), expected_weights):
            channel = "rgba"[output]
            for name, expected in zip(names, weights):
                inputs = {f"{sample}_{component}": 0.0
                          for sample in names for component in "rgba"}
                inputs[f"{name}_{channel}"] = 1.0
                self.assertAlmostEqual(scalar_expression(expressions[output], **inputs),
                                       expected, places=12)
            white = {f"{sample}_{component}": 1.0
                     for sample in names for component in "rgba"}
            self.assertAlmostEqual(scalar_expression(expressions[output], **white), 1.0)

    def test_actual_dispersion_varies_with_both_centered_axes(self):
        body = function_body(self.shader, "refractedColor")
        assignment = re.search(r"float\s+dispersionIntensity\s*=\s*([^;]+);", body)
        self.assertIsNotNone(assignment)
        expression = assignment.group(1)
        expression = re.sub(r"\b(centeredCoord|halfSize)\.([xy])\b", r"\1_\2", expression)
        for x, y, expected in ((0, 14, 0), (40, 0, 0),
                               (40, 14, 0.25), (-40, 14, -0.25),
                               (80, 28, 1)):
            with self.subTest(x=x, y=y):
                self.assertAlmostEqual(scalar_expression(expression, centeredCoord_x=x,
                    centeredCoord_y=y, halfSize_x=80, halfSize_y=28,
                    u_dispersion=1), expected, places=12)
        self.assertRegex(body, r"dispersedCoord\s*=\s*basis\s*\*\s*\(d\s*\*\s*grad\s*\*\s*dispersionIntensity\)")

    def test_round_rect_gradient_and_curvature_are_present(self):
        sdf = function_body(self.shader, "sdRoundedRect")
        gradient = function_body(self.shader, "gradSdRoundedRect")
        self.assertRegex(sdf, r"length\s*\(\s*max\s*\(")
        self.assertIn("abs(", re.sub(r"\s+", "", sdf))
        self.assertIn("sign(", re.sub(r"\s+", "", gradient))
        self.assertRegex(gradient, r"(?:safeNormalize|normalize)\s*\(")
        if "safeNormalize" in gradient:
            safe = function_body(self.shader, "safeNormalize")
            self.assertRegex(safe, r"value\s*/\s*max\s*\(\s*length\s*\(\s*value\s*\)")
            self.assertRegex(safe, r"0\.0*1\b")
        self.assertRegex(self.shader, r"\b1\.5\b")

    def test_shader_is_registered_and_attribution_is_shipped(self):
        pubspec = NATIVE_SOURCE / "pubspec.yaml"
        self.assertTrue(pubspec.is_file())
        self.assertIn("shaders/liquid.frag", pubspec.read_text(encoding="utf-8"))
        notice_files = [EXTENSION / name for name in ("LICENSE", "README.md", "ATTRIBUTION.md")]
        self.assertTrue(all(path.is_file() for path in notice_files))
        notices = "\n".join(path.read_text(encoding="utf-8") for path in notice_files)
        self.assertIn("Kyant", notices)
        self.assertIn("Apache", notices)
        self.assertIn(REFERENCE_COMMIT, notices)

    def test_shader_input_coordinates_and_vibrancy_follow_reference(self):
        sample = function_body(self.shader, "sampleBackdrop")
        self.assertRegex(sample, r"coord\s*/\s*u_size")
        self.assertIn("IMPELLER_TARGET_OPENGLES", sample)
        self.assertRegex(sample, r"uv\.y\s*=\s*1\.0\s*-\s*uv\.y")
        main = function_body(self.shader, "main")
        self.assertIn("FlutterFragCoord()", main)
        # Vibrancy is evaluated by the input color matrix, before refraction.
        surface = (NATIVE_SOURCE / "lib/src/liquid_surface.dart").read_text(encoding="utf-8")
        filters = function_body(surface, "_cacheInputFilter")
        weights = dict(re.findall(r"final ([rgb]) = ([\d.]+) \* inverse;", filters))
        self.assertEqual(weights, {"r": "0.213", "g": "0.715", "b": "0.072"})
        matrix = re.search(r"ColorFilter\.matrix\(\[([^\]]+)\]", filters)
        self.assertIsNotNone(matrix)
        self.assertEqual([v.strip() for v in matrix.group(1).split(",") if v.strip()],
                         ["r + s", "g", "b", "0", "0", "r", "g + s", "b", "0", "0",
                          "r", "g", "b + s", "0", "0", "0", "0", "0", "1", "0"])
        self.assertIn("compose(outer: blur, inner: inputFilter)", filters)
        self.assertIn("compose(outer: filter, inner: _inputFilter!)", function_body(surface, "paint"))
        self.assertIn("clamp(color.rgb, 0.0, color.a)", main)
        self.assertNotIn("u_press", main)


class LiquidNativeLayerContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = NATIVE_SOURCE
        cls.surface = (cls.source / "lib" / "src" / "liquid_surface.dart").read_text(encoding="utf-8")
        cls.tabs = (cls.source / "lib" / "src" / "liquid_tabs.dart").read_text(encoding="utf-8")

    def test_three_layers_and_reference_lens_dimensions(self):
        markers = ("liquid-tabs-base", "liquid-tabs-blue-map", "liquid-tabs-lens")
        positions = [self.tabs.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))
        self.assertTrue(all(self.tabs.count(marker) == 1 for marker in markers))
        settings = function_body(self.tabs, "_settings")
        # Hydrogen and fully raised Oxygen retain the reference optics. The
        # Home transition scales them down to zero on the opaque dock.
        self.assertIn("widget.expansion?.value.clamp(0.0, 1.0) ?? 1.0", settings)
        for field in ("lensHeight", "lensAmount"):
            self.assertRegex(settings, rf"{field}:\s*\(layer == 0 \? 24 : 24 \* progress\) \* glass")
        self.assertRegex(settings, r"lensHeight:\s*10 \* progress \* glass")
        self.assertRegex(settings, r"lensAmount:\s*14 \* progress \* glass")
        self.assertRegex(settings, r"dispersion:\s*true")
        for layer in range(3):
            self.assertRegex(self.tabs, rf"paintSettings:\s*\(\)\s*=>\s*_settings\({layer},\s*width,\s*ltr\)")
        self.assertRegex(self.tabs, r"\(width\s*-\s*8\)\s*/\s*widget\.labels\.length")

    def test_blue_map_has_its_own_reference_effects_and_whole_column_scale(self):
        base = self.tabs[self.tabs.index("liquid-tabs-base"):self.tabs.index("liquid-tabs-blue-map")]
        blue = self.tabs[self.tabs.index("liquid-tabs-blue-map"):self.tabs.index("liquid-tabs-lens")]
        self.assertIn("_settings(0, width, ltr)", base)
        self.assertIn("_settings(1, width, ltr)", blue)
        settings = function_body(self.tabs, "_settings")
        self.assertIn("samplesBackdrop = glass > 0", settings)
        for pattern in (r"blurRadius:\s*samplesBackdrop \? 8 : 0",
                        r"saturation:\s*samplesBackdrop \? 1\.5 : 1",
                        r"withValues\(alpha:\s*0\.4 \* glass\)",
                        r"highlight:\s*layer == 0\s*\?\s*_navigationEdgeHighlight \* glass\s*:\s*_navigationEdgeHighlight \* progress \* glass"):
            self.assertRegex(settings, pattern)
        self.assertIn("const Color(0xff121212)", settings)
        self.assertIn("const Color(0xfffafafa)", settings)
        self.assertIn("_icons(activeGlyphs, interactive: false)", blue)
        self.assertRegex(self.tabs, r"_LiquidGlyphScale\(\s*scale: \(\) => _glyphScale,\s*visible: \(\) => _glyphTouchesLens\(index\),\s*child: glyphs\[index\]")
        self.assertIn("get _glyphScale => 1 + 0.2 * _press.value.clamp(0.0, 1.0)", self.tabs)
        glyphs = self.tabs[self.tabs.index("_glyphs(Color color)"):
                          self.tabs.index("Widget _icons(")]
        self.assertIn("Column(", glyphs)
        self.assertIn("RepaintBoundary(", glyphs)
        self.assertIn("Icon(icon", glyphs)
        self.assertIn("Text(", glyphs)
        self.assertNotRegex(self.tabs, r"Icon\([^;]*size:\s*23\s*\*")

    def test_navigation_rim_is_soft_without_changing_other_glass_or_refraction(self):
        self.assertRegex(self.tabs, r"const\s+double\s+_navigationEdgeHighlight\s*=\s*0\.12\s*;")
        settings = function_body(self.tabs, "_settings")
        self.assertNotRegex(settings, r"highlight:\s*0\.5")
        self.assertRegex(settings, r"highlight:\s*_navigationEdgeHighlight\s*\*\s*progress")
        self.assertRegex(self.surface, r"this\.highlight\s*=\s*0\.5")
        self.assertRegex(self.surface, r"this\.highlightBlendMode\s*=\s*ui\.BlendMode\.plus")
        self.assertIn("_settings.highlightBlendMode", function_body(self.surface, "_paintHighlight"))
        self.assertEqual(settings.count("highlightBlendMode: BlendMode.srcOver"), 2)

    def test_navigation_map_clip_matches_lens_local_origin_and_deformation(self):
        clip = self.tabs.split("RRect get blueClip {", 1)[1].split("Matrix4 transform(", 1)[0]
        self.assertIn("this.height = 64", self.tabs)
        self.assertIn("Offset(selectedLeft + tabWidth / 2, (height - 8) / 2)", clip)
        self.assertIn("final radius = (height - 8) / 2", clip)
        self.assertIn("Radius.elliptical(radius * sx, radius * sy)", clip)
        transform = function_body(self.tabs, "transform")
        self.assertIn("Offset(tabWidth / 2, (height - 8) / 2)", transform)
        self.assertIn("index == 0 ? 0 : 4", transform)

    def test_selected_capsule_has_constant_outer_shadow_and_separate_black_overlay(self):
        self.assertRegex(self.tabs, r"blurRadius:\s*24\b")
        self.assertRegex(self.tabs, r"offset:\s*(?:const\s+)?Offset\(0,\s*4\)")
        self.assertNotRegex(self.tabs, r"offset:\s*Offset\(0,\s*4\s*\*\s*progress\)")
        lens = function_body(self.tabs, "_settings").split("if (layer == 2)", 1)[1].split("return LiquidSettings(", 2)[1]
        self.assertRegex(lens, r"innerShadow:\s*true")
        self.assertRegex(lens, r"alpha:\s*0\.1\s*\*\s*\(1\s*-\s*progress\)")
        self.assertRegex(lens, r"surfaceOverlayColor:\s*(?:const\s+)?Color\(\s*0xff000000\s*,?\s*\)\.withValues\(alpha:\s*0\.03\s*\*\s*progress\)")

    def test_native_springs_and_settle_gate_preserve_reference_timing(self):
        self.assertRegex(self.tabs, r"double\s+stiffness\s*=\s*1000\b")
        self.assertRegex(self.tabs, r"double\s+dampingRatio\s*=\s*1\b")
        self.assertRegex(self.tabs, r"_scaleX\s*,\s*78\s*/\s*56\s*,\s*stiffness:\s*250\s*,\s*dampingRatio:\s*0\.6")
        self.assertRegex(self.tabs, r"_scaleY\s*,\s*78\s*/\s*56\s*,\s*stiffness:\s*250\s*,\s*dampingRatio:\s*0\.7")
        self.assertIn("SpringDescription.withDampingRatio", self.tabs)
        self.assertIn("Curves.easeOut.transform", self.tabs)
        self.assertRegex(self.tabs, r"0\.025\b")
        self.assertNotRegex(self.tabs, r"details\.delta\.dx\s*/\s*_tabWidth\s*\*\s*60\b")

    def test_live_backdrop_upload_uses_exact_physical_origin_and_column_major_basis(self):
        paint = function_body(self.surface, "paint")
        # Normal paint uses screen coordinates (null ancestor); a cached route
        # paints its optics in the snapshot texture's local coordinate space.
        # 允许参数前有说明注释（源码里解释了冻结场景与实时场景的采样原点差异）。
        self.assertRegex(paint, r"getTransformTo\(\s*(?://[^\n]*\n\s*)*_snapshotOrigin\?\.currentContext\?\.findRenderObject\(\),?\s*\)")
        self.assertRegex(paint, r"globalOrigin\s*=\s*MatrixUtils\.transformPoint\(matrix,\s*Offset\.zero\)")
        self.assertRegex(paint, r"globalOrigin\.dx\s*\*\s*_dpr")
        self.assertRegex(paint, r"globalOrigin\.dy\s*\*\s*_dpr")
        self.assertRegex(paint, r"size\.width\s*\*\s*_dpr")
        self.assertRegex(paint, r"size\.height\s*\*\s*_dpr")
        basis = re.search(r"final\s+basis\s*=\s*\[([^]]+)\]", paint)
        self.assertIsNotNone(basis)
        entries = re.findall(r"matrix\.entry\((\d),\s*(\d)\)", basis.group(1))
        self.assertEqual(entries, [("0", "0"), ("1", "0"), ("0", "1"), ("1", "1")])
        self.assertRegex(paint, r"pixelScale:\s*_dpr\b")
        self.assertRegex(paint, r"basis:\s*basis\b")
        self.assertNotIn("math.sqrt", paint)
        upload = function_body(self.surface, "setUniforms")
        self.assertRegex(upload, r"rect\.height,\s*\.\.\.basis,\s*radii\.topLeft\.x\s*\*\s*pixelScale")
        self.assertRegex(upload, r"shader\.setFloat\(i\s*\+\s*2,\s*values\[i\]\)")
        self.assertIn("ui.ImageFilter.shader", paint)
        self.assertIn("BackdropFilterLayer", paint)
        self.assertNotIn("toImage", paint)
        self.assertRegex(function_body(self.surface, "_cacheInputFilter"), r"0\.57735\s*\+\s*0\.5\s*/\s*_dpr")
        self.assertRegex(self.surface, r"settings\.dispersion\s*\?\s*1(?:\.0)?\s*:\s*0")

    def test_uploaded_basis_and_shader_inverse_round_trip_anisotropic_rotation_at_each_dpr(self):
        shader = (self.source / "shaders" / "liquid.frag").read_text(encoding="utf-8")
        main, lens = function_body(shader, "main"), function_body(shader, "refractedColor")
        self.assertRegex(lens, r"basis\s*=\s*mat2\(u_basis\.xy,\s*u_basis\.zw\)")
        self.assertRegex(main, r"centeredCoord\s*=\s*inverseBasis\s*\*\s*\(coord\s*-\s*u_rect\.xy\)\s*-\s*halfSize")
        self.assertRegex(lens, r"refractedCoord\s*=\s*coord\s*\+\s*basis\s*\*\s*\(d\s*\*\s*grad\)")
        shader_determinant = re.search(r"float\s+determinant\s*=\s*([^;]+);", main)
        shader_inverse = re.search(r"mat2\s+inverseBasis\s*=\s*mat2\(([^;]+)\)\s*/\s*determinant;", main)
        self.assertIsNotNone(shader_determinant)
        self.assertIsNotNone(shader_inverse)
        inverse_terms = split_arguments(shader_inverse.group(1))
        self.assertEqual(len(inverse_terms), 4)
        paint = function_body(self.surface, "paint")
        entry_source = re.search(r"final\s+basis\s*=\s*\[([^]]+)\]", paint).group(1)
        entries = [(int(row), int(column)) for row, column in
                   re.findall(r"matrix\.entry\((\d),\s*(\d)\)", entry_source)]
        determinant = re.search(r"if\s*\(\(([^)]+)\)\.abs\(\)\s*<\s*0\.00001\)\s*return", paint)
        self.assertIsNotNone(determinant, "Singular transform must never reach GLSL inverse")
        # GLSL mat2 takes columns; inverse is its exact adjugate / determinant.
        # Derive all coefficients from the production Dart upload expression.
        matrices = (((1.4, 0), (0, 0.8)),
                    ((0, -0.8), (1.4, 0)),
                    ((-1.4, 0.2), (0.1, 0.8)),
                    ((1.4 * math.cos(0.7), -0.8 * math.sin(0.7)),
                     (1.4 * math.sin(0.7), 0.8 * math.cos(0.7))))
        for matrix in matrices:
            packed = [matrix[row][column] for row, column in entries]
            determinant_expression = re.sub(r"basis\[(\d)\]", r"basis_\1", determinant.group(1))
            det = scalar_expression(determinant_expression,
                                    **{f"basis_{index}": value for index, value in enumerate(packed)})
            self.assertAlmostEqual(det, matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0])
            self.assertGreater(abs(det), 0.00001)
            shader_values = {f"u_basis_{axis}": value for axis, value in zip("xyzw", packed)}
            shader_det = scalar_expression(re.sub(r"u_basis\.([xyzw])", r"u_basis_\1",
                                                   shader_determinant.group(1)), **shader_values)
            self.assertAlmostEqual(shader_det, det)
            inverse_packed = [scalar_expression(re.sub(r"u_basis\.([xyzw])", r"u_basis_\1", term),
                                                 **shader_values) / shader_det
                              for term in inverse_terms]
            a, c, b, d = packed
            e, g, f, h = inverse_packed
            for actual, expected in zip(inverse_packed, (d / det, -c / det, -b / det, a / det)):
                self.assertAlmostEqual(actual, expected)
            for dpr in (1, 2):
                for local in ((0, 0), (5, 28), (80, 28), (160, 56)):
                    with self.subTest(matrix=matrix, dpr=dpr, local=local):
                        x, y = (component * dpr for component in local)
                        origin = (37 * dpr, 61 * dpr)
                        world = (origin[0] + a * x + b * y,
                                 origin[1] + c * x + d * y)
                        dx, dy = world[0] - origin[0], world[1] - origin[1]
                        restored = (e * dx + f * dy, g * dx + h * dy)
                        self.assertAlmostEqual(restored[0] - 80 * dpr, x - 80 * dpr)
                        self.assertAlmostEqual(restored[1] - 28 * dpr, y - 28 * dpr)
                        # Refraction/dispersion displacements follow the same
                        # basis; the source texture itself remains screen-fixed.
                        shift = (-3.0 * dpr, 4.0 * dpr)
                        global_shift = (a * shift[0] + b * shift[1],
                                        c * shift[0] + d * shift[1])
                        local_shift = (e * global_shift[0] + f * global_shift[1],
                                       g * global_shift[0] + h * global_shift[1])
                        self.assertAlmostEqual(local_shift[0], shift[0])
                        self.assertAlmostEqual(local_shift[1], shift[1])

    def test_default_highlight_uses_directional_shader_and_clipped_native_stroke(self):
        highlight = (self.source / "shaders" / "highlight.frag").read_text(encoding="utf-8")
        main = function_body(highlight, "main")
        self.assertRegex(main, r"pow\(abs\(dot\(grad,\s*normal\)\),\s*u_falloff\)")
        self.assertIn("cos(u_angle)", main)
        self.assertIn("sin(u_angle)", main)
        self.assertIn("PaintingStyle.stroke", self.surface)
        self.assertIn("MaskFilter.blur", self.surface)
        self.assertIn("BlendMode.plus", self.surface)
        self.assertIn("clipRRect", self.surface)
        self.assertRegex(self.surface, r"0\.5\s*\*\s*_dpr\)\.ceil")

    def test_effect_stack_keeps_vibrancy_before_blur_before_lens(self):
        paint = function_body(self.surface, "paint")
        cached = function_body(self.surface, "_cacheInputFilter")
        self.assertIn("ui.ColorFilter.matrix", cached)
        self.assertRegex(cached, r"r\s*=\s*0\.213\s*\*\s*inverse")
        self.assertRegex(cached, r"g\s*=\s*0\.715\s*\*\s*inverse")
        self.assertRegex(cached, r"b\s*=\s*0\.072\s*\*\s*inverse")
        self.assertRegex(cached, r"compose\(outer:\s*blur,\s*inner:\s*inputFilter\)")
        self.assertIn("_inputFilter = inputFilter", cached)
        self.assertRegex(paint, r"compose\(outer:\s*filter,\s*inner:\s*_inputFilter!\)")

    def test_inner_shadow_uses_a_finite_difference_and_is_above_highlight(self):
        inner = function_body(self.surface, "_paintInnerShadow")
        paint = function_body(self.surface, "paint")
        self.assertLess(paint.index("_paintHighlight("), paint.index("_paintInnerShadow("))
        # Original mask is original capsule minus its translated copy. A large
        # complement rectangle also blurs black from outside the shape and is
        # not mathematically equivalent to the reference Decal shadow layer.
        self.assertNotRegex(inner, r"addRect\([^;]*inflate")
        self.assertTrue("PathOperation.difference" in inner or "BlendMode.clear" in inner)
        self.assertIn("clipRRect", inner)
        self.assertRegex(inner, r"0\.15\s*\*\s*progress")
        self.assertRegex(inner, r"Offset\(0,\s*8\s*\*\s*progress\)")
        self.assertRegex(inner, r"8\s*\*\s*progress\s*\*\s*0\.57735\s*\+\s*0\.5\s*/\s*_dpr")

    def test_interactive_white_wash_is_between_surface_and_content(self):
        highlight = (self.source / "shaders" / "highlight.frag").read_text(encoding="utf-8")
        main = function_body(highlight, "main")
        self.assertIn("smoothstep", main)
        self.assertRegex(main, r"u_pointerRadius\s*\*\s*0\.5")
        self.assertRegex(main, r"0\.08\s*\*\s*u_press")
        self.assertRegex(main, r"0\.15\s*\*\s*u_press\s*\*\s*glow")
        self.assertRegex(main, r"fragColor\s*=\s*vec4\(alpha\)")
        surface = function_body(self.surface, "_paintSurfaceAndInteractive")
        # The edge stroke and pointer glow use separate shader instances. Check
        # both the radius and the value actually sent to the interactive shader.
        self.assertRegex(surface, r"radius\s*=\s*math\.min\(size\.width,\s*size\.height\)\s*\*\s*1\.5")
        self.assertRegex(surface, r"_interactiveShader\.setFloat\(14,\s*radius\)")
        self.assertRegex(surface, r"_interactiveShader\.setFloat\(15,\s*progress\)")
        self.assertRegex(surface, r"_interactiveShader\.setFloat\(16,\s*1\)")
        self.assertLess(surface.index("surfaceColor"), surface.index("surfaceOverlayColor"))
        self.assertLess(surface.index("surfaceOverlayColor"), surface.index("_interactiveShader"))
        paint = function_body(self.surface, "paint")
        self.assertLess(paint.index("_paintSurfaceAndInteractive("), paint.index("super.paint("))
        self.assertLess(paint.index("super.paint("), paint.index("_paintHighlight("))

    def test_glass_disable_is_serialized_and_skips_native_optics(self):
        glass_type, _, _ = app.liquid_design.native_controls()
        self.assertIn("glass_enabled", glass_type.__dataclass_fields__)
        self.assertIs(glass_type.__dataclass_fields__["glass_enabled"].default, True)
        glass = (self.source / "lib" / "src" / "liquid_glass.dart").read_text(encoding="utf-8")
        build = function_body(glass, "build")
        self.assertRegex(build, r"enabled\s*=\s*control\.getBool\('glass_enabled',\s*true\)")
        disabled = re.search(r"if\s*\(!enabled\)\s*\{(.*?)\n\s*\}", build, re.S)
        self.assertIsNotNone(disabled)
        self.assertIn("if (!acceptsPress) _resetPress()", build)
        self.assertIn("_press.stop()", function_body(glass, "_resetPress"))
        self.assertIn("ContainerControl", disabled.group(1))
        self.assertNotIn("LiquidSurface", disabled.group(1))

    def test_transform_frame_clock_is_bounded_and_disposed(self):
        update = function_body(self.surface, "_updateTransformTracking")
        self.assertIn("widget.trackTransform", update)
        self.assertIn("TickerMode.valuesOf(context)", update)
        self.assertIn("values.enabled", update)
        self.assertNotIn("widget.transitionCopy", update)
        self.assertRegex(update, r"LiquidTransformClock\.addListener\(\s*_repaint,\s*forceFrames:\s*values\.forceFrames")
        self.assertIn("LiquidTransformClock.removeListener(_repaint)", update)
        add = function_body(self.surface, "addListener")
        remove = function_body(self.surface, "removeListener")
        self.assertIn("_ticker.start()", add)
        self.assertIn("_ticker.forceFrames", add)
        self.assertIn("_listeners.isEmpty", remove)
        self.assertIn("_ticker.stop()", remove)
        self.assertIn("if (_trackingTransform) LiquidTransformClock.removeListener(_repaint)", self.surface)
        self.assertNotIn("_transitionTicker", self.surface)
        self.assertIn("_scrollPosition?.removeListener(_repaint)", self.surface)
        self.assertIn("render.markNeedsPaint()", self.surface)


class CapabilityReply:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    async def capabilities(self):
        if self.error is not None:
            raise self.error
        return self.result


class LiquidCapabilityGateTests(unittest.TestCase):
    def setUp(self):
        self.storage = tempfile.TemporaryDirectory(prefix="jimi-liquid-gate-",
                                                   dir=REPOSITORY / "tests")
        self.addCleanup(self.storage.cleanup)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": self.storage.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        network = patch("urllib.request.urlopen", side_effect=AssertionError("network IO"))
        network.start()
        self.addCleanup(network.stop)
        connection = patch.object(socket, "create_connection", side_effect=AssertionError("socket IO"))
        connection.start()
        self.addCleanup(connection.stop)

    def make_ui(self):
        store = app.LocalStore()
        store.settings.update(ui_version="liquid", navigation_style="orb",
                              nickname="Offline user", phone="13800000000",
                              server_url="http://127.0.0.1:1")
        store.save_settings()
        ui = app.MobileUI(FakePage())
        self.addCleanup(ui.stop)
        return ui

    def assert_no_glass_nodes(self, ui):
        for control in walk(ui.page):
            self.assertNotIn(getattr(control, "_c", ""),
                             {"LiquidGlass", "LiquidTabs", "JimiLiquidGlass", "JimiLiquidTabs"})

    def native_types(self):
        def forbidden_visual(*args, **kwargs):
            raise AssertionError("Visual extension instantiated before the capability gate")
        return forbidden_visual, forbidden_visual, CapabilityReply

    def test_cached_liquid_starts_as_supported_ui_and_preserves_preference(self):
        with patch.object(app.liquid_design, "native_controls", side_effect=AssertionError("eager native import")):
            ui = self.make_ui()
            ui._mount_scene_host()
            ui.show_primary("chat", animate=False)
        self.assertEqual(ui.ui_version, "new")
        self.assertEqual(ui._requested_ui_version, "liquid")
        self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")
        self.assertFalse(ui._liquid_ready)
        self.assert_no_glass_nodes(ui)

    def test_only_strict_true_capabilities_can_enable_saved_liquid(self):
        for result in (None, {}, {"available": True},
                       {"available": True, "shader_ready": False},
                       {"available": 1, "shader_ready": True},
                       {"available": True, "shader_ready": "true"}):
            with self.subTest(result=result):
                ui = self.make_ui()
                ui._liquid_capability_service = CapabilityReply(result)
                with patch.object(app.liquid_design, "native_controls", side_effect=self.native_types):
                    asyncio.run(ui.prepare_saved_ui())
                self.assertEqual(ui.ui_version, "new")
                self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")
                self.assertFalse(ui._liquid_ready)
                self.assert_no_glass_nodes(ui)

    def test_unknown_service_timeout_keeps_preference_and_safe_ui(self):
        ui = self.make_ui()
        ui._liquid_capability_service = CapabilityReply(error=TimeoutError("no client listener"))
        with patch.object(app.liquid_design, "native_controls", side_effect=self.native_types):
            asyncio.run(ui.prepare_saved_ui())
        self.assertEqual(ui.ui_version, "new")
        self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")
        self.assertFalse(ui._liquid_ready)
        self.assert_no_glass_nodes(ui)

    def test_successful_handshake_restores_saved_style_without_rewriting_preferences(self):
        ui = self.make_ui()
        before = dict(ui.store.settings)
        ui._liquid_capability_service = CapabilityReply({"available": True, "shader_ready": True})
        with patch.object(app.liquid_design, "native_controls", side_effect=self.native_types):
            asyncio.run(ui.prepare_saved_ui())
        self.assertTrue(ui._liquid_ready)
        self.assertEqual(ui.ui_version, "liquid")
        self.assertEqual(ui.store.settings, before)
        self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")

    def test_real_service_is_registered_once_and_failure_never_mounts_visuals(self):
        ui = self.make_ui()
        _, _, capability_type = app.liquid_design.native_controls()
        ui.page.attach(ui.page._services)
        with patch.object(capability_type, "capabilities", new_callable=AsyncMock,
                          return_value={"available": False, "shader_ready": False}) as probe:
            asyncio.run(ui.prepare_saved_ui())
            asyncio.run(ui.prepare_saved_ui())
        services = [service for service in ui.page._services._services
                    if isinstance(service, capability_type)]
        self.assertEqual(len(services), 1)
        self.assertIs(services[0], ui._liquid_capability_service)
        self.assertEqual(probe.await_count, 2)
        self.assertEqual(ui.ui_version, "new")
        self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")
        self.assert_no_glass_nodes(ui)

    def test_entrypoint_awaits_saved_style_handshake_before_mount(self):
        tree = ast.parse((REPOSITORY / "jimitalk_phone.py").read_text(encoding="utf-8"))
        main = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)
                    and node.name == "main")
        handshake_lines = [node.lineno for node in ast.walk(main)
                           if isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
                           and isinstance(node.value.func, ast.Attribute)
                           and node.value.func.attr == "prepare_saved_ui"]
        mount_lines = [node.lineno for node in ast.walk(main)
                       if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                       and node.func.attr == "mount"]
        self.assertEqual(len(handshake_lines), 1)
        self.assertEqual(len(mount_lines), 1)
        self.assertLess(handshake_lines[0], mount_lines[0])


REAL_SLEEP = asyncio.sleep


async def yield_only(_):
    await REAL_SLEEP(0)


class LiquidControllerIntegrationTests(unittest.TestCase):
    setUp = LiquidCapabilityGateTests.setUp

    def make_ui(self, *, width=390):
        ui = LiquidCapabilityGateTests.make_ui(self)
        ui.page.width = width
        ui.ui_version, ui._liquid_ready = "liquid", True
        ui.palette = ui._make_palette()
        ui.friends = [{"phone": "13900000000", "nickname": "Offline friend",
                       "avatar": "", "unread_count": 2, "last_msg": "Retained preview"}]
        ui.groups = [{"id": "offline-group", "name": "Offline group", "avatar": "",
                      "owner": ui.phone, "members": [ui.phone, "13900000000"],
                      "member_details": [{"phone": ui.phone, "nickname": "Offline user"},
                                         {"phone": "13900000000", "nickname": "Offline friend"}]}]
        ui.store.write_cache(ui._cache_scope(), "contacts",
                             json.dumps({"friends": ui.friends, "groups": ui.groups}), 1)
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        return ui

    def assert_glass(self, root):
        nodes = list(walk(root))
        self.assertTrue(any(getattr(control, "_c", "") == "JimiLiquidGlass" for control in nodes))
        self.assertTrue(labels(root))

    def test_actual_native_controls_build_all_primary_and_ten_secondary_pages(self):
        for width in (320, 430):
            ui = self.make_ui(width=width)
            for tab in ("chat", "search", "mine"):
                with self.subTest(width=width, primary=tab):
                    view = ui._primary_view(tab)
                    self.assert_glass(view)
            builders = (
                ("account", lambda item: item.open_account_page()),
                ("appearance", lambda item: item.open_appearance_page()),
                ("favorites", lambda item: item.open_favorites_page()),
                ("history", lambda item: item.open_history_page()),
                ("history_detail", lambda item: item.open_history_detail(
                    {"id": "offline-history", "query": "Retained query", "results": []})),
                ("favorite_detail", lambda item: item.open_favorite_detail(
                    {"id": "offline-favorite", "kind": "ai", "payload": {"content": "Retained answer"}})),
                ("user_profile", lambda item: item.open_user_profile(item.friends[0])),
                ("group_settings", lambda item: item.open_group_settings(item.groups[0])),
                ("chat", lambda item: item.open_chat(item.friends[0], is_group=False)),
                ("policies", lambda item: item.open_policies_page()),
            )
            for name, build in builders:
                with self.subTest(width=width, secondary=name):
                    secondary_ui = self.make_ui(width=width)
                    before = copy.deepcopy((secondary_ui.store.settings, secondary_ui.session))
                    build(secondary_ui)
                    self.assertTrue(secondary_ui._secondary_stack)
                    self.assert_glass(secondary_ui._secondary_stack[-1]["body"])
                    self.assertEqual((secondary_ui.store.settings, secondary_ui.session), before)

    def test_real_contact_callbacks_open_the_correct_friend_and_group(self):
        for is_group in (False, True):
            with self.subTest(is_group=is_group):
                ui = self.make_ui()
                item = copy.deepcopy(ui.groups[0] if is_group else ui.friends[0])
                contact = app.liquid_design.contact_card(ui, item, is_group)
                ui.page.add(contact)
                detector = next(control for control in walk(contact)
                                if isinstance(control, ft.GestureDetector) and callable(control.on_tap))
                asyncio.run(detector.on_tap(SimpleNamespace(control=detector)))
                self.assertEqual(ui.active_chat["type"], "group" if is_group else "friend")
                self.assertEqual(ui.active_chat["id"], item["id"] if is_group else item["phone"])
                self.assertEqual(ui.active_chat["raw"], item)
                self.assertEqual(ui._secondary_stack[-1]["kind"], "chat")

    def test_native_tab_change_rejects_invalid_indices_and_detached_callbacks(self):
        ui = self.make_ui()
        navigation = ui._liquid_navigation
        with patch.object(ui, "navigate_primary", new_callable=AsyncMock) as navigate:
            for invalid in (-1, 3, True, "1", None, 1.5):
                asyncio.run(navigation.on_change(SimpleNamespace(index=invalid)))
            navigate.assert_not_awaited()
            self.assertEqual(ui.active_tab, "chat")
            ui.build_bottom_navigation()
            updates = ui.page.update_count
            asyncio.run(navigation.on_change(SimpleNamespace(index=2)))
            navigate.assert_not_awaited()
            self.assertEqual(ui.page.update_count, updates)
            self.assertEqual(ui.active_tab, "chat")

    def test_native_tab_change_uses_existing_navigation_and_keeps_drafts(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "Retained input draft"
        ui.aurora_input.on_focus(SimpleNamespace(control=ui.aurora_input))
        navigation = ui._liquid_navigation
        async def select():
            with patch.object(app.asyncio, "sleep", new=yield_only):
                await navigation.on_change(SimpleNamespace(index=2))
        asyncio.run(select())
        self.assertEqual(ui.active_tab, "mine")
        self.assertEqual(ui.search_draft, "Retained input draft")
        self.assertEqual(app.LocalStore().settings["ui_version"], "liquid")

    def test_switching_all_four_styles_retains_login_history_and_navigation_preference(self):
        ui = self.make_ui()
        ui.store.history = [{"id": "offline-history", "query": "Retained history"}]
        ui.store.save_history()
        before = copy.deepcopy((ui.session, ui.store.history, ui.store.settings["navigation_style"]))
        ui.open_appearance_page()
        for target in ("new", "legacy", "millennium", "liquid"):
            with self.subTest(target=target):
                ui.change_ui_version(target)
                index = next(index for index, task in enumerate(ui.page.scheduled)
                             if task[0].__name__ == "_switch_ui_version")
                handler, args, kwargs = ui.page.scheduled.pop(index)
                async def switch():
                    with patch.object(app.asyncio, "sleep", new=yield_only):
                        await handler(*args, **kwargs)
                asyncio.run(switch())
                self.assertEqual(ui.ui_version, target)
                self.assertEqual(app.LocalStore().settings["ui_version"], target)
                self.assertEqual((ui.session, ui.store.history,
                                  ui.store.settings["navigation_style"]), before)

    def test_retained_ai_result_disables_glass_without_remounting_messages(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        ui.ai_context = [{"role": "user", "content": "Retained user prompt"},
                         {"role": "assistant", "content": "Retained assistant answer"}]
        ui.current_ai_record = {"id": "offline-ai-record", "query": "Retained user prompt"}
        context, record = copy.deepcopy((ui.ai_context, ui.current_ai_record))
        result = ft.ListView(controls=[ui.build_ai_message(item) for item in ui.ai_context])
        result = app.liquid_design.normalize_tree(ui, result)
        ui.search_result_host.content = result
        ui.ai_messages_list = result
        bubbles = [control for control in walk(result)
                   if getattr(control, "_c", "") == "JimiLiquidGlass"]
        self.assertEqual(len(bubbles), 2)
        message_nodes = {control.value: control for control in walk(result)
                         if isinstance(control, ft.Text)
                         and control.value in {item["content"] for item in ui.ai_context}}
        for target in ("new", "legacy", "millennium", "liquid"):
            with self.subTest(target=target):
                ui.change_ui_version(target)
                index = next(index for index, task in enumerate(ui.page.scheduled)
                             if task[0].__name__ == "_switch_ui_version")
                handler, args, kwargs = ui.page.scheduled.pop(index)
                async def switch():
                    with patch.object(app.asyncio, "sleep", new=yield_only):
                        await handler(*args, **kwargs)
                asyncio.run(switch())
                self.assertEqual(ui.ui_version, target)
                self.assertIs(ui.search_result_host.content, result)
                self.assertIs(ui.ai_messages_list, result)
                self.assertEqual((ui.ai_context, ui.current_ai_record), (context, record))
                # 长列表里的消息气泡不再逐行实时折射：滚动与翻页成本不能随气泡数线性增长。
                self.assertTrue(all(bubble.glass_enabled is False for bubble in bubbles))
                if target != "liquid":
                    self.assertTrue(all(not bubble.track_transform for bubble in bubbles))
                for value, node in message_nodes.items():
                    self.assertTrue(any(control is node for control in walk(result)))
                    self.assertEqual(node.value, value)


if __name__ == "__main__":
    unittest.main()
