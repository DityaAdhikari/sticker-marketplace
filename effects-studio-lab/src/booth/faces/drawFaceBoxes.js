// Draws face bounding boxes on their overlay canvas, lined up with the preview.
import { prepareOverlay, videoToOverlay } from "./overlay";

const STROKE = "#C98F70";
const HALO = "rgba(255, 255, 255, 0.85)";

// Detection boxes are relative to the region the detector was given; this
// puts them back in video pixels.
function toVideo(b, region) {
    return {
        x: b.originX + (region?.sx ?? 0),
        y: b.originY + (region?.sy ?? 0),
        w: b.width,
        h: b.height,
    };
}

/**
 * Faces whose centre is inside the crop, i.e. visible in the preview.
 * region: the part of the video the detector processed (see useVisionTask).
 */
export function facesInView(detections, crop, region) {
    if (!detections || !crop) return [];
    return detections.filter(({ boundingBox }) => {
        if (!boundingBox) return false;
        const b = toVideo(boundingBox, region);
        const cx = b.x + b.w / 2;
        const cy = b.y + b.h / 2;
        return cx >= crop.sx && cx <= crop.sx + crop.sw && cy >= crop.sy && cy <= crop.sy + crop.sh;
    });
}

/**
 * canvas:     the overlay <canvas>, stretched over the preview by CSS.
 * detections: MediaPipe detections, or null to clear.
 * crop:       { sx, sy, sw, sh } region the preview shows, in video pixels.
 * region:     the part of the video the detector processed; boxes are
 *             relative to it.
 * mirrored:   whether the preview is mirrored.
 */
export function drawFaceBoxes(canvas, detections, { crop, region, mirrored }) {
    if (!canvas) return;
    const { context, width } = prepareOverlay(canvas);
    if (!detections?.length || !crop || !width) return;

    const map = videoToOverlay(crop, mirrored, width);
    context.lineJoin = "round";

    for (const { boundingBox } of detections) {
        if (!boundingBox) continue;
        const b = toVideo(boundingBox, region);
        // Mirroring swaps the left and right edges, so take the smaller x.
        const x1 = map.x(b.x);
        const x2 = map.x(b.x + b.w);
        const x = Math.min(x1, x2);
        const y = map.y(b.y);
        const w = Math.abs(x2 - x1);
        const h = b.h * map.scale;

        context.lineWidth = 5;
        context.strokeStyle = HALO;
        context.strokeRect(x, y, w, h);
        context.lineWidth = 2.5;
        context.strokeStyle = STROKE;
        context.strokeRect(x, y, w, h);
    }
}
