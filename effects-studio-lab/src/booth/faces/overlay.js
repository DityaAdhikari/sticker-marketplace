// Shared helpers for the transparent canvases that sit over the preview.
//
// The preview shows only the crop region of the camera (see framing.js),
// scaled to the screen and mirrored for front cameras, so anything drawn over
// it must be mapped the same way.

/**
 * Matches the canvas bitmap to its on-screen size (it changes while the
 * preview resizes) at device-pixel resolution, and clears it.
 * Returns { context, width, height } in CSS pixels, with the context scaled
 * so you draw in CSS pixels.
 */
export function prepareOverlay(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const bitmapWidth = Math.round(width * dpr);
    const bitmapHeight = Math.round(height * dpr);
    if (canvas.width !== bitmapWidth || canvas.height !== bitmapHeight) {
        canvas.width = bitmapWidth;
        canvas.height = bitmapHeight;
    }

    const context = canvas.getContext("2d");
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, bitmapWidth, bitmapHeight);
    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { context, width, height };
}

/**
 * Returns { x, y, scale }: x(videoX) and y(videoY) map camera pixels to
 * overlay CSS pixels; scale converts lengths.
 */
export function videoToOverlay(crop, mirrored, overlayWidth) {
    const scale = overlayWidth / crop.sw;
    return {
        scale,
        x: (videoX) => {
            const x = (videoX - crop.sx) * scale;
            return mirrored ? overlayWidth - x : x;
        },
        y: (videoY) => (videoY - crop.sy) * scale,
    };
}
