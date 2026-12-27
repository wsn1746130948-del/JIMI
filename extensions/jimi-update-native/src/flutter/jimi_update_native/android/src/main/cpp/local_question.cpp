#include <dlfcn.h>
#include <jni.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>
#include "llama.h"

namespace {
// The Maven AAR ships ELF libraries but no Prefab link target. Bind its public, pinned C ABI.
// Loading at the first enabled request keeps the inference backend off the app's startup path.
#define LLAMA_FUNCTIONS(X) \
    X(llama_backend_init) X(llama_log_set) X(llama_model_default_params) X(llama_model_load_from_file) X(llama_model_free) \
    X(llama_model_get_vocab) X(llama_context_default_params) X(llama_init_from_model) X(llama_free) \
    X(llama_tokenize) X(llama_token_to_piece) X(llama_vocab_is_eog) X(llama_batch_get_one) X(llama_decode) X(llama_get_logits_ith) \
    X(llama_sampler_chain_default_params) X(llama_sampler_chain_init) X(llama_sampler_chain_add) \
    X(llama_sampler_init_top_k) X(llama_sampler_init_top_p) X(llama_sampler_init_temp) \
    X(llama_sampler_init_dist) X(llama_sampler_sample) X(llama_sampler_free)

struct Runtime {
#define DECLARE(fn) decltype(&::fn) fn = nullptr;
    LLAMA_FUNCTIONS(DECLARE)
#undef DECLARE
    bool ready = false;
    Runtime() {
        void *lib = dlopen("libllama.so", RTLD_NOW | RTLD_LOCAL);
        if (!lib) return;
#define LOAD(fn) fn = reinterpret_cast<decltype(fn)>(dlsym(lib, #fn)); if (!fn) { dlclose(lib); return; }
        LLAMA_FUNCTIONS(LOAD)
#undef LOAD
        llama_log_set([](ggml_log_level, const char *, void *) {}, nullptr);
        llama_backend_init();
        ready = true;
        // The backend is process-wide. Only the small shared library handle survives requests.
    }
};

bool append_tokens(Runtime &rt, const llama_vocab *vocab, const std::string &text,
                   bool first, bool parse_markers, std::vector<llama_token> &out) {
    if (text.empty()) return true;
    std::vector<llama_token> buffer(text.size() + 8);
    int count = rt.llama_tokenize(vocab, text.data(), static_cast<int32_t>(text.size()), buffer.data(),
                                  static_cast<int32_t>(buffer.size()), first, parse_markers);
    if (count <= 0) return false;
    out.insert(out.end(), buffer.begin(), buffer.begin() + count);
    return true;
}

using Context = std::unique_ptr<llama_context, decltype(&llama_free)>;

Context open_turn(Runtime &rt, llama_model *model, const std::string &prompt, const std::string &prefix, int threads) {
    const auto *vocab = rt.llama_model_get_vocab(model);
    Context ctx(nullptr, rt.llama_free);
    std::vector<llama_token> tokens;
    // Special markers are recognized solely in these two internal ChatML fragments.
    if (!append_tokens(rt, vocab, "<|im_start|>user\n", true, true, tokens) ||
        !append_tokens(rt, vocab, prompt, false, false, tokens) ||
        !append_tokens(rt, vocab, "<|im_end|>\n<|im_start|>assistant\n", false, true, tokens) ||
        !append_tokens(rt, vocab, prefix, false, false, tokens) || tokens.size() + 48 > 2048) return ctx;
    auto cp = rt.llama_context_default_params();
    // Only this prompt and at most 48 generated tokens live in the KV cache.
    cp.n_ctx = static_cast<uint32_t>((tokens.size() + 48 + 63) / 64 * 64);
    cp.n_batch = cp.n_ctx;
    cp.n_ubatch = std::min<uint32_t>(128, cp.n_batch);
    cp.n_threads = cp.n_threads_batch = std::clamp(threads, 1, 2);
    ctx.reset(rt.llama_init_from_model(model, cp));
    if (ctx && rt.llama_decode(ctx.get(), rt.llama_batch_get_one(tokens.data(), tokens.size())) != 0) ctx.reset();
    return ctx;
}

int rank_choices(Runtime &rt, llama_model *model, const std::string &prompt,
                 const std::vector<std::string> &choices, int threads) {
    if (choices.empty()) return -1;
    if (choices.size() == 1) return 0;
    const auto *vocab = rt.llama_model_get_vocab(model);
    std::vector<llama_token> letters;
    for (size_t i = 0; i < choices.size(); ++i) {
        std::string letter(1, static_cast<char>('A' + i));
        if (!append_tokens(rt, vocab, letter, false, false, letters) || letters.size() != i + 1) return -1;
    }
    // Small models often prefer one answer letter regardless of its text. Score each
    // candidate at every position, then compare the candidates' mean centered logits.
    const size_t count = choices.size();
    std::vector<double> scores(count, 0.0);
    for (size_t rotate = 0; rotate < count; ++rotate) {
        std::string request = "以下是用户想问问题的背景：\n" + prompt + "\n备选问题：";
        for (size_t letter = 0; letter < count; ++letter) {
            request += "\n" + std::string(1, static_cast<char>('A' + letter)) +
                       ". " + choices[(letter + rotate) % count];
        }
        request += "\n选出最符合用户近期想法的问题，只回答该选项的字母。";
        auto ctx = open_turn(rt, model, request, "", threads);
        if (!ctx) return -1;
        const float *logits = rt.llama_get_logits_ith(ctx.get(), -1);
        if (!logits) return -1;
        double center = 0;
        for (auto id : letters) {
            if (!std::isfinite(logits[id])) return -1;
            center += logits[id] / static_cast<double>(count);
        }
        for (size_t letter = 0; letter < count; ++letter) {
            scores[(letter + rotate) % count] += (logits[letters[letter]] - center) / count;
        }
    }
    int best = static_cast<int>(std::max_element(scores.begin(), scores.end()) - scores.begin());
    for (size_t other = 0; other < count; ++other) {
        if (static_cast<int>(other) != best && scores[best] - scores[other] < 0.15) return -1;
    }
    return best;
}

std::string question(const char *path, const std::string &prompt, const std::string &prefix,
                     const std::vector<std::string> &choices, int threads, int seed, int &chosen) {
    static Runtime rt;
    if (!rt.ready || prompt.empty() || prompt.size() > 1920 || prefix.size() > 96 || choices.size() > 3) return {};
    auto mp = rt.llama_model_default_params();
    mp.n_gpu_layers = 0;
    std::unique_ptr<llama_model, decltype(rt.llama_model_free)> model(
        rt.llama_model_load_from_file(path, mp), rt.llama_model_free);
    if (!model) return {};
    chosen = rank_choices(rt, model.get(), prompt, choices, threads);
    const auto *vocab = rt.llama_model_get_vocab(model.get());
    auto ctx = open_turn(rt, model.get(), chosen < 0 ? prompt : prompt + "\n优先话题：" + choices[chosen], prefix, threads);
    if (!ctx) return {};
    std::unique_ptr<llama_sampler, decltype(rt.llama_sampler_free)> sampler(
        rt.llama_sampler_chain_init(rt.llama_sampler_chain_default_params()), rt.llama_sampler_free);
    if (!sampler) return {};
    rt.llama_sampler_chain_add(sampler.get(), rt.llama_sampler_init_top_k(32));
    rt.llama_sampler_chain_add(sampler.get(), rt.llama_sampler_init_top_p(0.9f, 1));
    rt.llama_sampler_chain_add(sampler.get(), rt.llama_sampler_init_temp(0.70f));
    rt.llama_sampler_chain_add(sampler.get(), rt.llama_sampler_init_dist(static_cast<uint32_t>(seed)));
    std::string text = prefix;
    for (int i = 0; i < 48; ++i) {
        llama_token id = rt.llama_sampler_sample(sampler.get(), ctx.get(), -1);
        if (rt.llama_vocab_is_eog(vocab, id)) return text.size() > prefix.size() ? text : "";
        char piece[256];
        int size = rt.llama_token_to_piece(vocab, id, piece, sizeof(piece), 0, false);
        if (size < 0) return {};
        text.append(piece, size);
        // The model also writes a heading-like question followed by a newline or
        // Chinese full stop. Let Python validate just that complete first sentence.
        auto end = text.find_first_of("\n\r?");
        for (const char *mark : {"？", "。"}) end = std::min(end, text.find(mark));
        if (end != std::string::npos) {
            if (end <= prefix.size()) return {};
            return text.substr(0, end) + (text[end] == '?' || text.compare(end, 3, "？") == 0 ? "？" : "");
        }
        if (rt.llama_decode(ctx.get(), rt.llama_batch_get_one(&id, 1)) != 0) break;
    }
    return {};
}

std::string bytes(JNIEnv *env, jbyteArray value) {
    if (!value) return {};
    std::string out(env->GetArrayLength(value), '\0');
    env->GetByteArrayRegion(value, 0, static_cast<jsize>(out.size()), reinterpret_cast<jbyte *>(out.data()));
    return out;
}
} // namespace

extern "C" JNIEXPORT jbyteArray JNICALL
Java_com_jimi_updatenative_LocalQuestionGenerator_nativeQuestion(
        JNIEnv *env, jclass, jstring path, jbyteArray prompt, jbyteArray prefix,
        jobjectArray candidates, jint threads, jint seed) {
    const char *file = env->GetStringUTFChars(path, nullptr);
    if (!file) return nullptr;
    std::string result;
    int chosen = -1;
    try {
        std::vector<std::string> choices;
        const auto count = env->GetArrayLength(candidates);
        if (count <= 3) {
            for (jsize i = 0; i < count; ++i) {
                auto array = static_cast<jbyteArray>(env->GetObjectArrayElement(candidates, i));
                choices.push_back(bytes(env, array));
                env->DeleteLocalRef(array);
            }
            result = question(file, bytes(env, prompt), bytes(env, prefix), choices, threads, seed, chosen);
        }
    } catch (...) {
        // Allocation or malformed-model failures are handled by the ordinary local fallback.
    }
    env->ReleaseStringUTFChars(path, file);
    if (env->ExceptionCheck()) return nullptr;
    // First byte is the bounded selected index + 1. Text remains valid UTF-8 (including supplementary planes).
    result.insert(result.begin(), static_cast<char>(chosen + 1));
    jbyteArray data = env->NewByteArray(static_cast<jsize>(result.size()));
    if (data) env->SetByteArrayRegion(data, 0, static_cast<jsize>(result.size()),
                                     reinterpret_cast<const jbyte *>(result.data()));
    return data;
}
