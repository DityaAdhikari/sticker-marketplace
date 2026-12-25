// Experimental: decides which face landmarks are visibly supported by face
// skin, using face-skin masks from the Image Segmenter.
//
// Face Landmarker always returns all 478 points, even under a hand (its
// visibility/presence fields are 0/unset), so this is a separate check:
// a landmark counts as visible when enough of a small window around it is
// face skin in the mask. Not a guarantee: the segmenter can be wrong too.
//
// Masks and landmarks are matched by video frame (video.currentTime), so the
// check uses where each landmark was in the frame that was segmented, even if
// the head has moved since. The result is per landmark index ("the upper lip
// is covered"), which the drawing then applies to the current landmarks.

export const VISIBILITY_SETTINGS = {
    // Share of face-skin samples needed around a landmark. Points on the face
    // outline sit half on the background, so this stays below 0.5.
    threshold: 0.35,
    // Window radius as a share of the face width (cheek to cheek), clamped
    // to this many mask pixels.
    radiusShare: 0.03,
    minRadius: 1,
    maxRadius: 8,
    // Samples per side of the window (5 × 5 = 25 samples).
    samplesPerSide: 5,
    // A change must hold this long (between masks) before it shows.
    stableMs: 150,
    // With no mask for this long, stop hiding anything (fail open).
    staleMs: 1200,
};

// Cheek extremes in MediaPipe's face mesh, for the face width.
const LEFT_CHEEK = 234;
const RIGHT_CHEEK = 454;

/**
 * Raw visibility of each landmark against one mask: 1 visible, 0 covered,
 * 255 unknown (outside the mask).
 *
 * landmarks:      one face's points, normalised 0–1 to landmarkRegion.
 * landmarkRegion: { sx, sy, sw, sh } the landmarker processed, video pixels.
 * mask:           { data, width, height, region } from useFaceSegmentation.
 */
export function measureVisibility(landmarks, landmarkRegion, mask, settings = VISIBILITY_SETTINGS) {
    const { data, width, height, region } = mask;
    const sx = width / region.sw;
    const sy = height / region.sh;
    // Landmark (normalised) → video pixels → mask pixels.
    const toMaskX = (x) => (landmarkRegion.sx + x * landmarkRegion.sw - region.sx) * sx;
    const toMaskY = (y) => (landmarkRegion.sy + y * landmarkRegion.sh - region.sy) * sy;

    const faceWidth = Math.hypot(
        toMaskX(landmarks[RIGHT_CHEEK].x) - toMaskX(landmarks[LEFT_CHEEK].x),
        toMaskY(landmarks[RIGHT_CHEEK].y) - toMaskY(landmarks[LEFT_CHEEK].y),
    );
    const radius = Math.min(settings.maxRadius, Math.max(settings.minRadius, faceWidth * settings.radiusShare));
    const n = settings.samplesPerSide;
    const step = n > 1 ? (2 * radius) / (n - 1) : 0;

    const raw = new Uint8Array(landmarks.length);
    for (let i = 0; i < landmarks.length; i += 1) {
        const cx = toMaskX(landmarks[i].x);
        const cy = toMaskY(landmarks[i].y);
        let inside = 0;
        let skin = 0;
        for (let a = 0; a < n; a += 1) {
            const py = Math.floor(cy - radius + a * step);
            if (py < 0 || py >= height) continue;
            for (let b = 0; b < n; b += 1) {
                const px = Math.floor(cx - radius + b * step);
                if (px < 0 || px >= width) continue;
                inside += 1;
                skin += data[py * width + px];
            }
        }
        raw[i] = inside === 0 ? 255 : skin / inside >= settings.threshold ? 1 : 0;
    }
    return raw;
}

/**
 * Per-landmark visibility with temporal stability. Feed it masks with
 * update(); read the current state with current().
 */
export function createLandmarkVisibility(settings = VISIBILITY_SETTINGS) {
    let shown = null; // Uint8Array: 1 visible, 0 hidden
    let pendingSince = null; // Float64Array: when a disagreement began, NaN if none
    let lastUpdateAt = -Infinity;

    return {
        /**
         * raw: from measureVisibility(); at: when that frame was captured (ms,
         * performance.now() clock). A landmark switches only when the masks
         * have disagreed with what's shown for at least settings.stableMs;
         * at 5 masks a second that means two masks in a row agree.
         */
        update(raw, at) {
            if (!shown || shown.length !== raw.length) {
                shown = new Uint8Array(raw.length).fill(1);
                pendingSince = new Float64Array(raw.length).fill(NaN);
            }
            for (let i = 0; i < raw.length; i += 1) {
                const value = raw[i];
                if (value === 255 || value === shown[i]) {
                    pendingSince[i] = NaN;
                } else if (Number.isNaN(pendingSince[i])) {
                    pendingSince[i] = at;
                } else if (at - pendingSince[i] >= settings.stableMs) {
                    shown[i] = value;
                    pendingSince[i] = NaN;
                }
            }
            lastUpdateAt = performance.now();
        },

        /** Uint8Array of visible landmarks, or null to show everything. */
        current() {
            if (!shown || performance.now() - lastUpdateAt > settings.staleMs) return null;
            return shown;
        },

        reset() {
            shown = null;
            pendingSince = null;
            lastUpdateAt = -Infinity;
        },
    };
}
