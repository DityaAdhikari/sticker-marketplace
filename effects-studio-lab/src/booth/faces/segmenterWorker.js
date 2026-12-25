// Web Worker running the MediaPipe Image Segmenter (selfie multiclass) for the
// experimental occlusion check, off the main thread.
//
// On this project's test laptop one segmentation costs ~100–140 ms, almost
// all of it the GPU finishing the model when the mask is read back. On the
// main thread that blocked every animation frame; here it only blocks the
// worker.
//
// Messages in:
//   { type: "init", wasmLoaderPath, wasmBinaryPath, modelAssetPath, category }
//   { type: "frame", id, bitmap, timestamp }   (bitmap is transferred)
//   { type: "close" }
// Messages out:
//   { type: "ready", labels, categoryIndex, delegate }
//   { type: "mask", id, width, height, data }  (data: Uint8Array, 1 = category)
//   { type: "error", id?, message }
import { ImageSegmenter } from "@mediapipe/tasks-vision";

let segmenter = null;
let categoryIndex = -1;

// MediaPipe's WASM loader is a classic script that defines a global
// ModuleFactory. A module worker has no importScripts, and MediaPipe's own
// fallback (import()) keeps that variable private, so run the script in
// global scope here. MediaPipe clears ModuleFactory after each use, so this
// runs before each creation attempt.
async function defineModuleFactory(wasmLoaderPath) {
    const response = await fetch(wasmLoaderPath);
    if (!response.ok) throw new Error(`Couldn't load the vision runtime (HTTP ${response.status}).`);
    (0, eval)(await response.text());
    if (typeof self.ModuleFactory !== "function") throw new Error("The vision runtime didn't load.");
}

async function create({ wasmLoaderPath, wasmBinaryPath, modelAssetPath }) {
    let lastError;
    // GPU first: on the CPU this model took ~850 ms per frame in testing,
    // which is only just usable here because it can't block the page.
    for (const delegate of ["GPU", "CPU"]) {
        try {
            await defineModuleFactory(wasmLoaderPath);
            const created = await ImageSegmenter.createFromOptions(
                // No loader path: ModuleFactory is already defined (see above).
                { wasmBinaryPath },
                {
                    runningMode: "VIDEO",
                    baseOptions: { modelAssetPath, delegate },
                    outputCategoryMask: true,
                    outputConfidenceMasks: false,
                },
            );
            return { created, delegate };
        } catch (err) {
            lastError = err;
        }
    }
    throw lastError;
}

function errorMessage(err, fallback) {
    return err?.message || String(err || "") || fallback;
}

self.onmessage = async (event) => {
    const message = event.data;

    if (message.type === "init") {
        try {
            const { created, delegate } = await create(message);
            // The mask stores label indices; look ours up by name rather than
            // trusting a hard-coded number.
            const labels = created.getLabels();
            const index = labels.indexOf(message.category);
            if (index < 0) {
                created.close();
                throw new Error(`The segmentation model has no "${message.category}" category.`);
            }
            segmenter = created;
            categoryIndex = index;
            self.postMessage({ type: "ready", labels, categoryIndex, delegate });
        } catch (err) {
            self.postMessage({ type: "error", message: errorMessage(err, "Segmentation couldn't start.") });
        }
        return;
    }

    if (message.type === "frame") {
        const { id, bitmap, timestamp } = message;
        try {
            if (!segmenter) throw new Error("Segmentation isn't ready.");
            let out = null;
            // Callback form: the mask is only valid inside the callback, and
            // MediaPipe releases it (GPU texture included) when the callback
            // returns, so copy what we need here.
            segmenter.segmentForVideo(bitmap, timestamp, (result) => {
                const mask = result.categoryMask;
                if (!mask) return;
                const labels = mask.getAsUint8Array();
                const data = new Uint8Array(labels.length);
                for (let i = 0; i < labels.length; i += 1) data[i] = labels[i] === categoryIndex ? 1 : 0;
                out = { width: mask.width, height: mask.height, data };
            });
            if (!out) throw new Error("Segmentation returned no mask.");
            self.postMessage({ type: "mask", id, ...out }, [out.data.buffer]);
        } catch (err) {
            self.postMessage({ type: "error", id, message: errorMessage(err, "Segmentation failed.") });
        } finally {
            bitmap.close();
        }
        return;
    }

    if (message.type === "close") {
        segmenter?.close();
        segmenter = null;
        self.close();
    }
};
