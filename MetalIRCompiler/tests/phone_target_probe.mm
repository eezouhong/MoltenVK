// Phone-target proof for the macOS plugin: compiles one SPIR-V stage through the plugin, writes the metallib, loads
// it on this Mac's device and makes the entry function. Prints one JSON line with the plugin identity, the compile
// status and error, and whether Metal loaded the library. The caller reads the target and AIR/MSL versions from the
// written metallib.
// usage: phone_target_probe PLUGIN.dylib SHADER.spv STAGE OUT.metallib
// STAGE: 0 vertex, 4 fragment, 5 compute (SPIR-V execution models). Bindings: one storage resource at set 0 binding 0
// with SRV and UAV kinds (table entries 0 and 1), as the post-tessellation probe uses.
#import <Metal/Metal.h>
#include "MVKMetalIRBridge.h"
#include <dlfcn.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

static std::string quoted(const char* text) {
    std::string out = "\"";
    for (const char* c = text; c && *c; ++c) {
        if (*c == '"' || *c == '\\') out += '\\';
        if ((unsigned char)*c < 0x20) { out += ' '; continue; }
        out += *c;
    }
    return out + "\"";
}

int main(int argc, char** argv) {
    @autoreleasepool {
        if (argc != 5) { printf("{\"error\":\"usage\"}\n"); return 2; }
        void* plugin = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
        if (!plugin) { printf("{\"error\":%s}\n", quoted(dlerror()).c_str()); return 2; }
        auto compile = (MVKMetalIRCompileFunction)dlsym(plugin, "MeloNXCompileMetalIR");
        auto release = (MVKMetalIRReleaseFunction)dlsym(plugin, "MeloNXReleaseMetalIR");
        auto identity = (const char* (*)())dlsym(plugin, "MeloNXMetalIRDependencyIdentity");
        if (!compile || !release || !identity) { printf("{\"error\":\"plugin exports\"}\n"); return 2; }
        std::ifstream file(argv[2], std::ios::binary);
        std::vector<char> bytes((std::istreambuf_iterator<char>(file)), {});
        std::vector<uint32_t> words(bytes.size() / 4);
        memcpy(words.data(), bytes.data(), words.size() * 4);
        uint32_t stage = (uint32_t)atoi(argv[3]);

        MVKMetalIRBinding binding = {0, 0, 1, stage == 5 ? 3u : 7u, 0, {UINT32_MAX, 0, 1, UINT32_MAX}};
        uint32_t setSize = 2;
        MVKMetalIRCompileRequest request = {};
        request.abiVersion = MVK_METAL_IR_ABI_VERSION;
        request.executionModel = stage;
        request.words = words.data();
        request.wordCount = words.size();
        request.entry = "main";
        request.bindings = &binding;
        request.bindingCount = 1;
        request.setSizes = &setSize;
        request.setCount = 1;
        request.mathMode = MVK_METAL_IR_MATH_SAFE;
        MVKMetalIRCompileResult result = {};
        int status = compile(&request, &result);
        std::string json = "{\"identity\":" + quoted(identity()) + ",\"status\":" + std::to_string(status);
        if (status != 0) {
            printf("%s,\"compiled\":false,\"error\":%s}\n", json.c_str(), quoted(result.error).c_str());
            return 0;
        }
        std::ofstream(argv[4], std::ios::binary).write((const char*)result.metallib, result.metallibSize);
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        NSError* error = nil;
        dispatch_data_t data = dispatch_data_create(result.metallib, result.metallibSize, nullptr, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        id<MTLLibrary> library = [device newLibraryWithData:data error:&error];
        id<MTLFunction> function = library ? [library newFunctionWithName:[NSString stringWithUTF8String:result.entry]] : nil;
        json += ",\"compiled\":true,\"entry\":" + quoted(result.entry) +
                ",\"loaded\":" + (library ? "true" : "false") + ",\"function\":" + (function ? "true" : "false");
        if (!library) json += ",\"loadError\":" + quoted(error.localizedDescription.UTF8String);
        release(&result);
        printf("%s}\n", json.c_str());
        return 0;
    }
}
