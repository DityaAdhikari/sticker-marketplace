// Framing: what part of the camera image becomes the preview and the photo.
//
// One function, computeCrop(), decides a crop rectangle in the camera's own
// pixels. The live preview is shaped and positioned from that rectangle and
// the capture draws exactly that rectangle, so what you see is what you save.
//
// Future face detection (e.g. MediaPipe) plugs in through suggestFraming():
// feed it the detected face boxes and it returns a framing and a focus point,
// which go straight into computeCrop(). Nothing here depends on the detector.

export const FRAMINGS = {
    portrait: {
        id: "portrait",
        label: "Portrait",
        orientation: "portrait",
        // Used when the camera is landscape and has to be cropped to portrait.
        cropRatio: 3 / 4,
        // Preview shape before the camera starts.
        placeholderRatio: 3 / 4,
    },
    landscape: {
        id: "landscape",
        label: "Landscape",
        orientation: "landscape",
        // Used when the camera is portrait (most phones) and has to be cropped.
        cropRatio: 4 / 3,
        placeholderRatio: 16 / 9,
    },
};

export const DEFAULT_FRAMING = "portrait";

const CENTER = { x: 0.5, y: 0.5 };

function clamp(value, min, max) {
    return Math.min(Math.max(value, min), max);
}

/**
 * The region of a width×height camera image to show and capture.
 *
 * If the camera already has the framing's orientation (a landscape webcam in
 * Landscape, a portrait phone camera in Portrait), the whole image is used:
 * no crop, no bars. Otherwise the image is cropped to the framing's cropRatio.
 *
 * focus: { x, y } from 0 to 1 in camera (unmirrored) coordinates. The crop is
 *        centred on it as far as the image edges allow. Defaults to the middle;
 *        face detection will pass the centre of the detected people.
 *
 * Returns { sx, sy, sw, sh } in camera pixels.
 */
export function computeCrop(width, height, framingId, focus = CENTER) {
    const framing = FRAMINGS[framingId] ?? FRAMINGS[DEFAULT_FRAMING];
    const native = width / height;
    const fitsAlready = framing.orientation === "portrait" ? native <= 1 : native >= 1;
    const ratio = fitsAlready ? native : framing.cropRatio;

    let sw = width;
    let sh = height;
    if (native > ratio) sw = Math.round(height * ratio);
    else if (native < ratio) sh = Math.round(width / ratio);

    const sx = Math.round(clamp(focus.x * width - sw / 2, 0, width - sw));
    const sy = Math.round(clamp(focus.y * height - sh / 2, 0, height - sh));
    return { sx, sy, sw, sh };
}

/**
 * CSS object-position that makes an object-fit: cover <video> show exactly
 * the crop (its box must have the crop's aspect ratio).
 */
export function cropToObjectPosition(crop, width, height) {
    const x = width > crop.sw ? (crop.sx / (width - crop.sw)) * 100 : 50;
    const y = height > crop.sh ? (crop.sy / (height - crop.sh)) * 100 : 50;
    return `${x}% ${y}%`;
}

/**
 * Turns detected faces into a suggested framing. Not wired up yet: this is
 * the hook point for MediaPipe face detection.
 *
 * faces: [{ x, y, width, height }] boxes from 0 to 1 in camera (unmirrored)
 *        coordinates, the shape of MediaPipe's relative bounding boxes.
 *
 * Returns { framing, focus } or null if nobody is in view. Several people,
 * or one person taking up a wide area, suggest Landscape; otherwise Portrait.
 * focus is the centre of everyone together, for computeCrop().
 */
export function suggestFraming(faces) {
    if (!faces?.length) return null;

    const left = Math.min(...faces.map((f) => f.x));
    const right = Math.max(...faces.map((f) => f.x + f.width));
    const top = Math.min(...faces.map((f) => f.y));
    const bottom = Math.max(...faces.map((f) => f.y + f.height));

    const framing = faces.length > 1 || right - left > 0.45 ? "landscape" : "portrait";
    return { framing, focus: { x: (left + right) / 2, y: (top + bottom) / 2 } };
}
