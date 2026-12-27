// 维护说明（职责与约束）
// 玻璃边缘高光着色器；高光来自形状法线与光照方向的组合，不是另加一条横向白色带。
// 参数布局由材质宿主提供；颜色透明度与圆角裁剪要共同验证。

// Copyright 2025 Kyant. Apache-2.0; see LICENSE.
// Modified for JIMI: DefaultHighlightShaderString AGSL -> Flutter GLSL.
// Source: AndroidLiquidGlass commit 65ab177e90e5c1d8c62e70cf7755841982da65f6.
#version 460 core
#include <flutter/runtime_effect.glsl>

uniform vec2 u_size;
uniform vec4 u_radii;
uniform vec4 u_color;
uniform float u_angle;
uniform float u_falloff;
uniform vec2 u_pointer;
uniform float u_pointerRadius;
uniform float u_press;
uniform float u_interactive;
out vec4 fragColor;

float radiusAt(vec2 coord, vec4 radii) {
  if (coord.x >= 0.0) return coord.y <= 0.0 ? radii.y : radii.z;
  return coord.y <= 0.0 ? radii.x : radii.w;
}

vec2 gradSdRoundedRect(vec2 coord, vec2 halfSize, float radius) {
  vec2 cornerCoord = abs(coord) - (halfSize - vec2(radius));
  if (cornerCoord.x >= 0.0 || cornerCoord.y >= 0.0) {
    vec2 v = max(cornerCoord, 0.0);
    return sign(coord) * v / max(length(v), 0.00001);
  }
  float gradX = step(cornerCoord.y, cornerCoord.x);
  return sign(coord) * vec2(gradX, 1.0 - gradX);
}

void main() {
  // 按压高光与边缘定向高光共用程序但由独立 shader 实例持有 uniform，互不覆盖交互参数。
  if (u_interactive > 0.5) {
    float glow = 1.0 - smoothstep(u_pointerRadius * 0.5, u_pointerRadius,
      length(FlutterFragCoord().xy - u_pointer));
    float alpha = 1.0 - (1.0 - 0.08 * u_press) * (1.0 - 0.15 * u_press * glow);
    fragColor = vec4(alpha);
    return;
  }
  vec2 halfSize = u_size * 0.5;
  vec2 centeredCoord = FlutterFragCoord().xy - halfSize;
  float radius = radiusAt(centeredCoord, u_radii);
  float gradRadius = min(radius * 1.5, min(halfSize.x, halfSize.y));
  vec2 grad = gradSdRoundedRect(centeredCoord, halfSize, gradRadius);
  vec2 normal = vec2(cos(u_angle), sin(u_angle));
  float intensity = pow(abs(dot(grad, normal)), u_falloff);
  fragColor = u_color * intensity;
}
