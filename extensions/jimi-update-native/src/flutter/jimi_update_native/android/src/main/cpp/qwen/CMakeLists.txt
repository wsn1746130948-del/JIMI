# All source inputs are pinned and bundled so an APK build needs no GitHub login or model download.
set(bundle "${CMAKE_CURRENT_SOURCE_DIR}/sources.tar.gz")
file(SHA256 "${bundle}" source_hash)
# Archive members intentionally use fixed timestamps. A content-keyed path
# ensures Ninja also rebuilds changed C++ files when the archive is replaced.
string(SUBSTRING "${source_hash}" 0 10 source_key)
set(vendor "${CMAKE_CURRENT_BINARY_DIR}/v${source_key}")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${bundle}")
if(NOT EXISTS "${vendor}/${source_hash}.stamp")
    file(ARCHIVE_EXTRACT INPUT "${bundle}" DESTINATION "${vendor}")
    file(WRITE "${vendor}/${source_hash}.stamp" "")
endif()
set(shader_bundle "${CMAKE_CURRENT_SOURCE_DIR}/vulkan-shaders.tar.gz")
file(SHA256 "${shader_bundle}" shader_hash)
string(SUBSTRING "${shader_hash}" 0 10 shader_key)
set(JIMI_QWEN_SHADER_DIR "${CMAKE_CURRENT_BINARY_DIR}/s${shader_key}")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${shader_bundle}")
if(NOT EXISTS "${JIMI_QWEN_SHADER_DIR}/${shader_hash}.stamp")
    file(MAKE_DIRECTORY "${JIMI_QWEN_SHADER_DIR}")
    file(ARCHIVE_EXTRACT INPUT "${shader_bundle}" DESTINATION "${JIMI_QWEN_SHADER_DIR}")
    file(WRITE "${JIMI_QWEN_SHADER_DIR}/${shader_hash}.stamp" "")
endif()
# The upstream build cross-compiles a host tool and calls glslc. The release
# source bundle already includes its generated SPIR-V, built from the same
# pinned revision. Gradle therefore needs only the existing Android NDK.
set(JIMI_QWEN_VENDOR "${vendor}")
set(JIMI_ANDROID_VULKAN_LOADER "${CMAKE_CURRENT_SOURCE_DIR}/android-vulkan-loader.cpp")
configure_file("${CMAKE_CURRENT_SOURCE_DIR}/vulkan.cmake"
    "${vendor}/ggml/src/ggml-vulkan/CMakeLists.txt" COPYONLY)
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(GGML_NATIVE OFF CACHE BOOL "" FORCE)
set(GGML_OPENMP OFF CACHE BOOL "" FORCE)
set(GGML_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(GGML_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(GGML_CCACHE OFF CACHE BOOL "" FORCE)
set(GGML_CPU_ARM_ARCH "armv8-a" CACHE STRING "" FORCE)
set(GGML_VULKAN ON CACHE BOOL "" FORCE)
add_subdirectory("${vendor}/ggml" g EXCLUDE_FROM_ALL)
set(s "${vendor}/speech/src")
file(GLOB qwen_sources "${s}/families/qwen3-tts/*.cpp")
file(GLOB common_sources "${s}/common/*.cpp")
add_library(jimi_tts_core STATIC ${qwen_sources} ${common_sources}
    "${s}/engines/qwen3-tts-engine.cpp" "${s}/api/speech.cpp" "${s}/api/info.cpp"
    "${s}/api/request.cpp")
target_compile_features(jimi_tts_core PUBLIC cxx_std_17)
target_include_directories(jimi_tts_core PUBLIC "${vendor}/speech/include"
    PRIVATE "${s}/common" "${s}/families" "${s}/engines")
target_compile_definitions(jimi_tts_core PRIVATE SPEECH_FAMILY_QWEN3_TTS SPEECH_VERSION="0.11.3")
target_link_libraries(jimi_tts_core PRIVATE ggml::ggml)
add_library(jimi_qwen_tts SHARED qwen_jni.cpp)
target_link_libraries(jimi_qwen_tts PRIVATE jimi_tts_core)
target_link_options(jimi_qwen_tts PRIVATE "-Wl,--exclude-libs,ALL" "-Wl,--version-script=${CMAKE_CURRENT_SOURCE_DIR}/exports.map")
set_property(TARGET jimi_qwen_tts APPEND PROPERTY LINK_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/exports.map")
