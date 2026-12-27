# Android release recipe for the pinned ggml backend. The helper generates a
# manifest, so removed shaders from an incremental build cannot get relinked.
include("${JIMI_QWEN_SHADER_DIR}/sources.cmake")
ggml_add_backend_library(ggml-vulkan
    ggml-vulkan.cpp ggml-vulkan-buffers.cpp ggml-vulkan-debug.cpp
    "${JIMI_ANDROID_VULKAN_LOADER}" ${JIMI_QWEN_SHADER_SOURCES})
set_target_properties(ggml-vulkan PROPERTIES
    CXX_VISIBILITY_PRESET hidden VISIBILITY_INLINES_HIDDEN ON)
target_include_directories(ggml-vulkan BEFORE PRIVATE
    "${JIMI_QWEN_SHADER_DIR}"
    "${JIMI_QWEN_VENDOR}/Vulkan-Headers/include"
    "${JIMI_QWEN_VENDOR}/SPIRV-Headers/include")
# An unavailable vendor Vulkan loader must never prevent the CPU engine's JNI
# library from loading. ggml gets all Vulkan entry points from this resolver.
target_link_libraries(ggml-vulkan PRIVATE dl)
