// Surface reflections are localized by direction, with no constant white
// rim or dark inset band. A moving point of contact bends the key light.
vec3 glassLight(vec3 color, float depth, vec2 normal, vec2 point, vec2 touch,
                vec2 pull, float pressure, float specular) {
  vec2 towards = touch - point;
  float r2 = dot(towards, towards);
  float energy = pressure * exp(-r2 / 1560.0);
  vec2 light = vec2(-0.61, -0.79) + 0.34 * pull
      + 0.91 * pressure * towards * inversesqrt(1600.0 + r2);
  light *= inversesqrt(max(0.0001, dot(light, light)));
  float alignment = dot(normal, light);
  float key = pow(max(0.0, alignment), 12.0);
  float bounce = pow(max(0.0, -alignment), 17.0);
  float shoulder = 1.0 - smoothstep(0.0, 6.8, depth);
  float glint = 1.0 - smoothstep(0.0, 3.2, depth);
  float reflection = (0.21 * key + 0.11 * bounce) * glint;
  reflection += shoulder * (0.075 * key + 0.043 * bounce + 0.095 * energy);
  reflection += energy * 0.055;
  return mix(color, vec3(0.987, 0.996, 1.0), clamp(reflection * specular, 0.0, 0.6));
}
