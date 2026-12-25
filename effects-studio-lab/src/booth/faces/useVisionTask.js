import { useEffect, useEffectEvent, useRef, useState } from "react";

// Every task loop on the page shares one time budget: after a run that took
// d ms, no task runs again for d × IDLE_RATIO ms. On slower machines (a model
// call can take 40–60 ms on integrated graphics) this keeps about a quarter of
// the main thread free for clicks, the countdown and captures, at the cost of
// fewer results per second. (The live video itself is drawn by the browser's
// compositor and stays smooth either way.) On fast machines the gap is a few ms, so tasks
// still run on every video frame.
// MAX_IDLE_GAP stops a one-off slow call (the first run compiles GPU
// shaders and can take seconds) from pausing every task for long after.
const IDLE_RATIO = 0.3;
const MAX_IDLE_GAP = 40;
const budget = { nextRunAt: 0 };

/**
 * Runs a MediaPipe vision task (FaceDetector, FaceLandmarker, …) on a playing
 * <video>, independent of how the camera is managed: it only reads videoRef
 * and never opens a stream of its own.
 *
 * createTask: () => Promise<task>, a stable (module-level) function. Called
 *             once, the first time `enabled` is true; the task is reused for
 *             the rest of the session and closed on unmount.
 * enabled:    run the task now (e.g. camera live and not reviewing a photo).
 * maxFps:     optional cap on runs per second, for tasks that don't need
 *             every frame. Without it the task runs on every new video frame
 *             the shared budget allows.
 * region:     optional { sx, sy, sw, sh } part of the video to process, in
 *             video pixels: the part the preview shows. The models shrink
 *             their input to a small square, so giving them only the visible
 *             part makes faces bigger to them, and they can be found farther
 *             from the camera. Defaults to the whole frame.
 * onResult:   called for every processed frame with (result, region,
 *             frameTime): the task's result, whose coordinates are relative to
 *             `region` (the one actually used for that frame), and the video's
 *             currentTime for that frame; and with (null) whenever
 *             processing stops, so callers can clear what they drew. Called
 *             often; keep it cheap and avoid per-frame React state.
 *
 * Returns { status: "idle" | "loading" | "ready" | "error", error }.
 */
export function useVisionTask({ videoRef, enabled, createTask, onResult, maxFps, region }) {
    const [task, setTask] = useState(null);
    const [status, setStatus] = useState("idle");
    const [error, setError] = useState(null);
    const loadStartedRef = useRef(false);
    const unmountedRef = useRef(false);

    // Let the loop below always use the latest props without restarting.
    const emit = useEffectEvent((result, used, frameTime) => onResult?.(result, used, frameTime));
    const currentRegion = useEffectEvent(() => region);

    // Create the task once, the first time it's needed.
    useEffect(() => {
        if (!enabled || loadStartedRef.current) return;
        loadStartedRef.current = true;
        // Deferred so no state is set synchronously inside the effect.
        queueMicrotask(() => setStatus("loading"));

        createTask().then(
            (created) => {
                // The booth went away while the model was loading.
                if (unmountedRef.current) {
                    created.close();
                    return;
                }
                setTask(created);
                setStatus("ready");
            },
            (err) => {
                if (unmountedRef.current) return;
                setError(err?.message || "The vision model couldn't start.");
                setStatus("error");
            },
        );
    }, [enabled, createTask]);

    useEffect(() => {
        unmountedRef.current = false;
        return () => {
            unmountedRef.current = true;
        };
    }, []);

    // Release the task (WASM memory, GPU context) when the booth goes away.
    useEffect(() => {
        if (!task) return undefined;
        return () => task.close();
    }, [task]);

    // Processing loop: checked once per animation frame; runs only on new
    // video frames, within the shared budget and the optional maxFps.
    useEffect(() => {
        if (!enabled || !task) return undefined;

        const minInterval = maxFps ? 1000 / maxFps : 0;
        let frameId = 0;
        let lastVideoTime = -1;
        let lastRunAt = -Infinity;
        let stopped = false;
        // Reused every frame to hand the model just the visible region.
        const input = document.createElement("canvas");
        const inputContext = input.getContext("2d");

        const regionOf = (video) => {
            const r = currentRegion();
            const full = { sx: 0, sy: 0, sw: video.videoWidth, sh: video.videoHeight };
            if (!r || r.sx + r.sw > full.sw + 0.5 || r.sy + r.sh > full.sh + 0.5) return full;
            return r;
        };

        const loop = () => {
            if (stopped) return;
            const video = videoRef.current;
            const now = performance.now();
            if (
                video &&
                video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
                video.videoWidth > 0 &&
                video.currentTime !== lastVideoTime &&
                now >= budget.nextRunAt &&
                now - lastRunAt >= minInterval
            ) {
                lastVideoTime = video.currentTime;
                lastRunAt = now;
                try {
                    const used = regionOf(video);
                    let source = video;
                    if (used.sw !== video.videoWidth || used.sh !== video.videoHeight) {
                        const w = Math.round(used.sw);
                        const h = Math.round(used.sh);
                        if (input.width !== w || input.height !== h) {
                            input.width = w;
                            input.height = h;
                        }
                        inputContext.drawImage(video, used.sx, used.sy, used.sw, used.sh, 0, 0, w, h);
                        source = input;
                    }
                    // performance.now() is monotonic, as VIDEO mode requires.
                    const result = task.detectForVideo(source, now);
                    const end = performance.now();
                    budget.nextRunAt = end + Math.min((end - now) * IDLE_RATIO, MAX_IDLE_GAP);
                    emit(result, used, lastVideoTime);
                } catch (err) {
                    stopped = true;
                    setError(err?.message || "The vision model stopped unexpectedly.");
                    setStatus("error");
                    emit(null);
                    return;
                }
            }
            frameId = requestAnimationFrame(loop);
        };
        frameId = requestAnimationFrame(loop);

        return () => {
            stopped = true;
            cancelAnimationFrame(frameId);
            input.width = 0; // free the scratch bitmap
            emit(null);
        };
    }, [enabled, task, videoRef, maxFps]);

    return { status, error };
}
