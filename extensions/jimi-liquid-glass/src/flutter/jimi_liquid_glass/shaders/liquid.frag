// 维护说明（职责与约束）
// 玻璃折射片元着色器，按圆角几何和镜片厚度将当前位置映射到背景采样点。
// uniform 布局是与 Dart 的二进制约定；越界坐标、缩放和像素密度处理影响拖动时是否错位。

// Copyright 2025 Kyant. Licensed under Apache-2.0; see LICENSE.
// Modified for JIMI: AGSL -> Flutter GLSL, current GPU backdrop input,
// physical global geometry, saturation, edge highlight and pointer lighting.
// Upstream: AndroidLiquidGlass commit 65ab177e90e5c1d8c62e70cf7755841982da65f6.
#version 460 core
#include <flutter/runtime_effect.glsl>

// The engine sets these first two float values and the first sampler.
uniform vec2 u_size;
uniform vec4 u_rect;
uniform vec4 u_basis;
uniform vec4 u_radii;
uniform float u_lensHeight;
uniform float u_lensAmount;
uniform float u_depth;
uniform float u_dispersion;
uniform float u_saturation;
uniform sampler2D u_texture;

out vec4 fragColor;

float radiusAt(vec2 coord, vec4 radii) {
  if (coord.x >= 0.0) {
    return coord.y <= 0.0 ? radii.y : radii.z;
  }
  return coord.y <= 0.0 ? radii.x : radii.w;
}

float sdRoundedRect(vec2 coord, vec2 halfSize, float radius) {
  vec2 cornerCoord = abs(coord) - (halfSize - vec2(radius));
  float outside = length(max(cornerCoord, 0.0)) - radius;
  float inside = min(max(cornerCoord.x, cornerCoord.y), 0.0);
  return outside + inside;
}

vec2 safeNormalize(vec2 value) {
  return value / max(length(value), 0.00001);
}

vec2 gradSdRoundedRect(vec2 coord, vec2 halfSize, float radius) {
  vec2 cornerCoord = abs(coord) - (halfSize - vec2(radius));
  if (cornerCoord.x >= 0.0 || cornerCoord.y >= 0.0) {
    return sign(coord) * safeNormalize(max(cornerCoord, 0.0));
  }
  float gradX = step(cornerCoord.y, cornerCoord.x);
  return sign(coord) * vec2(gradX, 1.0 - gradX);
}

float circleMap(float x) {
  return 1.0 - sqrt(max(1.0 - x * x, 0.0));
}

vec4 sampleBackdrop(vec2 coord) {
  // 输入为物理像素坐标，转 UV 后按后端翻转 Y；钳制边缘避免采到纹理范围以外。
  vec2 uv = coord / u_size;
#ifdef IMPELLER_TARGET_OPENGLES
  uv.y = 1.0 - uv.y;
#endif
  return texture(u_texture, clamp(uv, vec2(0.0), vec2(1.0)));
}

vec4 refractedColor(vec2 coord, vec2 centeredCoord, vec2 halfSize,
                    float radius, float sd) {
  // 离圆角边缘足够远时原样取背景；只在镜片厚度内偏折，开启色散才做多色带采样。
  if (u_lensHeight <= 0.0 || -sd >= u_lensHeight) {
    return sampleBackdrop(coord);
  }
  sd = min(sd, 0.0);
  // Lens.kt negates the positive public refractionAmount before uploading it.
  float d = circleMap(1.0 - -sd / u_lensHeight) * -u_lensAmount;
  float gradRadius = min(radius * 1.5, min(halfSize.x, halfSize.y));
  vec2 grad = safeNormalize(gradSdRoundedRect(centeredCoord, halfSize, gradRadius)
                           + u_depth * safeNormalize(centeredCoord));
  mat2 basis = mat2(u_basis.xy, u_basis.zw);
  vec2 refractedCoord = coord + basis * (d * grad);
  if (u_dispersion <= 0.0) {
    return sampleBackdrop(refractedCoord);
  }
  float dispersionIntensity = u_dispersion *
      ((centeredCoord.x * centeredCoord.y) / max(halfSize.x * halfSize.y, 0.00001));
  vec2 dispersedCoord = basis * (d * grad * dispersionIntensity);

  vec4 red = sampleBackdrop(refractedCoord + dispersedCoord);
  vec4 orange = sampleBackdrop(refractedCoord + dispersedCoord * (2.0 / 3.0));
  vec4 yellow = sampleBackdrop(refractedCoord + dispersedCoord * (1.0 / 3.0));
  vec4 green = sampleBackdrop(refractedCoord);
  vec4 cyan = sampleBackdrop(refractedCoord - dispersedCoord * (1.0 / 3.0));
  vec4 blue = sampleBackdrop(refractedCoord - dispersedCoord * (2.0 / 3.0));
  vec4 purple = sampleBackdrop(refractedCoord - dispersedCoord);
  return vec4(
      (2.0 * (red.r + orange.r + yellow.r) + purple.r) / 7.0,
      (orange.g + 2.0 * (yellow.g + green.g + cyan.g)) / 7.0,
      (cyan.b + blue.b + purple.b) / 3.0,
      (red.a + orange.a + yellow.a + green.a + cyan.a + blue.a + purple.a) / 7.0);
}

void main() {
  // 宿主在提交前拒绝近零行列式；先逆变换回镜片局部几何，再将折射向量变回背景坐标。
  vec2 coord = FlutterFragCoord().xy;
  vec2 halfSize = u_rect.zw * 0.5;
  float determinant = u_basis.x * u_basis.w - u_basis.y * u_basis.z;
  mat2 inverseBasis = mat2(u_basis.w, -u_basis.y, -u_basis.z, u_basis.x) / determinant;
  vec2 centeredCoord = inverseBasis * (coord - u_rect.xy) - halfSize;
  float radius = radiusAt(centeredCoord, u_radii);
  float sd = sdRoundedRect(centeredCoord, halfSize, radius);
  vec4 color = refractedColor(coord, centeredCoord, halfSize, radius, sd);
  float luma = dot(color.rgb, vec3(0.213, 0.715, 0.072));
  color.rgb = clamp(mix(vec3(luma), color.rgb, u_saturation), 0.0, color.a);

  fragColor = color;
}
