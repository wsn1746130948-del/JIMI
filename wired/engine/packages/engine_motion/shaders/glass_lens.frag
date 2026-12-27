#version 460 core
#include <flutter/runtime_effect.glsl>

// The engine supplies the input image and its dimensions for ImageFilter.
uniform vec2 uSize;
uniform sampler2D uBackdrop;
uniform float uDpr;
uniform float uRadius;
uniform float uBlur;
uniform float uPressure;
uniform vec2 uContact;
out vec4 fragColor;

vec4 sampleAt(vec2 px) {
  vec2 uv = clamp(px / uSize, vec2(0.0), vec2(1.0));
#ifdef IMPELLER_TARGET_OPENGLES
  uv.y = 1.0 - uv.y;
#endif
  return texture(uBackdrop, uv);
}

void main() {
  vec2 p = FlutterFragCoord().xy;
  vec2 halfSize = max(uSize * 0.5, vec2(0.5));
  float radius = clamp(uRadius * uDpr, 0.0, min(halfSize.x, halfSize.y));
  vec2 local = p - halfSize;
  vec2 q = abs(local) - halfSize + radius;
  float distance = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
  float bevel = min(15.0 * uDpr, min(halfSize.x, halfSize.y) * 0.65);
  float edge = 1.0 - smoothstep(0.0, max(1.0, bevel), -distance);

  // The bevel bends already-rendered pixels along the rounded edge normal.
  vec2 normal = q.x > q.y ? vec2(sign(local.x), 0.0) : vec2(0.0, sign(local.y));
  if (max(q.x, q.y) > 0.0) {
    normal = normalize(max(q, vec2(0.0001))) * sign(local);
  }
  vec2 offset = normal * edge * edge * (4.5 + 2.5 * uPressure) * uDpr;
  vec2 center = p - offset;
  // The existing pane develops a small local dome under the live contact.
  // Its slope bends the source continuously as the finger crosses the pane.
  vec2 fromTouch = (p - halfSize - uContact * halfSize) /
      max(16.0, min(halfSize.x, halfSize.y) * 0.55);
  float localDome = exp(-1.8 * dot(fromTouch, fromTouch));
  center -= fromTouch * localDome * uPressure * (12.0 * uDpr);
  // A dispersed nine-tap optical blur keeps the glass clear near its lip.
  float spread = min(uBlur * 0.68, 8.0) * uDpr * (1.0 - 0.72 * edge);
  vec2 axis = vec2(spread, 0.0);
  vec2 diagonal = vec2(spread * 0.7071);
  vec4 color = sampleAt(center) * 0.20;
  color += (sampleAt(center + axis) + sampleAt(center - axis)
           + sampleAt(center + axis.yx) + sampleAt(center - axis.yx)) * 0.12;
  color += (sampleAt(center + diagonal) + sampleAt(center - diagonal)
           + sampleAt(center + vec2(diagonal.x, -diagonal.y))
           + sampleAt(center + vec2(-diagonal.x, diagonal.y))) * 0.08;
  fragColor = color;
}
