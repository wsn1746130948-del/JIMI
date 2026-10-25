#version 460 core
#include <flutter/runtime_effect.glsl>
uniform vec2 u_size;
uniform vec2 u_origin;
uniform vec2 u_inverse_y;
uniform float u_boundary;
uniform float u_fade;
uniform sampler2D u_texture;
out vec4 fragColor;
void main() {
  vec2 p = FlutterFragCoord().xy;
  float y = dot(p - u_origin, u_inverse_y);
  float strength = 1.0 - smoothstep(max(0.0, u_boundary - u_fade), u_boundary + u_fade, y);
  vec2 uv = p / u_size;
#ifdef IMPELLER_TARGET_OPENGLES
  uv.y = 1.0 - uv.y;
#endif
  // Continuous GPU Gaussian input, mixed over the original scene. No sparse
  // sampling grid, white tint or mask layer isolating the live backdrop.
  fragColor = texture(u_texture, clamp(uv, vec2(0.0), vec2(1.0))) * strength;
}
