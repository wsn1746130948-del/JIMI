// Copyright 2025 Kyant. Apache-2.0. See LICENSE and NOTICE.
// Derived from JIMI Hydrogen liquid.frag, highlight.frag and liquid_tabs.dart.
// wired: sample a shared GlassScene, combine the two optical passes on the
// selected patch, and draw the clipped, enlarged glyphs separately.
#version 460 core
#include <flutter/runtime_effect.glsl>

// Matches GlassControlSurface's uniform order. uSelected identifies the lens.
// uStrain contains the fractional x/y change from the resting capsule.
uniform vec2 uSize;
uniform vec3 uRowX;
uniform vec3 uRowY;
uniform vec3 uRowW;
uniform vec2 uContact;
uniform vec2 uStrain;
uniform vec4 uTint;
uniform float uPressure;
uniform float uRadius;
uniform float uStrength;
uniform float uHover;
uniform float uSelected;
uniform float uSpecular;
uniform float uDarkInk;
uniform sampler2D uBackdrop;
out vec4 fragColor;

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


vec4 source(vec2 p) {
  vec3 q = vec3(p, 1.0);
  vec2 uv = vec2(dot(uRowX, q), dot(uRowY, q)) / dot(uRowW, q);
  return texture(uBackdrop, clamp(uv, 0.0, 1.0));
}

// Kyant's circle-map profile is flat outside the bevel. The tint and text
// never feed back into the source texture during a drag.
vec2 bend(vec2 normal, float depth, float thickness, float amount) {
  if (thickness <= 0.0 || depth >= thickness) return vec2(0.0);
  return -normal * circleMap(1.0 - depth / thickness) * amount * uStrength;
}

// Use JIMI's seven colour bands only on the moving bevel.
vec4 sampleLens(vec2 refractedCoord, vec2 dispersedCoord) {
  if (dot(dispersedCoord, dispersedCoord) < 0.00001) return source(refractedCoord);
  vec4 red = source(refractedCoord + dispersedCoord);
  vec4 orange = source(refractedCoord + dispersedCoord * (2.0 / 3.0));
  vec4 yellow = source(refractedCoord + dispersedCoord * (1.0 / 3.0));
  vec4 green = source(refractedCoord);
  vec4 cyan = source(refractedCoord - dispersedCoord * (1.0 / 3.0));
  vec4 blue = source(refractedCoord - dispersedCoord * (2.0 / 3.0));
  vec4 purple = source(refractedCoord - dispersedCoord);
  return vec4(
      (2.0 * (red.r + orange.r + yellow.r) + purple.r) / 7.0,
      (orange.g + 2.0 * (yellow.g + green.g + cyan.g)) / 7.0,
      (cyan.b + blue.b + purple.b) / 3.0,
      (red.a + orange.a + yellow.a + green.a + cyan.a + blue.a + purple.a) / 7.0);
}

void main() {
  vec2 p = FlutterFragCoord().xy;
  vec2 scale = max(vec2(0.01), 1.0 + uStrain);
  vec2 halfSize = 0.5 * uSize / scale;
  vec2 q = (p - uSize * 0.5) / scale;
  float radius = min(uRadius, min(halfSize.x, halfSize.y));
  float sd = sdRoundedRect(q, halfSize, radius);
  float depth = max(0.0, -sd);
  float coverage = 1.0 - smoothstep(-0.65, 0.35, sd);
  if (coverage <= 0.0) {
    float shade = (1.0 - smoothstep(0.0, 6.0, sd)) *
                  (0.025 + 0.045 * step(0.0, q.y)) * (1.0 - uSelected);
    fragColor = vec4(vec3(0.0), shade);
    return;
  }
  vec2 normal = gradSdRoundedRect(q, halfSize, radius);
  float press = uPressure;
  float glass = mix(1.0, press, uSelected);
  vec2 ray = bend(normal, depth, 24.0 * glass, 24.0 * glass);
  vec2 lens = bend(normal, depth, 10.0 * press, 14.0 * press) * uSelected;
  vec2 split = lens * (q.x * q.y) / max(0.001, halfSize.x * halfSize.y);
  vec4 c = sampleLens(p + (ray + lens) * scale, split * scale);
  vec3 rgb = mix(c.rgb / max(c.a, 0.0001), uTint.rgb, uTint.a);
  // At rest the selection is a neutral 10% seat. Pressure lifts it clear.
  rgb = mix(rgb, vec3(1.0 - uDarkInk), uSelected * 0.10 * (1.0 - press));
  rgb *= 1.0 - 0.03 * press * uSelected;
  float light = abs(dot(normal, vec2(0.70710678)));
  float edge = 1.0 - smoothstep(0.0, 1.25, depth);
  float highlight = 0.12 * light * edge * glass * uSpecular;
  float distanceToTouch = length(p - 0.5 * uSize * (1.0 + uContact));
  float r = min(uSize.x, uSize.y) * 1.5;
  float glow = 1.0 - smoothstep(0.5 * r, r, distanceToTouch);
  float shadow = 0.15 * press * uSelected *
                 (1.0 - smoothstep(0.0, max(0.01, 8.0 * press), depth));
  rgb = mix(rgb, vec3(1.0), 1.0 - (1.0 - 0.08 * press) *
            (1.0 - 0.15 * press * glow) * (1.0 - highlight));
  rgb *= 1.0 - shadow;
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * coverage, coverage);
}
