package dev.example.engine_acceptance

import android.graphics.BitmapFactory
import android.opengl.EGL14.*
import android.opengl.EGLConfig
import android.opengl.GLES30.*
import android.opengl.GLUtils
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.view.Surface
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.view.TextureRegistry
import java.nio.ByteBuffer
import java.nio.ByteOrder

// One private EGL context per scene. We never make the Flutter engine's own
// context current here. All GL calls, including cleanup, use the worker looper.
private class Window {
    private var display = EGL_NO_DISPLAY
    private var context = EGL_NO_CONTEXT
    private var target = EGL_NO_SURFACE
    private var initialized = false

    private fun config(samples: Int, depth: Int): EGLConfig? {
        val spec = intArrayOf(
            EGL_SURFACE_TYPE, EGL_WINDOW_BIT,
            EGL_RENDERABLE_TYPE, 0x40, // EGL_OPENGL_ES3_BIT_KHR
            EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
            EGL_DEPTH_SIZE, depth, EGL_SAMPLE_BUFFERS, if (samples == 0) 0 else 1,
            EGL_SAMPLES, samples, EGL_NONE,
        )
        val cfg = arrayOfNulls<EGLConfig>(1)
        val count = IntArray(1)
        if (!eglChooseConfig(display, spec, 0, cfg, 0, 1, count, 0)) return null
        return cfg.first()
    }

    fun attach(surface: Surface, width: Int, height: Int) {
        display = eglGetDisplay(EGL_DEFAULT_DISPLAY)
        check(display != EGL_NO_DISPLAY)
        val version = IntArray(2)
        check(eglInitialize(display, version, 0, version, 1))
        initialized = true
        val config = (if (width * height <= 1_000_000) config(4, 24) else null)
            ?: config(0, 24) ?: config(0, 16) ?: error("no_window")
        context = eglCreateContext(
            display, config, EGL_NO_CONTEXT,
            intArrayOf(EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE), 0
        )
        check(context != EGL_NO_CONTEXT)
        format = config
        resize(surface, width, height)
    }

    private lateinit var format: EGLConfig

    fun resize(surface: Surface, width: Int, height: Int) {
        if (target != EGL_NO_SURFACE) {
            check(eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT))
            check(eglDestroySurface(display, target))
            target = EGL_NO_SURFACE
        }
        target = eglCreateWindowSurface(display, format, surface, intArrayOf(EGL_NONE), 0)
        check(target != EGL_NO_SURFACE)
        check(eglMakeCurrent(display, target, target, context))
        glViewport(0, 0, width, height)
        glEnable(GL_DEPTH_TEST)
        // Opaque, two-sided surfaces. The untouched area stays transparent.
        glClearColor(0f, 0f, 0f, 0f)
    }

    fun swap() {
        check(eglSwapBuffers(display, target))
    }

    fun close() {
        if (!initialized) return
        initialized = false
        // Destroying the private unshared context reclaims all GL resources,
        // including any partially allocated before a shader or upload failure.
        eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT)
        if (target != EGL_NO_SURFACE) eglDestroySurface(display, target)
        if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context)
        eglReleaseThread()
        eglTerminate(display)
    }
}

private const val VERTEX = """#version 300 es
precision highp float;
layout(location=0) in vec3 base;
layout(location=1) in vec3 normal;
layout(location=2) in vec2 uv;
layout(location=3) in vec3 alternate;
layout(location=4) in vec2 altUV;
layout(location=5) in vec3 lid;
layout(location=6) in vec4 joints;
layout(location=7) in vec4 weights;
layout(location=8) in vec3 tint;
uniform mat4 viewProjection;
uniform mat4 bones[32];
uniform vec3 controls;
out highp vec3 surfaceNormal;
out highp vec4 atlasCoords;
out highp vec3 color;
void main() {
    ivec4 j = ivec4(joints);
    mat4 skin = bones[j.x] * weights.x + bones[j.y] * weights.y
              + bones[j.z] * weights.z + bones[j.w] * weights.w;
    vec3 p = mix(base, alternate, controls.x) + lid * controls.y;
    gl_Position = viewProjection * (skin * vec4(p, 1.0));
    surfaceNormal = mat3(skin) * normal;
    atlasCoords = vec4(uv, altUV);
    color = tint;
}
"""

private const val PIXEL = """#version 300 es
precision highp float;
uniform sampler2D atlas;
uniform vec3 controls;
in highp vec3 surfaceNormal;
in highp vec4 atlasCoords;
in highp vec3 color;
out vec4 outputColor;
void main() {
    // Two independently registered atlas charts. Blending the UVs would
    // pull unrelated texels through the face during the transition.
    vec3 first = atlasCoords.x < 0.0 ? vec3(1.0) : texture(atlas, atlasCoords.xy).rgb;
    vec3 second = atlasCoords.z < 0.0 ? vec3(1.0) : texture(atlas, atlasCoords.zw).rgb;
    vec3 baseColor = mix(first, second, controls.x) * color;
    vec3 n = surfaceNormal * inversesqrt(max(dot(surfaceNormal, surfaceNormal), 1e-8));
    float key = abs(dot(n, normalize(vec3(-.38, .56, .86))));
    float fill = abs(dot(n, normalize(vec3(.86, .39, -.25))));
    vec3 light = vec3(.924, .932, .955) + vec3(.176, .154, .128) * key
               + vec3(.012, .023, .048) * fill;
    vec3 lit = baseColor * light;
    if (controls.z > .5) {
        // Use derivative-width feathering at the boundaries of shadow bands.
        float w = max(.018, fwidth(key));
        float mid = smoothstep(.30 - w, .30 + w, key);
        float high = smoothstep(.73 - w, .73 + w, key);
        vec3 chroma = mix(vec3(dot(baseColor, vec3(.2126, .7152, .0722))), baseColor, 1.25);
        lit = chroma * (vec3(.69, .71, .82) + vec3(.27, .25, .17) * mid
                        + vec3(.21, .17, .10) * high);
    }
    outputColor = vec4(clamp(lit, 0.0, 1.0), 1.0);
}
"""

private const val STRIDE = 27
private const val MAX_BONES = 32
private const val MAX_EDGE = 4096

private fun shader(kind: Int, source: String): Int {
    val shader = glCreateShader(kind)
    glShaderSource(shader, source)
    glCompileShader(shader)
    val status = IntArray(1)
    glGetShaderiv(shader, GL_COMPILE_STATUS, status, 0)
    check(status[0] == GL_TRUE) { "GPU shader compile failed" }
    return shader
}

private fun uploadImage(image: ByteArray) {
    require(image.size in 1..16_777_216)
    val options = BitmapFactory.Options()
    options.inJustDecodeBounds = true
    BitmapFactory.decodeByteArray(image, 0, image.size, options)
    require(options.outWidth in 1..MAX_EDGE && options.outHeight in 1..MAX_EDGE)
    require(options.outMimeType == "image/jpeg" || options.outMimeType == "image/png")
    options.inJustDecodeBounds = false
    val bitmap = requireNotNull(BitmapFactory.decodeByteArray(image, 0, image.size, options))
    try {
        val ids = IntArray(1)
        glGenTextures(1, ids, 0)
        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, ids[0])
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        GLUtils.texImage2D(GL_TEXTURE_2D, 0, bitmap, 0)
        glGenerateMipmap(GL_TEXTURE_2D)
    } finally {
        bitmap.recycle()
    }
}

private class Actor(private val boneCount: Int) {
    private var view = -1
    private var palette = -1
    private var controls = -1
    private var count = 0

    fun upload(vertices: FloatArray, indices: IntArray, atlas: ByteArray) {
        require(boneCount in 1..MAX_BONES)
        require(vertices.size in STRIDE..(262144 * STRIDE) && vertices.size % STRIDE == 0)
        require(indices.size in 3..1500000 && indices.size % 3 == 0)
        val vertexCount = vertices.size / STRIDE
        require(vertices.all { it.isFinite() } && indices.all { it in 0 until vertexCount })
        for (base in vertices.indices step STRIDE) {
            var total = 0f
            for (i in 0..3) {
                val joint = vertices[base + 16 + i]
                val weight = vertices[base + 20 + i]
                require(joint.toInt() in 0 until boneCount && joint == joint.toInt().toFloat())
                require(weight in 0f..1f)
                total += weight
            }
            require(total in .999f..1.001f)
        }

        val program = glCreateProgram()
        for (id in intArrayOf(shader(GL_VERTEX_SHADER, VERTEX), shader(GL_FRAGMENT_SHADER, PIXEL))) {
            glAttachShader(program, id)
            glDeleteShader(id)
        }
        glLinkProgram(program)
        val status = IntArray(1)
        glGetProgramiv(program, GL_LINK_STATUS, status, 0)
        check(status[0] == GL_TRUE)
        glUseProgram(program)
        view = glGetUniformLocation(program, "viewProjection")
        palette = glGetUniformLocation(program, "bones[0]")
        controls = glGetUniformLocation(program, "controls")
        val sampler = glGetUniformLocation(program, "atlas")
        check(view >= 0 && palette >= 0 && controls >= 0 && sampler >= 0)
        glUniform1i(sampler, 0)

        val names = IntArray(2)
        glGenVertexArrays(1, names, 0)
        glBindVertexArray(names[0])
        glGenBuffers(2, names, 0)
        val v = ByteBuffer.allocateDirect(vertices.size * 4).order(ByteOrder.nativeOrder())
        v.asFloatBuffer().put(vertices)
        glBindBuffer(GL_ARRAY_BUFFER, names[0])
        glBufferData(GL_ARRAY_BUFFER, v.capacity(), v, GL_STATIC_DRAW)
        var offset = 0
        intArrayOf(3, 3, 2, 3, 2, 3, 4, 4, 3).forEachIndexed { index, width ->
            glEnableVertexAttribArray(index)
            glVertexAttribPointer(index, width, GL_FLOAT, false, STRIDE * 4, offset * 4)
            offset += width
        }
        val e = ByteBuffer.allocateDirect(indices.size * 4).order(ByteOrder.nativeOrder())
        e.asIntBuffer().put(indices)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, names[1])
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, e.capacity(), e, GL_STATIC_DRAW)
        count = indices.size
        uploadImage(atlas)
        check(glGetError() == GL_NO_ERROR)
    }

    fun draw(frame: FloatArray) {
        require(frame.size == 19 + 16 * boneCount && frame.all { it.isFinite() })
        require(frame[0] in 0f..1f && frame[1] in 0f..1f && frame[2] in 0f..1f)
        glClear(GL_COLOR_BUFFER_BIT or GL_DEPTH_BUFFER_BIT)
        glUniform3fv(controls, 1, frame, 0)
        glUniformMatrix4fv(view, 1, false, frame, 3)
        glUniformMatrix4fv(palette, boneCount, false, frame, 19)
        glDrawElements(GL_TRIANGLES, count, GL_UNSIGNED_INT, 0)
        check(glGetError() == GL_NO_ERROR)
    }
}

private fun MethodCall.number(name: String): Int = requireNotNull(argument<Int>(name))

private fun MethodCall.size(): Pair<Int, Int> {
    val w = number("width")
    val h = number("height")
    require(w in 1..MAX_EDGE && h in 1..MAX_EDGE && w * h <= 4_194_304)
    return w to h
}

private typealias Reply = MethodChannel.Result

/** A private channel per Flutter engine. No background loop or timer. */
internal class WiredGpu(
    messenger: BinaryMessenger, private val registry: TextureRegistry,
) {
    private val channel = MethodChannel(messenger, "wired/avatar_gpu")
    private val main = Handler(Looper.getMainLooper())
    private val scenes = mutableMapOf<Long, Scene>()
    @Volatile private var paused = false

    init {
        channel.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "create" -> {
                        val (w, h) = call.size()
                        val bones = call.number("bones")
                        require(bones in 1..MAX_BONES)
                        check(scenes.size < 4)
                        val producer = registry.createSurfaceProducer()
                        val scene = Scene(producer, bones)
                        scenes[producer.id()] = scene
                        scene.create(call, w, h, result)
                    }
                    "resize", "frame", "dispose" -> {
                        val id = requireNotNull(call.argument<Number>("id")).toLong()
                        val scene = scenes[id]
                        when {
                            call.method == "dispose" -> {
                                scene?.dispose()
                                result.success(null)
                            }
                            scene == null -> result.error("closed", null, null)
                            call.method == "resize" -> {
                                val (w, h) = call.size()
                                scene.resize(w, h, result)
                            }
                            else -> scene.frame(requireNotNull(call.argument("data")), result)
                        }
                    }
                    else -> result.notImplemented()
                }
            } catch (_: IllegalArgumentException) {
                result.error("invalid", null, null)
            } catch (_: Exception) {
                result.error("gpu_unavailable", null, null)
            }
        }
    }

    fun onPause() {
        paused = true
    }

    fun onResume() {
        if (!paused) return
        paused = false
        scenes.values.forEach { it.resume() }
    }

    fun close() {
        channel.setMethodCallHandler(null)
        scenes.values.toList().forEach { it.dispose() }
    }

    private inner class Scene(
        private val producer: TextureRegistry.SurfaceProducer,
        bones: Int,
    ) {
        private val id = producer.id()
        private val thread = HandlerThread("wired-gpu-$id").also { it.start() }
        private val queue = Handler(thread.looper)
        private val window = Window()
        private val actor = Actor(bones)
        @Volatile private var disposed = false
        private var last: FloatArray? = null
        private var rendering = false

        fun create(call: MethodCall, w: Int, h: Int, result: Reply) {
            try {
                producer.setSize(w, h)
                val surface = producer.surface
                run(result, id) {
                    window.attach(surface, w, h)
                    actor.upload(
                        requireNotNull(call.argument("vertices")),
                        requireNotNull(call.argument("indices")),
                        requireNotNull(call.argument("atlas")),
                    )
                }
            } catch (e: Exception) {
                dispose()
                throw e
            }
        }

        fun resize(w: Int, h: Int, result: Reply) {
            if (producer.width == w && producer.height == h) {
                result.success(null)
                return
            }
            try {
                producer.setSize(w, h)
                val surface = producer.surface
                run(result) { window.resize(surface, w, h) }
            } catch (e: Exception) {
                dispose()
                throw e
            }
        }

        fun frame(frame: FloatArray, result: Reply) {
            if (rendering) {
                result.error("busy", null, null)
                return
            }
            last = frame
            rendering = true
            run(result, frame = true) { draw(frame) }
        }

        fun resume() {
            last?.let { sample -> run(null) { draw(sample) } }
        }

        private fun draw(sample: FloatArray) {
            if (disposed || paused) return
            actor.draw(sample)
            if (!disposed && !paused) window.swap()
        }

        // Result is posted only after swap, so the host can bound submissions
        // without waiting for a fixed cycle or blocking either UI thread.
        private fun run(
            reply: Reply?, value: Any? = null, frame: Boolean = false,
            task: () -> Unit,
        ) {
            queue.post {
                val error = try {
                    if (!disposed) task()
                    null
                } catch (_: IllegalArgumentException) {
                    "invalid"
                } catch (_: Exception) {
                    "gpu_unavailable"
                } catch (_: OutOfMemoryError) {
                    "gpu_memory"
                }
                main.post {
                    if (frame) rendering = false
                    when {
                        disposed -> reply?.error("closed", null, null)
                        error != null -> {
                            dispose()
                            reply?.error(error, null, null)
                        }
                        else -> reply?.success(value)
                    }
                }
            }
        }

        fun dispose() {
            if (disposed) return
            disposed = true
            scenes.remove(id)
            last = null
            // Unregister on the platform thread before the engine detaches.
            // Abandoning the consumer also unblocks a driver waiting for space.
            queue.post { window.close() }
            thread.quitSafely()
            producer.release()
        }
    }
}
