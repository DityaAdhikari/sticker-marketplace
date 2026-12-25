import { useCallback, useEffect, useRef, useState } from "react";

// Front-facing camera at up to 720p. "ideal" values are hints, not demands, so
// cameras that can't match them still start at their best resolution.
const DEFAULT_CONSTRAINTS = {
    audio: false,
    video: {
        facingMode: "user",
        width: { ideal: 1280 },
        height: { ideal: 720 },
    },
};

const ERROR_MESSAGES = {
    unsupported:
        "This browser can't use a camera here. Open the booth on localhost or an HTTPS address in a recent browser.",
    denied:
        "Camera access was blocked. Allow the camera in your browser's site settings, then try again.",
    unavailable: "We couldn't find a camera. Connect one and try again.",
    busy: "Your camera is busy in another app or tab. Close it there, then try again.",
    noframes:
        "Your camera turned on but isn't sending a picture. Check it isn't covered or in use elsewhere, then try again.",
    ended: "The camera disconnected. Start it again when you're ready.",
    unknown: "Something went wrong starting the camera. Please try again.",
};

function cameraError(code) {
    return { code, message: ERROR_MESSAGES[code] };
}

// Maps a getUserMedia DOMException to one of the codes above.
function classifyError(err) {
    switch (err?.name) {
        case "NotAllowedError":
        case "PermissionDeniedError":
        case "SecurityError":
            return cameraError("denied");
        case "NotFoundError":
        case "DevicesNotFoundError":
        case "OverconstrainedError":
            return cameraError("unavailable");
        case "NotReadableError":
        case "TrackStartError":
        case "AbortError":
            return cameraError("busy");
        case "NoFramesError":
            return cameraError("noframes");
        default:
            return cameraError("unknown");
    }
}

async function requestStream(constraints) {
    try {
        return await navigator.mediaDevices.getUserMedia(constraints);
    } catch (err) {
        // Some cameras reject even "ideal" hints; retry with no preferences.
        if (err?.name === "OverconstrainedError") {
            return navigator.mediaDevices.getUserMedia({ audio: false, video: true });
        }
        throw err;
    }
}

const FIRST_FRAME_TIMEOUT_MS = 10000;

// Resolves once the video has decoded its first frame (so it has a size and
// can be captured), or once its source is removed because the camera stopped.
// Rejects if the camera sends no picture in time, so the booth never hangs.
function waitForFirstFrame(video) {
    return new Promise((resolve, reject) => {
        if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && video.videoWidth) {
            resolve();
            return;
        }
        const cleanup = () => {
            clearTimeout(timer);
            video.removeEventListener("loadeddata", done);
            video.removeEventListener("emptied", done);
        };
        const done = () => {
            cleanup();
            resolve();
        };
        const timer = setTimeout(() => {
            cleanup();
            reject(new DOMException("No frames from camera", "NoFramesError"));
        }, FIRST_FRAME_TIMEOUT_MS);
        video.addEventListener("loadeddata", done);
        video.addEventListener("emptied", done);
    });
}

/**
 * Owns a single webcam stream and the <video> it plays in.
 *
 * status: "idle" | "starting" | "live" | "error"
 * error:  { code, message } when status is "error", otherwise null
 *
 * videoSize:   { width, height } of the live stream in pixels, or null when off.
 *              Updates if the camera changes resolution (switching, rotating a phone).
 * cameraCount: how many cameras the device has (known once one has started)
 * mirrored:    true for front-facing cameras, which should be shown and saved as a mirror
 *
 * Attach videoRef to a <video> that stays mounted while the camera may run.
 * Every track is stopped on stop(), on disconnect, and when the component unmounts.
 */
export function useCamera(constraints = DEFAULT_CONSTRAINTS) {
    const videoRef = useRef(null);
    const streamRef = useRef(null);
    // Bumped by every start/stop/unmount, so a slow getUserMedia call that
    // finishes after the user moved on can tell its result is no longer wanted.
    const requestIdRef = useRef(0);
    const startingRef = useRef(false);

    const [status, setStatus] = useState("idle");
    const [error, setError] = useState(null);
    const [cameraCount, setCameraCount] = useState(0);
    const [facingMode, setFacingMode] = useState("user");
    const [videoSize, setVideoSize] = useState(null);
    const removeResizeListenerRef = useRef(null);

    const releaseStream = useCallback(() => {
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        removeResizeListenerRef.current?.();
        removeResizeListenerRef.current = null;
        if (videoRef.current) videoRef.current.srcObject = null;
        setVideoSize(null);
    }, []);

    const stop = useCallback(() => {
        requestIdRef.current += 1;
        startingRef.current = false;
        releaseStream();
        setStatus("idle");
        setError(null);
    }, [releaseStream]);

    // start() uses the default (front) camera; start({ deviceId }) picks one.
    const start = useCallback(async ({ deviceId } = {}) => {
        // One stream at a time: ignore clicks while running or starting.
        if (streamRef.current || startingRef.current) return;

        if (!navigator.mediaDevices?.getUserMedia) {
            setError(cameraError("unsupported"));
            setStatus("error");
            return;
        }

        const requestId = ++requestIdRef.current;
        startingRef.current = true;
        setStatus("starting");
        setError(null);

        try {
            const stream = await requestStream(
                deviceId
                    ? { audio: false, video: { ...constraints.video, facingMode: undefined, deviceId: { exact: deviceId } } }
                    : constraints,
            );

            if (requestId !== requestIdRef.current) {
                // Stopped or unmounted while the permission prompt was open.
                stream.getTracks().forEach((track) => track.stop());
                return;
            }

            streamRef.current = stream;
            stream.getVideoTracks().forEach((track) => {
                track.addEventListener("ended", () => {
                    if (streamRef.current !== stream) return;
                    // If start() is still waiting for this stream's first frame,
                    // cancel it so it can't mark the dead stream "live" afterwards.
                    requestIdRef.current += 1;
                    startingRef.current = false;
                    releaseStream();
                    setError(cameraError("ended"));
                    setStatus("error");
                });
            });

            const video = videoRef.current;
            if (video) {
                video.srcObject = stream;
                // play() can settle before any frame is decoded, or reject
                // (e.g. interrupted by autoplay); wait for a real frame
                // before calling the camera live, so a capture never sees 0×0.
                video.play().catch(() => {});
                await waitForFirstFrame(video);
            }

            if (requestId !== requestIdRef.current) return;

            // Laptop webcams usually report no facingMode; treat those as front cameras.
            const settings = stream.getVideoTracks()[0]?.getSettings() ?? {};
            setFacingMode(settings.facingMode === "environment" ? "environment" : "user");

            // Track the stream's real pixel size; it decides the preview shape and crop.
            if (video) {
                const updateSize = () => {
                    if (video.videoWidth && video.videoHeight) {
                        setVideoSize({ width: video.videoWidth, height: video.videoHeight });
                    }
                };
                updateSize();
                video.addEventListener("resize", updateSize);
                removeResizeListenerRef.current = () => video.removeEventListener("resize", updateSize);
            }
            setStatus("live");

            // Device labels and counts are only reliable once permission is granted.
            navigator.mediaDevices
                .enumerateDevices?.()
                .then((devices) => setCameraCount(devices.filter((d) => d.kind === "videoinput").length))
                .catch(() => {});
        } catch (err) {
            if (requestId !== requestIdRef.current) return;
            releaseStream();
            setError(classifyError(err));
            setStatus("error");
        } finally {
            if (requestId === requestIdRef.current) startingRef.current = false;
        }
    }, [constraints, releaseStream]);

    // Moves to the next camera (e.g. front to back on a phone).
    const switchCamera = useCallback(async () => {
        const current = streamRef.current?.getVideoTracks()[0]?.getSettings().deviceId;
        let cameras;
        try {
            cameras = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
        } catch {
            return;
        }
        if (cameras.length < 2) return;
        const index = cameras.findIndex((d) => d.deviceId === current);
        const next = cameras[(index + 1) % cameras.length];
        stop();
        await start({ deviceId: next.deviceId });
    }, [start, stop]);

    // Turn the camera off when the component using it goes away.
    useEffect(() => {
        return () => {
            requestIdRef.current += 1;
            releaseStream();
        };
    }, [releaseStream]);

    return {
        videoRef,
        status,
        error,
        start,
        stop,
        switchCamera,
        cameraCount,
        videoSize,
        mirrored: facingMode === "user",
    };
}
