// Two overlapping triangles with opposite winding and distinct depths.
// The foreground uses the first and last texels of a red/green/blue atlas.
// The middle texel is a trap for accidental interpolation of UV locations.
#include <EGL/egl.h>
#include <GLES3/gl3.h>

#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>

#include "shader.h"

int main() {
  EGLDisplay d = eglGetDisplay(EGL_DEFAULT_DISPLAY);
  assert(d != EGL_NO_DISPLAY);
  assert(eglInitialize(d, nullptr, nullptr));
  EGLint spec[] = {EGL_SURFACE_TYPE,
                   EGL_PBUFFER_BIT,
                   EGL_RENDERABLE_TYPE,
                   0x40,
                   EGL_RED_SIZE,
                   8,
                   EGL_GREEN_SIZE,
                   8,
                   EGL_BLUE_SIZE,
                   8,
                   EGL_ALPHA_SIZE,
                   8,
                   EGL_DEPTH_SIZE,
                   24,
                   EGL_NONE};
  EGLConfig cfg;
  EGLint n;
  assert(eglChooseConfig(d, spec, &cfg, 1, &n));
  assert(n == 1);
  EGLint opt[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
  EGLContext ctx = eglCreateContext(d, cfg, EGL_NO_CONTEXT, opt);
  assert(ctx != EGL_NO_CONTEXT);
  EGLint sizes[] = {EGL_WIDTH, 100, EGL_HEIGHT, 100, EGL_NONE};
  EGLSurface s = eglCreatePbufferSurface(d, cfg, sizes);
  assert(s != EGL_NO_SURFACE);
  assert(eglMakeCurrent(d, s, s, ctx));
  printf("Renderer %s, GLES %s\n", glGetString(GL_RENDERER),
         glGetString(GL_VERSION));
  auto p = glCreateProgram();
  for (auto src : {VERTEX, PIXEL}) {
    auto shader =
        glCreateShader(src == VERTEX ? GL_VERTEX_SHADER : GL_FRAGMENT_SHADER);
    glShaderSource(shader, 1, &src, nullptr);
    glCompileShader(shader);
    GLint ok;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (!ok) {
      char log[1024];
      glGetShaderInfoLog(shader, sizeof log, nullptr, log);
      fprintf(stderr, "%s\n", log);
      return 1;
    }
    glAttachShader(p, shader);
    glDeleteShader(shader);
  }
  glLinkProgram(p);
  GLint ok;
  glGetProgramiv(p, GL_LINK_STATUS, &ok);
  assert(ok);
  glUseProgram(p);
  auto vp = glGetUniformLocation(p, "viewProjection"),
       bones = glGetUniformLocation(p, "bones[0]"),
       ctl = glGetUniformLocation(p, "controls"),
       atlas = glGetUniformLocation(p, "atlas");
  assert(vp >= 0 && bones >= 0 && ctl >= 0 && atlas >= 0);
  GLfloat m[] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
  glUniformMatrix4fv(vp, 1, false, m);
  glUniform1i(atlas, 0);
  GLuint tex;
  glGenTextures(1, &tex);
  glBindTexture(GL_TEXTURE_2D, tex);
  unsigned char colors[] = {160, 0, 0, 255, 0, 160, 0, 255, 0, 0, 160, 255};
  glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 3, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE,
               colors);
  glGenerateMipmap(GL_TEXTURE_2D);
  std::vector<float> v;
  for (int i = 0; i < 2; i++) {
    float z = .45f * (2 * i - 1);
    for (int j = 0; j < 3; j++) {
      float x = (j - 1) * .45f, y = (j == 1 ? .45f : -.45f);
      float u = (i == 0 ? 1.f / 6 : -1.f), u2 = (i == 0 ? 5.f / 6 : -1.f);
      v.insert(v.end(), {x,   y, z, 0, 0, 1, u,  .5, x + .2f, y, z, u2, .5, 0,
                         .6f, 0, 0, 1, 0, 0, .5, .5, 0,       0, 1, 1,  1});
    }
  }
  GLuint indices[] = {0, 1, 2, 3, 5, 4};
  GLuint vao, b[2];
  glGenVertexArrays(1, &vao);
  glBindVertexArray(vao);
  glGenBuffers(2, b);
  glBindBuffer(GL_ARRAY_BUFFER, b[0]);
  glBufferData(GL_ARRAY_BUFFER, v.size() * 4, v.data(), GL_STATIC_DRAW);
  glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, b[1]);
  glBufferData(GL_ELEMENT_ARRAY_BUFFER, sizeof indices, indices,
               GL_STATIC_DRAW);
  int k = 0;
  unsigned long offset = 0;
  for (auto n : {3, 3, 2, 3, 2, 3, 4, 4, 3}) {
    glEnableVertexAttribArray(k);
    glVertexAttribPointer(k++, n, GL_FLOAT, false, 27 * 4, (void*)offset);
    offset += 4 * n;
  }
  glEnable(GL_DEPTH_TEST);
  glViewport(0, 0, 100, 100);
  glClearColor(0, 0, 0, 0);
  auto check = [&](float smile, float blink, int toon, float move, int x, int y,
                   int expected) {
    GLfloat mats[32];
    std::copy_n(m, 16, mats);
    std::copy_n(m, 16, mats + 16);
    mats[16 + 12] = move;
    glUniformMatrix4fv(bones, 2, false, mats);
    glUniform3f(ctl, smile, blink, toon);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, nullptr);
    unsigned char rgba[4];
    glReadPixels(x, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    assert(glGetError() == GL_NO_ERROR);
    unsigned r = rgba[0], g = rgba[1], b = rgba[2], a = rgba[3];
    printf(
        "smile=%.2f blink=%.2f toon=%d boneTranslation=%.2f xy=(%d,%d) "
        "rgba=(%u,%u,%u,%u)\n",
        smile, blink, toon, move, x, y, r, g, b, a);
    if (expected == 1) assert(a == 255 && g < 10 && r >= 140 && b < 10);
    if (expected == 2) assert(a == 255 && g < 10 && r >= 68 && b >= 68);
    if (expected == 3) assert(a == 255 && g < 10 && b >= 140 && r < 10);
    if (expected == 0) assert(a == 0 && r == 0 && g == 0 && b == 0);
    return r;
  };
  auto first = check(0, 0, 0, 0, 50, 50, 1);
  check(.5, 0, 0, 0, 50, 50, 2);
  check(1, 0, 0, 0, 60, 50, 3);
  check(0, 0, 0, 0, 50, 80, 0);
  check(0, 1, 0, 0, 50, 80, 1);
  check(0, 1, 0, 0, 50, 50, 0);
  check(0, 0, 0, 1, 50, 50, 0);
  check(0, 0, 0, 1, 75, 50, 1);
  assert(check(0, 0, 1, 0, 50, 50, 1) != first);
  glDeleteTextures(1, &tex);
  glDeleteVertexArrays(1, &vao);
  glDeleteBuffers(2, b);
  glDeleteProgram(p);
  assert(eglMakeCurrent(d, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT));
  assert(eglDestroySurface(d, s));
  assert(eglDestroyContext(d, ctx));
  assert(eglTerminate(d));
  puts("GLES assertions passed.");
}
