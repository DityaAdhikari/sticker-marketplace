// Turning session photos into files: loading them, baking in their look
// (tone curves, filter, adjustments), small live snapshots for the filter
// thumbnails, and small samples for Auto-enhance to measure.
import { lookCanvasCss } from "../effects/filters";
import { analyzeImage, applyToneLuts, toneLuts } from "../effects/tone";
import { canvasToBlob } from "./capture";

export function loadImage(url) {
    return new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = () => reject(new Error("Couldn't read that photo."));
        image.src = url;
    });
}

/**
 * A region of an image drawn at the given size with a look applied, as a
 * canvas: the tone curves on the pixels first, then the CSS filter part,
 * the same order as on screen.
 */
export function renderLook(image, look, { sx = 0, sy = 0, sw, sh, width, height } = {}) {
    sw ??= image.naturalWidth ?? image.width;
    sh ??= image.naturalHeight ?? image.height;
    width = Math.max(1, Math.round(width ?? sw));
    height = Math.max(1, Math.round(height ?? sh));

    const toned = document.createElement("canvas");
    toned.width = width;
    toned.height = height;
    const tonedContext = toned.getContext("2d", { willReadFrequently: true });
    tonedContext.drawImage(image, sx, sy, sw, sh, 0, 0, width, height);
    const luts = toneLuts(look);
    if (luts) {
        const pixels = tonedContext.getImageData(0, 0, width, height);
        tonedContext.putImageData(applyToneLuts(pixels, luts), 0, 0);
    }

    const css = lookCanvasCss(look);
    if (css === "none") return toned;
    const output = document.createElement("canvas");
    output.width = width;
    output.height = height;
    const context = output.getContext("2d");
    context.filter = css;
    context.drawImage(toned, 0, 0);
    return output;
}

// A photo at full size with its look applied, as a JPEG blob.
export async function bakePhoto(photo) {
    const image = await loadImage(photo.url);
    return canvasToBlob(renderLook(image, photo.look));
}

// Pixels of an image (or video frame region), scaled down to at most maxSize
// on the long side: enough for Auto-enhance to measure, and quick.
export function sampleImageData(source, { sx = 0, sy = 0, sw, sh, maxSize = 200 } = {}) {
    sw ??= source.videoWidth || source.naturalWidth || source.width;
    sh ??= source.videoHeight || source.naturalHeight || source.height;
    if (!sw || !sh) return null;
    const scale = Math.min(1, maxSize / Math.max(sw, sh));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(sw * scale));
    canvas.height = Math.max(1, Math.round(sh * scale));
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(source, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    return context.getImageData(0, 0, canvas.width, canvas.height);
}

// Auto-enhance settings for a photo (by its URL).
export async function measurePhoto(url) {
    return analyzeImage(sampleImageData(await loadImage(url)));
}

/**
 * Draws an image so it fills the box (like object-fit: cover), centred,
 * with the photo's look applied and the corners rounded.
 */
export function drawCover(context, image, { x, y, width, height }, { look, radius = 0 } = {}) {
    const sourceRatio = image.naturalWidth / image.naturalHeight;
    const boxRatio = width / height;
    let sw = image.naturalWidth;
    let sh = image.naturalHeight;
    if (sourceRatio > boxRatio) sw = sh * boxRatio;
    else sh = sw / boxRatio;
    // Centred across; vertically, a crop keeps more of the top, where faces
    // usually are (a centred crop tends to cut off heads).
    const sx = (image.naturalWidth - sw) / 2;
    const sy = (image.naturalHeight - sh) * 0.3;

    context.save();
    context.beginPath();
    context.roundRect(x, y, width, height, radius);
    context.clip();
    // Rendered at the slot's size on the target, so the look's pixel work is
    // done once at output resolution.
    const scale = context.getTransform().a || 1;
    const rendered = renderLook(image, look, { sx, sy, sw, sh, width: width * scale, height: height * scale });
    context.drawImage(rendered, x, y, width, height);
    context.restore();
}

/**
 * A small still of the live preview (same crop and mirroring), as a data URL.
 * Used as the picture inside each filter thumbnail.
 */
export function snapshotVideo(video, { crop, mirror = true, maxSize = 160 } = {}) {
    if (!video?.videoWidth) return null;
    const { sx, sy, sw, sh } = crop ?? { sx: 0, sy: 0, sw: video.videoWidth, sh: video.videoHeight };
    const scale = Math.min(1, maxSize / Math.max(sw, sh));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(sw * scale);
    canvas.height = Math.round(sh * scale);
    const context = canvas.getContext("2d");
    if (mirror) {
        context.translate(canvas.width, 0);
        context.scale(-1, 1);
    }
    context.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.7);
}

export function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    // Give the browser a moment to start the download before freeing it.
    setTimeout(() => URL.revokeObjectURL(url), 4000);
}
