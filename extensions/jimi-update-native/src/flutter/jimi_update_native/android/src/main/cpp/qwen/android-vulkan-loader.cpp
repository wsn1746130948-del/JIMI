#include <dlfcn.h>
#include <vulkan/vulkan.h>

// ggml retains Vulkan function pointers in its process-wide registry. Keep
// the corresponding driver handle for exactly that lifetime. On a device
// without Vulkan, ggml's version probe gets null and registers no GPU.
static void* loader_symbol(const char* name) {
    static void* loader = dlopen("libvulkan.so", RTLD_NOW | RTLD_LOCAL);
    return loader ? dlsym(loader, name) : nullptr;
}

extern "C" VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vkGetInstanceProcAddr(VkInstance instance, const char* name) {
    static const auto resolve = reinterpret_cast<PFN_vkGetInstanceProcAddr>(loader_symbol("vkGetInstanceProcAddr"));
    static const bool core_available = loader_symbol("vkGetDeviceProcAddr") && loader_symbol("vkCmdCopyBuffer");
    return resolve && core_available ? resolve(instance, name) : nullptr;
}

extern "C" VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vkGetDeviceProcAddr(VkDevice device, const char* name) {
    static const auto resolve = reinterpret_cast<PFN_vkGetDeviceProcAddr>(loader_symbol("vkGetDeviceProcAddr"));
    return resolve ? resolve(device, name) : nullptr;
}

extern "C" VKAPI_ATTR void VKAPI_CALL vkCmdCopyBuffer(VkCommandBuffer cmd, VkBuffer src, VkBuffer dst,
                                                       uint32_t count, const VkBufferCopy* regions) {
    // Devices can only reach this Vulkan 1.0 core operation after registration.
    static const auto copy = reinterpret_cast<PFN_vkCmdCopyBuffer>(loader_symbol("vkCmdCopyBuffer"));
    copy(cmd, src, dst, count, regions);
}
