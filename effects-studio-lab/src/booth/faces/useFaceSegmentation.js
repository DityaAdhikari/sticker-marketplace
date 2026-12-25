import { useEffect, useEffectEvent, useRef, useState } from "react";
import { VISION_FILESET } from "./visionFileset";
import modelAssetPath from "./models/selfie_multiclass_256x256.tflite?url";

// The masks only need to resolve a small area around each landmark, so the
// frame is scaled down before it goes to the worker (less to copy back).
const MAX_INPUT_SIDE = 384;
const CATEGORY = "face-skin";

const absolute = (url) => new URL(url, document.baseURI).href;

/**
 * Face-skin masks of the live video from the MediaPipe Image Segmenter, which
 * runs in a Web Worker (see segmenterWorker.js). Like useVisionTask it only
 * reads videoRef and never opens a stream.
 *
 * enabled: segment now. The worker and model (16 MB) load the first time this
 *          is true, are kept for the session and closed on unmount.
 * region:  { sx, sy, sw, sh } part of the video to segment (the preview crop).
 * maxFps:  segmentations per second at most; one frame is in flight at a time.
 * onMask:  called with { data, width, height, region, frameTime } for each mask
 *          (data[i] = 1 where the pixel is face skin; row-major from the top
 *          left of `region`, not mirrored; frameTime = video.currentTime of
 *          the segmented frame), and with null whenever segmentation stops.
 *
 * Returns { status: "idle" | "loading" | "ready" | "error", error, delegate }.
 */
export function useFaceSegmentation({ videoRef, enabled, region, maxFps = 5, onMask }) {
    const [status, setStatus] = useState("idle");
    const [error, setError] = useState(null);
    const [delegate, setDelegate] = useState(null);
    const [worker, setWorker] = useState(null);
    const loadStartedRef = useRef(false);
    // The frame waiting for its mask: { id, region, frameTime, run }.
    const pendingRef = useRef(null);

    const emit = useEffectEvent((mask) => onMask?.(mask));
    const currentRegion = useEffectEvent(() => region);

    const fail = useEffectEvent((message) => {
        setError(message);
        setStatus("error");
    });

    // Start the worker once, the first time it's needed.
    useEffect(() => {
        if (!enabled || loadStartedRef.current) return;
        loadStartedRef.current = true;
        queueMicrotask(() => setStatus("loading"));

        let created;
        try {
            created = new Worker(new URL("./segmenterWorker.js", import.meta.url), { type: "module" });
        } catch (err) {
            queueMicrotask(() => fail(err?.message || "Couldn't start the segmentation worker."));
            return;
        }
        created.onmessage = (event) => {
            const message = event.data;
            if (message.type === "ready") {
                setDelegate(message.delegate);
                setWorker(created);
                setStatus("ready");
            } else if (message.type === "error" && message.id === undefined) {
                // Initialisation failed: nothing to keep.
                created.terminate();
                fail(message.message);
            }
            // Per-frame messages are handled by the loop below.
        };
        created.onerror = (event) => {
            event.preventDefault?.();
            created.terminate();
            fail(event.message || "The segmentation worker failed to load.");
        };
        created.postMessage({
            type: "init",
            wasmLoaderPath: absolute(VISION_FILESET.wasmLoaderPath),
            wasmBinaryPath: absolute(VISION_FILESET.wasmBinaryPath),
            modelAssetPath: absolute(modelAssetPath),
            category: CATEGORY,
        });
    }, [enabled]);

    // Close the segmenter and the worker when the booth goes away.
    useEffect(() => {
        if (!worker) return undefined;
        return () => {
            worker.postMessage({ type: "close" });
            // If it doesn't close itself promptly, end it.
            setTimeout(() => worker.terminate(), 1000);
        };
    }, [worker]);

    // Frame loop: at most maxFps, one frame in flight, new video frames only.
    useEffect(() => {
        if (!enabled || !worker) return undefined;

        const run = {}; // identifies this loop; stale replies are ignored
        const minInterval = 1000 / maxFps;
        let frameId = 0;
        let lastSentAt = -Infinity;
        let lastVideoTime = -1;
        let nextId = 1;
        let stopped = false;

        worker.onmessage = (event) => {
            const message = event.data;
            const pending = pendingRef.current;
            if (!pending || message.id !== pending.id) return;
            pendingRef.current = null;
            if (stopped || pending.run !== run) return;
            if (message.type === "error") {
                stopped = true;
                cancelAnimationFrame(frameId);
                emit(null);
                fail(message.message);
                return;
            }
            emit({
                data: message.data,
                width: message.width,
                height: message.height,
                region: pending.region,
                frameTime: pending.frameTime,
            });
        };

        const loop = () => {
            if (stopped) return;
            const video = videoRef.current;
            const now = performance.now();
            if (
                !pendingRef.current &&
                video &&
                video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
                video.videoWidth > 0 &&
                video.currentTime !== lastVideoTime &&
                now - lastSentAt >= minInterval
            ) {
                lastSentAt = now;
                lastVideoTime = video.currentTime;
                const r = currentRegion();
                const used =
                    r && r.sx + r.sw <= video.videoWidth + 0.5 && r.sy + r.sh <= video.videoHeight + 0.5
                        ? r
                        : { sx: 0, sy: 0, sw: video.videoWidth, sh: video.videoHeight };
                const scale = Math.min(1, MAX_INPUT_SIDE / Math.max(used.sw, used.sh));
                const pending = { id: nextId++, region: used, frameTime: video.currentTime, run };
                pendingRef.current = pending;
                createImageBitmap(video, used.sx, used.sy, used.sw, used.sh, {
                    resizeWidth: Math.max(1, Math.round(used.sw * scale)),
                    resizeHeight: Math.max(1, Math.round(used.sh * scale)),
                    resizeQuality: "low",
                }).then(
                    (bitmap) => {
                        if (stopped) {
                            bitmap.close();
                            if (pendingRef.current === pending) pendingRef.current = null;
                            return;
                        }
                        // performance.now() is monotonic, as VIDEO mode requires.
                        worker.postMessage(
                            { type: "frame", id: pending.id, bitmap, timestamp: performance.now() },
                            [bitmap],
                        );
                    },
                    () => {
                        // The frame couldn't be grabbed (e.g. the stream just
                        // ended); try again on a later frame.
                        if (pendingRef.current === pending) pendingRef.current = null;
                    },
                );
            }
            frameId = requestAnimationFrame(loop);
        };
        frameId = requestAnimationFrame(loop);

        return () => {
            stopped = true;
            cancelAnimationFrame(frameId);
            // A reply still on its way belongs to this loop; drop it. (Its
            // bitmap was transferred, and the worker closes it.)
            if (pendingRef.current?.run === run) pendingRef.current = null;
            emit(null);
        };
    }, [enabled, worker, videoRef, maxFps]);

    return { status, error, delegate };
}
