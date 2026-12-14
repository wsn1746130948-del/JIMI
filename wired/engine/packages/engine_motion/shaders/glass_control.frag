#version 460 core
#include <flutter/runtime_effect.glsl>
#include "glass_light.glsl"
uniform vec2 uSize;
// Homography from local logical coordinates to normalized backdrop coordinates.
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

float sdBody(vec2 p) {
  vec2 halfSize = uSize * 0.5;
  vec2 n = (p - halfSize)/max(halfSize,vec2(1.0));
  vec2 q = p-halfSize;
  float unit = min(halfSize.x,halfSize.y);
  // Independent shoulders follow the pull. The contact locally depresses
  // the contour; its effective thickness changes both coverage and normals.
  vec2 fromContact = n-uContact;
  float dent = exp(-3.0*dot(fromContact,fromContact))*uPressure;
  q.y -= (1.0-min(1.0,n.x*n.x))*uStrain.y*unit*.10;
  q.x -= (1.0-min(1.0,n.y*n.y))*uStrain.x*unit*.10;
  vec2 inset = vec2(0.9) + unit*(.035*uPressure+.065*dent);
  inset.y += unit*.055*uStrain.x*n.x;
  inset.x += unit*.055*uStrain.y*n.y;
  vec2 h = max(halfSize-max(inset,vec2(.6)),vec2(.5));
  float rad = max(.1,min(uRadius,min(h.x,h.y)));
  vec2 d=abs(q)-h+rad;
  return length(max(d,0.0))+min(max(d.x,d.y),0.0)-rad;
}

vec4 source(vec2 p) {
  vec3 local=vec3(p,1.0);
  float w=dot(uRowW,local);
  vec2 uv=vec2(dot(uRowX,local),dot(uRowY,local))/w;
  return texture(uBackdrop,clamp(uv,0.0,1.0));
}

void main() {
  vec2 p=FlutterFragCoord().xy;
  float d=sdBody(p);
  float coverage=1.0-smoothstep(-1.65,.55,d);
  if (coverage <= 0.0) {
    // Exterior light falloff is independent of the source photo. Never
    // sample a neighbouring control or move pixels beyond this silhouette.
    float side = clamp(p.y / max(uSize.y, 1.0), 0.0, 1.0);
    float falloff = 1.0 - smoothstep(0.0, 7.0, d);
    float shadow = .075 * (.10 + side) * falloff * falloff * uSpecular;
    fragColor = vec4(vec3(.040, .068, .126) * shadow, shadow);
    return;
  }
  vec2 h=max(uSize*.5,vec2(.5));
  float thickness=min(h.x,h.y);
  vec2 n=(p-h)/h;
  vec2 edgeGrad=vec2(sdBody(p+vec2(.45,0))-sdBody(p-vec2(.45,0)),
                     sdBody(p+vec2(0,.45))-sdBody(p-vec2(0,.45)));
  vec2 normal=edgeGrad/max(length(edgeGrad),.0001);
  float depth = max(0.0, -d);
  float bevel = clamp(thickness * .45, 2.0, 13.0);
  float face = clamp(depth / bevel, 0.0, 1.0);
  // Cross-section of a rounded bevel. The refracted ray sweeps through a
  // thicker edge, then eases into a shallow central lens over the backdrop.
  float slope = 1.0 - face;
  float lip = slope * inversesqrt(max(.12, 1.0 - .84 * slope * slope));
  lip *= .4;
  vec2 contact = h * (1.0 + uContact);
  vec2 rel = n - .74 * uContact;
  float contactHeight = exp(-2.1 * dot(rel, rel)) * uPressure;
  // The central field stays close to unit scale, especially over type.
  // Save the curvature for the shoulder and for actual pressure.
  float interior = min(1.45, thickness * .046);
  vec2 bend = n * (1.0 - .30 * min(1.0, dot(n,n))) * interior;
  bend += normal * lip * min(4.6, thickness * .17) * (1.0 + .28 * uPressure);
  bend += rel * contactHeight * min(3.0, thickness * .105);
  bend += uStrain * (1.0 - .67 * lip) * min(2.8, .11 * thickness);
  vec2 hit = p - bend * uStrength;

  // A compact anisotropic footprint keeps a moving background legible.
  // Split the wavelengths only at grazing incidence to avoid rainbow text.
  vec2 tangent = vec2(-normal.y, normal.x);
  vec2 spread = tangent * (.12 + .38 * lip) * uStrength;
  vec2 fringe = normal * (.015 + .21 * lip) * uStrength;
  vec4 col = source(hit);
  vec4 samples = .56 * col + .22 * (source(hit + spread) + source(hit - spread));
  vec4 red = source(hit - fringe), blue = source(hit + fringe);
  vec3 rgb = samples.rgb / max(samples.a, .0001);
  rgb.rb = mix(rgb.rb, vec2(red.r / max(red.a,.0001), blue.b / max(blue.a,.0001)),
               .26 + .42 * lip);

  float luma = dot(rgb, vec3(.2126, .7152, .0722));
  // Keep local contrast when a bright patch passes under white text or
  // shadows pass beneath dark ink. Controls can still opt for a clear tint.
  float adaptive = mix(max(0.0, luma - .40), max(0.0, .61 - luma), uDarkInk);
  float tint = clamp(uTint.a + .06 * uSelected + .025 * uHover + .19 * adaptive, 0.0, .86);
  rgb = mix(vec3(luma), rgb, 1.055);
  rgb = mix(rgb, uTint.rgb, tint);
  rgb = glassLight(rgb, depth, normal, p, contact, uStrain, uPressure, uSpecular);
  float alpha = coverage * max(col.a, min(1.0, tint + .10));
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * alpha, alpha);
}
