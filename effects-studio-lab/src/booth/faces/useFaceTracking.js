import { useEffect, useEffectEvent, useRef, useState } from "react";
import { useVisionTask } from "./useVisionTask";
import { useFaceSegmentation } from "./useFaceSegmentation";
import { createFaceDetector } from "./createFaceDetector";
import { createFaceLandmarker } from "./createFaceLandmarker";
import { drawFaceBoxes, facesInView } from "./drawFaceBoxes";
import { drawFaceLandmarks } from "./drawFaceLandmarks";
import { createLandmarkVisibility, measureVisibility } from "./landmarkVisibility";
import { prepareOverlay } from "./overlay";
import { createPoseInterpolator, createPoseSmoother, drawAccessories, facePose } from "../../effects/accessories";

// How long to keep showing landmarks when tracking briefly drops a face.
const LANDMARK_HOLD_MS = 300;
// Occlusion check: segmentations per second, and how many recent landmark
// results to keep for matching a mask to the frame it was made from.
const SEGMENTATION_FPS = 5;
const LANDMARK_HISTORY = 30;
// A mask is matched to landmarks at most this far apart in video time (s).
const MATCH_WINDOW_S = 0.1;

/**
 * Everything face-related in the booth, kept apart from camera management:
 * it reads the camera's existing <video> and never opens a stream.
 *
 * - Face Detector (BlazeFace): every face in view, for the count and boxes.
 * - Face Landmarker: 478 landmarks on one face, drawn as points plus the
 *   outlines of the eyes, eyebrows, nose, lips and face.
 * - Experimental, off by default (occlusionAware): the Image Segmenter, in a
 *   Web Worker, marks face skin; landmarks not on visible face skin (e.g. a
 *   mouth behind a hand) are hidden. See landmarkVisibility.js.
 *
 * Results are drawn straight onto two overlay canvases (no React state per
 * frame); only the visible-face count is state, and it bails out when
 * unchanged.
 *
 * - Accessories: drawn on their own canvas from the landmarks (position and
 *   size) and the facial transformation matrix (3-D orientation), steadied by
 *   a pose smoother and, between results, an interpolator that redraws on
 *   every screen frame (effects/accessories.js).
 *
 * videoRef:       the camera's <video>.
 * enabled:        track now (camera live, not reviewing or capturing a photo).
 * guides:         show the face boxes and landmarks (the detector and the
 *                 occlusion check only run for these).
 * accessories:    [{ id, anchor, scale, offset_x, offset_y, image }] to wear;
 *                 the landmarker runs while there are guides or accessories.
 * orientation3d:  turn accessories with the head in 3-D (false: flat, tilt only).
 * interpolate:    redraw accessories every screen frame between results
 *                 (false: only when a result arrives, as before).
 * crop:           { sx, sy, sw, sh } part of the video the preview shows.
 * mirrored:       whether the preview is mirrored.
 * occlusionAware: hide landmarks that aren't visibly on face skin.
 *
 * Returns refs for the three overlay canvases, the face count, each model's
 * status ("idle" | "loading" | "ready" | "error"), and drawAccessoriesOnto()
 * for putting the current accessories on a captured photo.
 */
export function useFaceTracking({
    videoRef,
    enabled,
    guides = true,
    accessories = [],
    crop,
    mirrored,
    occlusionAware = false,
    orientation3d = true,
    interpolate = true,
}) {
    const boxesCanvasRef = useRef(null);
    const landmarksCanvasRef = useRef(null);
    const accessoriesCanvasRef = useRef(null);
    // Accessory pose: steadied per result, then interpolated per screen frame.
    // shownPoseRef is what's on screen now (used again for a capture).
    const smootherRef = useRef(null);
    const interpolatorRef = useRef(null);
    const shownPoseRef = useRef(null);
    const smoother = () => (smootherRef.current ??= createPoseSmoother());
    const interpolator = () => (interpolatorRef.current ??= createPoseInterpolator());
    const [faceCount, setFaceCount] = useState(0);

    // Latest result of each model, with the region it was computed on, so the
    // overlays can be redrawn between results (see below).
    const lastBoxesRef = useRef(null);
    const lastLandmarksRef = useRef(null);
    const landmarksSeenAtRef = useRef(-Infinity);
    // Occlusion check: recent landmark results ({ frameTime, faces, region })
    // and the per-landmark visibility state.
    const landmarkHistoryRef = useRef([]);
    const visibilityRef = useRef(null);
    const visibility = () => (visibilityRef.current ??= createLandmarkVisibility());

    const drawBoxes = () => {
        const last = lastBoxesRef.current;
        drawFaceBoxes(boxesCanvasRef.current, last?.detections ?? null, { crop, region: last?.region, mirrored });
    };
    const drawLandmarks = () => {
        const last = guides ? lastLandmarksRef.current : null;
        drawFaceLandmarks(landmarksCanvasRef.current, last?.faces ?? null, {
            crop,
            region: last?.region,
            mirrored,
            visible: occlusionAware ? visibility().current() : null,
        });
    };

    const interpolating = interpolate && enabled && accessories.length > 0;

    const drawAccessoryLayer = () => {
        const canvas = accessoriesCanvasRef.current;
        if (!canvas) return;
        const { context, width } = prepareOverlay(canvas);
        drawAccessories(context, shownPoseRef.current, accessories, { crop, mirrored, width, orientation3d });
    };

    const detection = useVisionTask({
        videoRef,
        enabled: enabled && guides,
        region: crop,
        // A few updates a second are enough for a count, and leave the frame
        // budget to the landmarker, which has to follow the face smoothly.
        // The boxes trail a moving face by up to a third of a second.
        maxFps: 3,
        createTask: createFaceDetector,
        onResult: (result, region) => {
            const detections = result?.detections ?? null;
            lastBoxesRef.current = detections ? { detections, region } : null;
            drawBoxes();
            setFaceCount(facesInView(detections, crop, region).length);
        },
    });

    const landmarks = useVisionTask({
        videoRef,
        enabled: enabled && (guides || accessories.length > 0),
        region: crop,
        createTask: createFaceLandmarker,
        onResult: (result, region, frameTime) => {
            const faces = result?.faceLandmarks ?? null;
            const history = landmarkHistoryRef.current;
            if (!result) history.length = 0;
            else if (faces?.length) {
                history.push({ frameTime, faces, region });
                if (history.length > LANDMARK_HISTORY) history.shift();
            }
            // A fast-moving face can slip out of the landmarker's tracking for
            // a frame or two before it finds it again. Keep the last drawing
            // briefly instead of blinking; stopping (null) still clears at once.
            const now = performance.now();
            if (faces?.length) landmarksSeenAtRef.current = now;
            else if (result && now - landmarksSeenAtRef.current < LANDMARK_HOLD_MS) return;
            lastLandmarksRef.current = faces?.length ? { faces, region } : null;
            const steady = smoother().update(
                faces?.length ? facePose(faces[0], region, result.facialTransformationMatrixes?.[0]) : null,
            );
            interpolator().push(steady, performance.now());
            drawLandmarks();
            // With interpolation the frame loop below draws; without, draw now.
            if (!interpolating || !steady) {
                shownPoseRef.current = steady;
                drawAccessoryLayer();
            }
        },
    });

    const segmentation = useFaceSegmentation({
        videoRef,
        enabled: enabled && guides && occlusionAware,
        region: crop,
        maxFps: SEGMENTATION_FPS,
        onMask: (mask) => {
            if (!mask) {
                // Stopped (camera off, review, capture, or the setting turned
                // off): forget the state and show every landmark again.
                visibility().reset();
                drawLandmarks();
                return;
            }
            // The landmarks of the segmented frame, or the closest one.
            let match = null;
            for (const entry of landmarkHistoryRef.current) {
                const gap = Math.abs(entry.frameTime - mask.frameTime);
                if (gap <= MATCH_WINDOW_S && (!match || gap < match.gap)) match = { entry, gap };
            }
            if (!match) return; // no face tracked around then: nothing to judge
            const raw = measureVisibility(match.entry.faces[0], match.entry.region, mask);
            visibility().update(raw, mask.frameTime * 1000);
            drawLandmarks();
        },
    });

    // Models may deliver only a few results a second on slower machines, so
    // redraw the latest ones whenever the preview changes size (framing
    // switch, window resize) or the crop/mirroring changes; otherwise the
    // overlays would be stretched out of line until the next result.
    const redraw = useEffectEvent(() => {
        drawBoxes();
        drawLandmarks();
        drawAccessoryLayer();
    });

    useEffect(() => {
        const canvas = boxesCanvasRef.current;
        if (!canvas || typeof ResizeObserver === "undefined") return undefined;
        const observer = new ResizeObserver(() => redraw());
        observer.observe(canvas);
        return () => observer.disconnect();
    }, []);

    const cropKey = crop ? `${crop.sx},${crop.sy},${crop.sw},${crop.sh}` : "";
    // Accessories change when one is picked, edited or its image finishes loading.
    const accessoriesKey = accessories
        .map((a) => `${a.id}:${a.anchor}:${a.scale}:${a.offset_x}:${a.offset_y}:${a.image ? 1 : 0}`)
        .join("|");
    useEffect(() => {
        redraw();
    }, [cropKey, mirrored, occlusionAware, guides, accessoriesKey, orientation3d]);

    // Interpolated drawing: once per screen frame while accessories are worn.
    const drawFrame = useEffectEvent((now) => {
        shownPoseRef.current = interpolator().sample(now);
        drawAccessoryLayer();
    });
    useEffect(() => {
        if (!interpolating) return undefined;
        let frame = requestAnimationFrame(function tick(now) {
            drawFrame(now);
            frame = requestAnimationFrame(tick);
        });
        return () => cancelAnimationFrame(frame);
    }, [interpolating]);

    /**
     * Draws the accessories where they are right now onto a captured photo:
     * context covers the crop at `width` photo pixels (see captureVideoFrame).
     */
    function drawAccessoriesOnto(context, { width }) {
        drawAccessories(context, shownPoseRef.current, accessories, { crop, mirrored, width, orientation3d });
    }

    return {
        boxesCanvasRef,
        landmarksCanvasRef,
        accessoriesCanvasRef,
        drawAccessoriesOnto,
        faceCount,
        detectionStatus: detection.status,
        landmarksStatus: landmarks.status,
        occlusionStatus: occlusionAware ? segmentation.status : "idle",
    };
}
