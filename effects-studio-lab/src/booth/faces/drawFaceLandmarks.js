// Draws Face Landmarker results on their overlay canvas, lined up with the
// preview: every landmark as a small dot, plus the outlines of the face, eyes,
// irises, eyebrows, nose and lips.
import { FaceLandmarker } from "@mediapipe/tasks-vision";
import { prepareOverlay, videoToOverlay } from "./overlay";

// MediaPipe ships no nose set, so these come from its canonical 478-point
// face mesh: the bridge from between the eyes down to the tip and the base
// of the nose, plus the line under the nostrils.
const NOSE = chain([168, 6, 197, 195, 5, 4, 1, 19, 94, 2]).concat(chain([98, 97, 2, 326, 327]));

// Booth palette; the dark halo keeps lines readable over light backgrounds.
const FEATURES = [
    { connections: FaceLandmarker.FACE_LANDMARKS_FACE_OVAL, color: "#F8F4ED" },
    { connections: FaceLandmarker.FACE_LANDMARKS_LEFT_EYEBROW, color: "#C98F70" },
    { connections: FaceLandmarker.FACE_LANDMARKS_RIGHT_EYEBROW, color: "#C98F70" },
    { connections: FaceLandmarker.FACE_LANDMARKS_LEFT_EYE, color: "#A6AD8A" },
    { connections: FaceLandmarker.FACE_LANDMARKS_RIGHT_EYE, color: "#A6AD8A" },
    { connections: FaceLandmarker.FACE_LANDMARKS_LEFT_IRIS, color: "#A6AD8A" },
    { connections: FaceLandmarker.FACE_LANDMARKS_RIGHT_IRIS, color: "#A6AD8A" },
    { connections: NOSE, color: "#F1E9DF" },
    { connections: FaceLandmarker.FACE_LANDMARKS_LIPS, color: "#C98F70" },
];
const HALO = "rgba(73, 51, 38, 0.55)";
const POINT = "rgba(248, 244, 237, 0.7)";

function chain(indices) {
    return indices.slice(1).map((end, i) => ({ start: indices[i], end }));
}

/**
 * canvas:    the landmark overlay <canvas>, stretched over the preview by CSS.
 * faces:     result.faceLandmarks from FaceLandmarker (one array of points
 *            per face, x and y normalised 0–1 to the processed region), or
 *            null to clear.
 * region:    { sx, sy, sw, sh } part of the video the landmarker processed
 *            (see useVisionTask), in video pixels.
 * crop:      { sx, sy, sw, sh } region the preview shows, in video pixels.
 * mirrored:  whether the preview is mirrored.
 * visible:   optional Uint8Array, 1 per landmark index that may be drawn
 *            (experimental occlusion check); null draws every landmark.
 *            A connection is drawn only when both its ends are visible.
 */
export function drawFaceLandmarks(canvas, faces, { region, crop, mirrored, visible = null }) {
    if (!canvas) return;
    const { context, width } = prepareOverlay(canvas);
    if (!faces?.length || !crop || !region || !width) return;

    const map = videoToOverlay(crop, mirrored, width);
    context.lineJoin = "round";
    context.lineCap = "round";

    for (const landmarks of faces) {
        // Points to overlay pixels, once per frame.
        const xs = new Float32Array(landmarks.length);
        const ys = new Float32Array(landmarks.length);
        landmarks.forEach((point, i) => {
            xs[i] = map.x(region.sx + point.x * region.sw);
            ys[i] = map.y(region.sy + point.y * region.sh);
        });

        // Every landmark as a dot, in one batched path.
        const radius = Math.max(0.8, Math.min(1.6, width / 400));
        context.fillStyle = POINT;
        context.beginPath();
        for (let i = 0; i < xs.length; i += 1) {
            if (visible && !visible[i]) continue;
            context.moveTo(xs[i] + radius, ys[i]);
            context.arc(xs[i], ys[i], radius, 0, Math.PI * 2);
        }
        context.fill();

        // Feature outlines: every dark halo first, then the colours on top, so
        // one feature's halo never covers a neighbour (eye and iris overlap).
        const paths = FEATURES.map(({ connections, color }) => {
            const path = new Path2D();
            for (const { start, end } of connections) {
                if (start >= xs.length || end >= xs.length) continue;
                if (visible && (!visible[start] || !visible[end])) continue;
                path.moveTo(xs[start], ys[start]);
                path.lineTo(xs[end], ys[end]);
            }
            return { path, color };
        });
        context.lineWidth = 4;
        context.strokeStyle = HALO;
        for (const { path } of paths) context.stroke(path);
        context.lineWidth = 2;
        for (const { path, color } of paths) {
            context.strokeStyle = color;
            context.stroke(path);
        }
    }
}
