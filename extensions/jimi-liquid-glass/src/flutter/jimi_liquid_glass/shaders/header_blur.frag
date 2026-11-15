// 维护说明（职责与约束）
// 顶部渐变模糊的片元着色器：依据纵向位置调整采样权重，形成连续的虚化过渡。
// uniform 顺序与 Dart 设置顺序必须一致；修改采样范围时保持边缘连续而不是增加硬色块。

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
  // 模糊由宿主前置高斯滤镜完成，本 pass 只按标题局部高度连续调节透明度，不重新多点采样。
  vec2 p = FlutterFragCoord().xy;
  float y = dot(p - u_origin, u_inverse_y);
  // Spread the optical fade over the complete heading/status area, ending
  // exactly at the title's lower edge instead of below it.
  float span = max(1.0, u_boundary);
  float strength = 1.0 - smoothstep(0.0, span, y);
  strength = pow(strength, 1.0 + 0.25 * clamp(u_fade / span, 0.0, 1.0));
  vec2 uv = p / u_size;
#ifdef IMPELLER_TARGET_OPENGLES
  uv.y = 1.0 - uv.y;
#endif
  // Continuous GPU Gaussian input, mixed over the original scene. No sparse
  // sampling grid, white tint or mask layer isolating the live backdrop.
  fragColor = texture(u_texture, clamp(uv, vec2(0.0), vec2(1.0))) * strength;
}
