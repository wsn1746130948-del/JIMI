#include <jni.h>
#include <speech.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cctype>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>

namespace {
// Additional nativeSpeak outcomes shared with LocalAssistantSpeech. Only
// compute failures can benefit from retrying the same text on another device.
constexpr jint kNumericalFailure = -9;
constexpr jint kNoAudio = -10;
constexpr jint kTruncated = -11;

struct Job {
    std::mutex mutex;
    std::condition_variable changed;
    bool motion;
    bool retry_cpu_speech = false; // Used only by the serial synthesis worker.
    std::atomic_bool stopped{false};
    speech_request* request = nullptr;

    explicit Job(bool motion_active) : motion(motion_active) {}

    // The worker sleeps between inference blocks. The Android UI thread only
    // publishes state and never waits for a frame, kernel or model load.
    bool ready() {
        std::unique_lock<std::mutex> lock(mutex);
        changed.wait(lock, [&] { return !motion || stopped; });
        return !stopped;
    }
};

// Java passes UTF-8 bytes. JNI's modified UTF-8 would split supplementary characters.
std::string bytes(JNIEnv* env, jbyteArray input) {
    const auto length = env->GetArrayLength(input);
    std::string value(length, '\0');
    env->GetByteArrayRegion(input, 0, length, reinterpret_cast<jbyte*>(value.data()));
    return value;
}

struct Engine {
    speech_model* model = nullptr;
    int rate = 0;
    std::array<std::string, 3> voices;
    ~Engine() { speech_model_free(model); }
};

std::string lower(std::string value) {
    for (auto& c : value) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return value;
}

struct Wave {
    FILE* file;
    Job& job;
    JNIEnv* env;
    jobject stream;
    jmethodID write_pcm;
    jclass out_of_memory;
    jshortArray pcm = nullptr;
    size_t capacity = 0;
    uint32_t samples = 0;
    speech_status output_status = SPEECH_OK;
};

// Clear the borrowed cancellation target before the owning request is freed,
// including when a backend throws while synthesizing.
struct ActiveRequest {
    Job& job;
    ~ActiveRequest() {
        std::lock_guard<std::mutex> lock(job.mutex);
        job.request = nullptr;
    }
};

int audio(const float* data, size_t count, void* context) {
    auto& wave = *static_cast<Wave*>(context);
    if (wave.job.stopped || (!wave.stream && !wave.job.ready())) return 1;
    // One 80 ms Qwen codec frame at 24 kHz. The sink consumes this
    // synchronously, so one JNI array can serve every frame of a request.
    std::array<int16_t, 1920> block;
    while (count > 0 && !wave.job.stopped) {
        const size_t n = std::min(count, block.size());
        for (size_t i = 0; i < n; ++i)
            block[i] = static_cast<int16_t>(std::lround(std::clamp(data[i], -1.0f, 1.0f) * 32767.0f));
        bool ok = false;
        if (wave.stream) {
            // speech.cpp invokes the audio sink synchronously on this worker.
            // Android owns the bounded PCM buffer; no WAV or main-thread message
            // is needed to make a codec block audible.
            if (wave.capacity != n) {
                if (wave.pcm) wave.env->DeleteLocalRef(wave.pcm);
                wave.pcm = wave.env->NewShortArray(static_cast<jsize>(n));
                wave.capacity = n;
            }
            if (wave.pcm) {
                wave.env->SetShortArrayRegion(wave.pcm, 0, static_cast<jsize>(n), block.data());
                if (!wave.env->ExceptionCheck())
                    ok = wave.env->CallBooleanMethod(wave.stream, wave.write_pcm, wave.pcm);
            } else {
                wave.output_status = SPEECH_ERROR_OUT_OF_MEMORY;
            }
            if (jthrowable error = wave.env->ExceptionOccurred()) {
                wave.env->ExceptionClear();
                if (wave.env->IsInstanceOf(error, wave.out_of_memory))
                    wave.output_status = SPEECH_ERROR_OUT_OF_MEMORY;
                wave.env->DeleteLocalRef(error);
                ok = false;
            }
        } else {
            ok = std::fwrite(block.data(), sizeof(int16_t), n, wave.file) == n;
        }
        if (!ok) {
            if (wave.output_status == SPEECH_OK) wave.output_status = SPEECH_ERROR_IO;
            return 1;
        }
        wave.samples += n;
        data += n;
        count -= n;
    }
    return wave.job.ready() ? 0 : 1;
}

bool header(FILE* file, uint32_t samples, uint32_t rate) {
    // Android arm64 is little-endian; describe exactly the samples accepted by the output sink.
    std::array<uint8_t, 44> h{};
    memcpy(h.data(), "RIFF", 4);
    memcpy(h.data()+8, "WAVEfmt ", 8);
    memcpy(h.data()+36, "data", 4);
    auto put = [&](size_t offset, uint32_t value) { memcpy(h.data()+offset, &value, sizeof(value)); };
    put(4, 36 + samples * 2); put(16, 16); h[20] = h[22] = 1;
    put(24, rate); put(28, rate * 2); h[32] = 2; h[34] = 16; put(40, samples * 2);
    return std::fseek(file, 0, SEEK_SET) == 0 && std::fwrite(h.data(), 1, h.size(), file) == h.size();
}
}

#define NATIVE(name) Java_com_jimi_updatenative_LocalAssistantSpeech_##name

extern "C" JNIEXPORT jlong JNICALL NATIVE(nativeLoad)(JNIEnv* env, jclass, jbyteArray path, jint threads, jboolean gpu) {
    try {
        // ggml enumerates all compiled devices even for a CPU load. A CPU-only
        // restart after a bad graphics driver must avoid probing that driver.
#if defined(__ANDROID__)
        static std::once_flag backend_policy;
        std::call_once(backend_policy, [gpu] {
            if (!gpu) setenv("GGML_DISABLE_VULKAN", "1", 0);
        });
#endif
        std::unique_ptr<Engine> engine(new Engine());
        speech_load_params* raw = nullptr;
        if (speech_load_params_new(&raw) != SPEECH_OK) return 0;
        std::unique_ptr<speech_load_params, decltype(&speech_load_params_free)> params(raw, speech_load_params_free);
        if (speech_load_params_set_device(raw, gpu ? "gpu" : "cpu") != SPEECH_OK ||
            speech_load_params_set_threads(raw, threads) != SPEECH_OK ||
            speech_model_load(bytes(env, path).c_str(), raw, &engine->model) != SPEECH_OK) return 0;
        speech_model_info* info = nullptr;
        if (speech_model_get_info(engine->model, &info) != SPEECH_OK) return 0;
        std::unique_ptr<speech_model_info, decltype(&speech_model_info_free)> metadata(info, speech_model_info_free);
        engine->rate = speech_model_info_sample_rate(info);
        if (engine->rate != 24000) return 0;
        const char* keys[] = {"vivian", "ono_anna", "serena"};
        for (size_t i = 0; i < speech_model_info_voice_count(info); ++i) {
            const char* name = speech_model_info_voice_name(info, i);
            for (size_t v = 0; v < 3; ++v) if (lower(name) == keys[v]) engine->voices[v] = name;
        }
        for (const auto& name : engine->voices) if (name.empty()) return 0;
        return reinterpret_cast<jlong>(engine.release());
    } catch (...) { return 0; }
}

extern "C" JNIEXPORT void JNICALL NATIVE(nativeUnload)(JNIEnv*, jclass, jlong engine) {
    delete reinterpret_cast<Engine*>(engine);
}
extern "C" JNIEXPORT jlong JNICALL NATIVE(nativeNewJob)(JNIEnv*, jclass, jboolean motion) {
    return reinterpret_cast<jlong>(new(std::nothrow) Job(motion));
}
extern "C" JNIEXPORT void JNICALL NATIVE(nativeFreeJob)(JNIEnv*, jclass, jlong job) {
    delete reinterpret_cast<Job*>(job);
}
extern "C" JNIEXPORT void JNICALL NATIVE(nativeCancel)(JNIEnv*, jclass, jlong handle) {
    auto& job = *reinterpret_cast<Job*>(handle);
    std::lock_guard<std::mutex> lock(job.mutex);
    job.stopped = true;
    if (job.request) speech_request_cancel(job.request);
    job.changed.notify_all();
}
extern "C" JNIEXPORT void JNICALL NATIVE(nativeSetMotion)(JNIEnv*, jclass, jlong handle, jboolean active) {
    auto& job = *reinterpret_cast<Job*>(handle);
    std::lock_guard<std::mutex> lock(job.mutex);
    job.motion = active;
    if (!active) job.changed.notify_all();
}
extern "C" JNIEXPORT jboolean JNICALL NATIVE(nativeAwaitIdle)(JNIEnv*, jclass, jlong handle) {
    return reinterpret_cast<Job*>(handle)->ready();
}
extern "C" JNIEXPORT void JNICALL NATIVE(nativeRetryCpuSpeech)(JNIEnv*, jclass, jlong handle) {
    reinterpret_cast<Job*>(handle)->retry_cpu_speech = true;
}
extern "C" JNIEXPORT jint JNICALL NATIVE(nativeSpeak)(JNIEnv* env, jclass, jlong engine_ptr, jlong job_ptr,
                                                       jbyteArray text, jint voice, jbyteArray output, jobject stream) {
    auto& engine = *reinterpret_cast<Engine*>(engine_ptr);
    auto& job = *reinterpret_cast<Job*>(job_ptr);
    try {
        if (!job.ready()) return SPEECH_CANCELLED;
        if (voice < 0 || voice >= 3) return SPEECH_ERROR_INVALID_ARGUMENT;
        speech_request* raw = nullptr;
        auto status = speech_request_new(engine.model, &raw);
        if (status != SPEECH_OK) return status;
        std::unique_ptr<speech_request, decltype(&speech_request_free)> request(raw, speech_request_free);
        if (job.retry_cpu_speech) {
            // The retry has the same Chinese text and speaker. Reduce variation in
            // the semantic codes only; keep the acoustic predictor's normal voice.
            job.retry_cpu_speech = false;
            status = speech_request_set_bool(raw, SPEECH_OPT_DO_SAMPLE, 0);
            if (status != SPEECH_OK) return status;
        }
        const std::string words = bytes(env, text);
        if ((status = speech_request_set_text(raw, words.c_str())) != SPEECH_OK ||
            (status = speech_request_set_string(raw, SPEECH_OPT_VOICE, engine.voices[voice].c_str())) != SPEECH_OK ||
            (status = speech_request_set_string(raw, SPEECH_OPT_LANGUAGE, "zh")) != SPEECH_OK ||
            (status = speech_request_set_float(raw, SPEECH_OPT_MAX_SECONDS, 45.0)) != SPEECH_OK) return status;
        std::unique_ptr<FILE, decltype(&std::fclose)> output_file(nullptr, std::fclose);
        jmethodID write_pcm = nullptr;
        jclass out_of_memory = nullptr;
        if (stream) {
            out_of_memory = env->FindClass("java/lang/OutOfMemoryError");
            if (!out_of_memory) { env->ExceptionClear(); return SPEECH_ERROR_OUT_OF_MEMORY; }
            jclass sink_type = env->GetObjectClass(stream);
            if (!sink_type) { env->ExceptionClear(); return SPEECH_ERROR_OUT_OF_MEMORY; }
            write_pcm = env->GetMethodID(sink_type, "writePcm", "([S)Z");
            env->DeleteLocalRef(sink_type);
            if (!write_pcm) { env->ExceptionClear(); return SPEECH_ERROR_INTERNAL; }
        } else {
            if (!output) return SPEECH_ERROR_INVALID_ARGUMENT;
            output_file.reset(std::fopen(bytes(env, output).c_str(), "wb"));
            if (!output_file || !header(output_file.get(), 0, engine.rate)) return SPEECH_ERROR_IO;
        }
        Wave wave{output_file.get(), job, env, stream, write_pcm, out_of_memory};
        {
            std::lock_guard<std::mutex> lock(job.mutex);
            if (job.stopped) return SPEECH_CANCELLED;
            job.request = raw;
        }
        {
            ActiveRequest active{job};
            status = speech_synthesize(raw, audio, &wave);
        }
        if (job.stopped) return SPEECH_CANCELLED;
        if (wave.output_status != SPEECH_OK) return wave.output_status;
        if (status == SPEECH_ERROR_OUT_OF_RANGE) {
            // The pinned speech.cpp reports nonfinite samples without an
            // offending option. Its sampler can also overflow on model logits.
            // Input length or voice errors have their own option and stay -3.
            const char* option = speech_last_error_option();
            if (!option || std::strcmp(option, "temperature") == 0 ||
                std::strcmp(option, "code_predictor_temperature") == 0 ||
                std::strcmp(option, "repetition_penalty") == 0)
                return kNumericalFailure;
        }
        if (status != SPEECH_OK) return status;
        switch (speech_result_stop(speech_request_result(raw))) {
        case SPEECH_STOP_CANCELLED: return SPEECH_CANCELLED;
        case SPEECH_STOP_MAX_SECONDS:
        case SPEECH_STOP_MODEL_LIMIT: return kTruncated;
        case SPEECH_STOP_COMPLETE: break;
        default: return SPEECH_ERROR_INTERNAL;
        }
        if (!wave.samples) return kNoAudio;
        if (stream) return SPEECH_OK;
        if (!header(output_file.get(), wave.samples, engine.rate)) return SPEECH_ERROR_IO;
        return std::fclose(output_file.release()) == 0 ? SPEECH_OK : SPEECH_ERROR_IO;
    } catch (...) { return SPEECH_ERROR_INTERNAL; }
}
