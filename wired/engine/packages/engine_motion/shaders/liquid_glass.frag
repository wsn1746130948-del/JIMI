#version 460 core
#include <flutter/runtime_effect.glsl>

// This is a Paint shader. FlutterFragCoord is in canvas-local logical pixels;
// the supplied image is exactly the image the caller paints under the lens.
uniform vec2 uField;
uniform vec2 uCenter;
uniform vec2 uRadii;
uniform vec2 uStrain;
uniform vec2 uContact;
uniform float uPressure;
uniform sampler2D uTexture;
out vec4 fragColor;

// A superellipse with unequal leading/trailing shoulders and a curved centre
// line. Both the silhouette and the optical surface use this implicit field.
float levelAt(vec2 p) {
  vec2 n = (p - uCenter) / uRadii;
  float x = clamp(n.x, -1.2, 1.2);
  n.y -= uStrain.y * 0.23 * (1.0 - x*x) + uStrain.x * 0.11 * x;
  n.y /= max(0.65, 1.0 - 0.19 * uStrain.x * x);
  n.x += 0.10 * uStrain.x * (n.y*n.y - 0.5);
  return pow(pow(abs(n.x), 2.65) + pow(abs(n.y), 2.65), 1.0/2.65);
}

vec4 readSource(vec2 p) {
  return texture(uTexture, clamp(p/uField, vec2(0.0), vec2(1.0)));
}

void main() {
  vec2 p = FlutterFragCoord().xy;
  float r = levelAt(p);
  // Approximate physical edge coverage without requiring shader derivatives.
  float distance = (r - 1.0) * min(uRadii.x, uRadii.y);
  float coverage = 1.0 - smoothstep(-0.75, 0.55, distance);
  if (coverage <= 0.0) {
    fragColor = vec4(0.0);
    return;
  }

  vec2 grad = vec2(levelAt(p+vec2(0.5,0))-levelAt(p-vec2(0.5,0)),
                   levelAt(p+vec2(0,0.5))-levelAt(p-vec2(0,0.5)));
  vec2 normal = grad / max(length(grad), 0.0001);
  vec2 local = (p-uCenter)/uRadii;
  // A thicker convex core and a separately curved edge produce magnification
  // with nonuniform displacement; a straight background line becomes a curve.
  vec2 contact = 0.62*uContact;
  vec2 relative = local - contact;
  float dent = exp(-2.5 * dot(relative, relative)) * uPressure;
  float height = sqrt(max(0.0, 1.0-r*r));
  float bend = min(uRadii.x, uRadii.y) * (0.48 + 0.28*uPressure);
  vec2 warp = normal * (r * (0.50 + 0.50 * height)) * bend;
  warp += (uRadii * relative * dent) * 0.22;
  warp += uStrain * (height*height*0.16*min(uRadii.x,uRadii.y));
  vec2 source = p-warp;
  vec2 fringe = normal*(0.28 + 0.55*r*r);
  vec4 sampleColor = readSource(source);
  // Keep the input premultiplied when callers supply a transparent image.
  vec3 rgb = sampleColor.rgb/max(sampleColor.a,0.0001);
  vec4 red = readSource(source-fringe);
  vec4 blue = readSource(source+fringe);
  rgb.r = red.r/max(red.a,0.0001);
  rgb.b = blue.b/max(blue.a,0.0001);

  vec2 light = normalize(vec2(-0.58,-0.80)+0.64*uPressure*uContact+0.20*uStrain);
  float incidence = dot(normal,light);
  float rim = smoothstep(0.79,1.0,r);
  float streak = pow(max(0.0,incidence),7.0)*rim;
  float glint = pow(max(0.0,-incidence),11.0)*rim;
  rgb = mix(rgb,vec3(0.66,0.90,0.96),0.045+0.044*height);
  rgb += vec3(0.65,0.82,0.92)*(0.245*streak);
  rgb += vec3(0.79,0.68,0.45)*glint*0.15;
  float alpha = coverage * (0.18+0.82*sampleColor.a);
  fragColor = vec4(clamp(rgb,0.0,1.0)*alpha,alpha);
}
