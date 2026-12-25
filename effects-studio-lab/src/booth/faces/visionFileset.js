// The MediaPipe Tasks Vision WASM runtime, shared by every vision task
// (face detector, face landmarker, …).
//
// Vite bundles both files as local assets (?url), so the booth needs no CDN
// and works offline once loaded.
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_internal.wasm?url";

export const VISION_FILESET = { wasmLoaderPath, wasmBinaryPath };

/**
 * Creates a task with createFromOptions, trying each delegate in order until
 * one works. GPU first: in the booth it is much faster than the CPU delegate,
 * which has to copy every video frame out of the GPU (measured on Intel UHD:
 * landmarker ~42 vs ~85 ms, detector ~25 vs ~40 ms per frame). The catch is
 * that the first GPU run compiles shaders, which can freeze the page for a
 * few seconds on a first visit; Chrome caches them for later visits.
 */
export async function createWithFallback(TaskClass, options, delegates = ["GPU", "CPU"]) {
    let lastError;
    for (const delegate of delegates) {
        try {
            return await TaskClass.createFromOptions(VISION_FILESET, {
                ...options,
                baseOptions: { ...options.baseOptions, delegate },
            });
        } catch (err) {
            lastError = err;
        }
    }
    throw lastError;
}
