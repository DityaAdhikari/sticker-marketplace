// Turning live video frames into photos.

/**
 * Draws the video's current frame onto a new canvas at the camera's native
 * resolution, so the photo keeps the stream's exact aspect ratio.
 *
 * crop:    optional { sx, sy, sw, sh } region in camera pixels (see framing.js).
 *          The photo is exactly that region at full resolution. Default: whole frame.
 * mirror:  flip horizontally so the photo matches the selfie-style preview.
 * filter:  CSS filter string from effects/filters.js, baked into the photo.
 * process: optional (context, canvas) => void that runs after the frame is drawn.
 *          This is where overlays and stickers will go.
 */
export function captureVideoFrame(video, { mirror = true, filter = "none", crop, process } = {}) {
    const videoWidth = video?.videoWidth;
    const videoHeight = video?.videoHeight;
    if (!videoWidth || !videoHeight) {
        throw new Error("The camera isn't showing a picture yet.");
    }

    const { sx, sy, sw, sh } = crop ?? { sx: 0, sy: 0, sw: videoWidth, sh: videoHeight };
    const width = sw;
    const height = sh;

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;

    const context = canvas.getContext("2d");
    if (mirror) {
        context.translate(width, 0);
        context.scale(-1, 1);
    }
    context.filter = filter;
    context.drawImage(video, sx, sy, sw, sh, 0, 0, width, height);
    context.filter = "none";
    context.setTransform(1, 0, 0, 1, 0, 0);

    process?.(context, canvas);
    return canvas;
}

// High-quality JPEG: a fraction of PNG's size with no visible loss for photos.
export function canvasToBlob(canvas, type = "image/jpeg", quality = 0.92) {
    return new Promise((resolve, reject) => {
        canvas.toBlob(
            (blob) => (blob ? resolve(blob) : reject(new Error("Couldn't save the photo."))),
            type,
            quality,
        );
    });
}

// e.g. stickernest-booth-2026-12-18-143005.jpg
export function photoFilename(date = new Date()) {
    const pad = (n) => String(n).padStart(2, "0");
    const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
    const time = `${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
    return `stickernest-booth-${day}-${time}.jpg`;
}
