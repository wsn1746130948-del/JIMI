#version 460 core
#include <flutter/runtime_effect.glsl>
#include "glass_light.glsl"

// Transform from local logical points to normalized backdrop texture space.
uniform vec3 uRowX;
uniform vec3 uRowY;
uniform vec3 uRowW;
uniform vec4 uA;
uniform vec4 uB;
uniform vec4 uC;
uniform vec4 uD;
uniform vec4 uRadii;
uniform vec4 uTint;
uniform vec2 uTouch;
uniform vec2 uPull;
uniform float uPressure;
uniform float uSpacing;
uniform float uStrength;
uniform float uSpecular;
uniform float uDarkInk;
uniform vec4 uBody;
uniform float uCorner;
uniform float uJoined;
uniform sampler2D uBackdrop;
out vec4 fragColor;

// (gradient x, gradient y, signed distance). Differentiating the union gives
// one continuous normal across a bridge instead of two overlapping highlights.
vec3 roundedField(vec2 point, vec4 box, float r) {
  vec2 p = point - box.xy;
  vec2 q = abs(p) - box.zw + r;
  vec2 corner = max(q, vec2(0.0));
  float len = length(corner);
  vec2 axis = q.x > q.y ? vec2(1, 0) : vec2(0, 1);
  vec2 normal = len > 0.00001 ? corner / len : axis;
  return vec3(normal * sign(p), len + min(max(q.x, q.y), 0.0) - r);
}

vec3 joinFields(vec3 a, vec3 b, float k) {
  float h = clamp(0.5 + 0.5 * (b.z - a.z) / max(0.001, k), 0.0, 1.0);
  return mix(b, a, h) - vec3(0.0, 0.0, k * h * (1.0 - h));
}

vec3 field(vec2 point) {
  vec3 body = roundedField(point, uBody, uCorner);
  if (uJoined >= 1.0) return body;
  // At the midpoint between equal disks the correction is k/4. Hence k = 2s
  // makes the neck close continuously as the edge-to-edge gap crosses s.
  float k = 2.0 * uSpacing;
  vec3 f = joinFields(roundedField(point, uA, uRadii.x),
                      roundedField(point, uB, uRadii.y), k);
  if (uRadii.z >= 0.0) f = joinFields(f, roundedField(point, uC, uRadii.z), k);
  if (uRadii.w >= 0.0) f = joinFields(f, roundedField(point, uD, uRadii.w), k);
  return mix(f, body, uJoined);
}

vec4 sampleScene(vec2 p) {
  vec3 local = vec3(p, 1.0);
  vec2 uv = vec2(dot(uRowX, local), dot(uRowY, local)) / dot(uRowW, local);
  return texture(uBackdrop, clamp(uv, 0.0, 1.0));
}

void main() {
  vec2 p = FlutterFragCoord().xy;
  vec2 delta = p - uTouch;
  float weight = exp(-dot(delta, delta) / 1450.0) * uPressure;
  // The pull and the slight local dimple act before the union. There is no
  // edge or artificially stamped connector between adjacent actions.
  vec2 warp = (3.1 * uPull - 0.052 * delta) * weight;
  vec3 f = field(p - warp);
  float d = f.z;
  float coverage = 1.0 - smoothstep(-1.65, 0.55, d);
  if (coverage < 0.0001) {
    float shadow = 0.073 * uSpecular * exp(-0.37 * max(0.0, d - 0.6))
                  * (0.5 + 0.5 * f.y);
    fragColor = vec4(vec3(0.047, 0.075, 0.12) * shadow, shadow);
    return;
  }
  // Jacobian of the pointer displacement, including the local pressure wave.
  vec2 grad = f.xy * (1.0 + 0.052 * weight) + delta * dot(warp, f.xy) / 725.0;
  vec2 normal = grad / max(0.0001, length(grad));
  float depth = max(0.0, -d);
  float bevel = exp(-depth / 5.8);
  float bulge = 1.8 * exp(-depth / 14.0);
  vec2 bend = grad * (bulge + 3.1 * bevel) * (1.0 + 0.18 * weight);
  bend += weight * (0.082 * delta + 1.9 * uPull);
  vec2 hit = p - uStrength * bend;
  vec4 sample0 = sampleScene(hit);
  vec3 rgb = sample0.rgb / max(sample0.a, 0.0001);
  // Short tangential diffusion smooths fine texture while preserving visible
  // bend in a moving background and keeping the foreground outside this pass.
  vec2 tangent = vec2(-normal.y, normal.x) * (0.12 + 0.44 * bevel);
  vec2 dispersion = 0.16 * bevel * normal * uStrength;
  vec4 a = sampleScene(hit + tangent - dispersion);
  vec4 b = sampleScene(hit - tangent + dispersion);
  vec3 first = a.rgb / max(a.a, 0.0001);
  vec3 second = b.rgb / max(b.a, 0.0001);
  rgb = mix(rgb, vec3(first.r, (first.g + second.g) * 0.5, second.b), 0.29);
  float lum = dot(rgb, vec3(0.2126, 0.7152, 0.0722));
  rgb = mix(vec3(lum), rgb, 1.075);
  float adaptive = mix(max(0.0, lum - 0.40), max(0.0, 0.61 - lum), uDarkInk);
  rgb = mix(rgb, uTint.rgb, clamp(uTint.a + 0.19 * adaptive, 0.0, 0.86));
  rgb = glassLight(rgb, depth, normal, p, uTouch, uPull, uPressure, uSpecular);
  float alpha = coverage * clamp(max(sample0.a, uTint.a + 0.12), 0.0, 1.0);
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * alpha, alpha);
}
