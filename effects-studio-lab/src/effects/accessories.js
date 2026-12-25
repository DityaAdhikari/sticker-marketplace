// Accessories (ears, glasses, crowns…) placed on the face from Face Landmarker
// results. Admins set each one's anchor, scale and offsets (Admin › Effects
// Studio, see effects_admin.ANCHORS); this file turns those into a position,
// size and angle for every frame.
//
//  1. facePose():      the handful of landmarks we need, in video pixels, plus
//                       the head's 3-D orientation from MediaPipe's facial
//                       transformation matrix.
//  2. createPoseSmoother(): steadies them, without lagging when you move.
//  3. createPoseInterpolator(): fills in screen frames between tracker
//                       results, predicting a little ahead so it adds no lag.
//  4. drawAccessories(): draws the images, turned with the head.
//
// Where an accessory sits and how big it is always come from the landmarks.
// Only its orientation can come from the matrix (orientation3d), so turning
// it off gives exactly the earlier flat, tilt-only behaviour for comparison.
//
// The same drawing is used for the live overlay and, at capture, on the photo.
import { videoToOverlay } from "../booth/faces/overlay";

// Landmarks of MediaPipe's 478-point face mesh.
const LANDMARKS = {
    top: 10, // top of the face, at the hairline
    forehead: 151,
    leftEyeOuter: 33, // the person's right eye: on the left of an unmirrored image
    leftEyeInner: 133,
    rightEyeInner: 362,
    rightEyeOuter: 263,
    noseTip: 1,
    leftCheek: 50,
    rightCheek: 280,
    upperLip: 13,
    lowerLip: 14,
    chin: 152,
    leftEdge: 234, // face outline at the ears: their distance is the face width
    rightEdge: 454,
};

// Above the hairline (point 10) to the top of the head, in face widths.
const HEAD_TOP_LIFT = 0.22;

/**
 * One face's pose: { points, basis }.
 * points: the landmarks we use, in video pixels: { name: { x, y, z } }.
 * basis:  the head's axes from the transformation matrix, or null:
 *         { x: [3], y: [3] } unit vectors in camera space (x to the image's
 *         right, y up), i.e. which way the face's "right" and "up" point.
 *
 * landmarks: one face from result.faceLandmarks (x, y, z normalised to region).
 * region:    { sx, sy, sw, sh } part of the video the landmarker processed.
 * matrix:    the face's entry in result.facialTransformationMatrixes, if any:
 *            4×4, column-major (checked against the landmarks on real faces:
 *            translation is in data[12..14], columns 0 and 1 are the face's
 *            x and y axes).
 */
export function facePose(landmarks, region, matrix) {
    const points = facePoints(landmarks, region);
    if (!points) return null;
    return { points, basis: matrixBasis(matrix) };
}

function matrixBasis(matrix) {
    const d = matrix?.data;
    if (!d || d.length < 16) return null;
    const x = [d[0], d[1], d[2]];
    const y = [d[4], d[5], d[6]];
    return normalise3(x) && normalise3(y) ? { x, y } : null;
}

function normalise3(v) {
    const length = Math.hypot(v[0], v[1], v[2]);
    if (!length) return false;
    v[0] /= length;
    v[1] /= length;
    v[2] /= length;
    return true;
}

// Re-squares the axes after averaging (Gram–Schmidt), so they stay a rotation.
function orthonormal({ x, y }) {
    const ox = [...x];
    normalise3(ox);
    const dot = y[0] * ox[0] + y[1] * ox[1] + y[2] * ox[2];
    const oy = [y[0] - dot * ox[0], y[1] - dot * ox[1], y[2] - dot * ox[2]];
    normalise3(oy);
    return { x: ox, y: oy };
}

export function facePoints(landmarks, region) {
    const points = {};
    for (const [name, index] of Object.entries(LANDMARKS)) {
        const point = landmarks[index];
        if (!point) return null;
        points[name] = {
            x: region.sx + point.x * region.sw,
            y: region.sy + point.y * region.sh,
            // MediaPipe's z uses roughly the same scale as x.
            z: point.z * region.sw,
        };
    }
    return points;
}

/**
 * Landmarks jitter by a pixel or two even when you hold still, which makes
 * accessories shimmer. This averages them over recent frames, but follows
 * at once when the head really moves: the faster it moves (relative to the
 * face size), the less smoothing. The head's axes are averaged the same way.
 *
 * update(pose) takes a facePose() (or null to forget) and returns the
 * steadied pose, which it owns and changes on the next update.
 */
export function createPoseSmoother({ calm = 0.22, responsiveness = 7 } = {}) {
    let smoothed = null;

    return {
        update(pose) {
            if (!pose) {
                smoothed = null;
                return null;
            }
            if (!smoothed) {
                smoothed = structuredClone(pose);
                return smoothed;
            }
            const { points } = pose;
            const width = Math.hypot(points.rightEdge.x - points.leftEdge.x, points.rightEdge.y - points.leftEdge.y) || 1;
            const moved = Math.hypot(points.noseTip.x - smoothed.points.noseTip.x, points.noseTip.y - smoothed.points.noseTip.y) / width;
            const alpha = Math.min(1, calm + moved * responsiveness);
            for (const name of Object.keys(points)) {
                const from = smoothed.points[name];
                const to = points[name];
                from.x += (to.x - from.x) * alpha;
                from.y += (to.y - from.y) * alpha;
                from.z += (to.z - from.z) * alpha;
            }
            if (pose.basis && smoothed.basis) {
                for (const axis of ["x", "y"]) {
                    for (let i = 0; i < 3; i++) smoothed.basis[axis][i] += (pose.basis[axis][i] - smoothed.basis[axis][i]) * alpha;
                }
                smoothed.basis = orthonormal(smoothed.basis);
            } else {
                smoothed.basis = pose.basis ? structuredClone(pose.basis) : null;
            }
            return smoothed;
        },
        reset() {
            smoothed = null;
        },
    };
}

// Poses as flat number arrays, for the interpolator's arithmetic.
const POINT_NAMES = Object.keys(LANDMARKS);
const BASIS_SIZE = 6;

function packPose(pose) {
    const values = new Float64Array(POINT_NAMES.length * 3 + BASIS_SIZE);
    POINT_NAMES.forEach((name, i) => {
        const p = pose.points[name];
        values[i * 3] = p.x;
        values[i * 3 + 1] = p.y;
        values[i * 3 + 2] = p.z;
    });
    if (pose.basis) values.set([...pose.basis.x, ...pose.basis.y], POINT_NAMES.length * 3);
    return values;
}

function unpackPose(values, hasBasis) {
    const points = {};
    POINT_NAMES.forEach((name, i) => {
        points[name] = { x: values[i * 3], y: values[i * 3 + 1], z: values[i * 3 + 2] };
    });
    const at = POINT_NAMES.length * 3;
    const basis = hasBasis
        ? orthonormal({ x: Array.from(values.subarray(at, at + 3)), y: Array.from(values.subarray(at + 3, at + 6)) })
        : null;
    return { points, basis };
}

/**
 * The tracker may deliver only 10–20 results a second on slower machines,
 * while the screen refreshes 60+ times. Drawing only on results makes
 * accessories move in steps. This draws every screen frame instead:
 *
 * - Between results it carries on at the head's recent speed (prediction),
 *   so the drawing keeps up with the head rather than trailing a result
 *   behind, as plain in-between blending would. It predicts at most one
 *   result-interval ahead, so it can't run away when you stop.
 * - When a new result corrects the prediction, the difference is blended
 *   in over a few milliseconds (settleMs), hiding the small jump.
 *
 * push(pose, time) with each steadied result (or null when the face is
 * lost); sample(time) for the pose to draw now, or null.
 */
// Defaults tuned in simulation (head at 600 px/s, tracker at 15 results/s,
// 60 fps screen): lag while moving 20.8 → 3.6 px, largest per-frame jump
// 40 → 13.6 px. The price: on an abrupt stop it runs on by up to one tracker
// step (~70 ms at 15/s) before the next result pulls it back.
export function createPoseInterpolator({ settleMs = 12, maxLeadMs = 120, damping = 1, velocityBlend = 0.5 } = {}) {
    let target = null; // { values, time, hasBasis }
    let velocity = null; // per ms
    let interval = 50; // typical time between results, ms
    let shown = null; // what was last drawn
    let shownAt = 0;

    return {
        push(pose, time) {
            if (!pose) {
                target = velocity = shown = null;
                return;
            }
            const values = packPose(pose);
            const hasBasis = Boolean(pose.basis);
            if (target && target.hasBasis === hasBasis) {
                const gap = time - target.time;
                if (gap > 0 && gap < 500) {
                    interval += (gap - interval) * 0.2;
                    const next = values.map((v, i) => (v - target.values[i]) / gap);
                    velocity = velocity ? next.map((v, i) => velocity[i] + (v - velocity[i]) * velocityBlend) : next;
                } else {
                    velocity = null;
                }
            } else {
                velocity = null;
                shown = null;
            }
            target = { values, time, hasBasis };
        },

        sample(time) {
            if (!target) return null;
            const lead = Math.min(Math.max(0, time - target.time), interval, maxLeadMs);
            const predicted = velocity
                ? target.values.map((v, i) => v + velocity[i] * lead * damping)
                : target.values.slice();
            if (!shown) {
                shown = predicted;
            } else {
                const step = Math.max(0, time - shownAt);
                const alpha = settleMs > 0 ? 1 - Math.exp(-step / settleMs) : 1;
                shown = shown.map((v, i) => v + (predicted[i] - v) * alpha);
            }
            shownAt = time;
            return unpackPose(shown, target.hasBasis);
        },

        reset() {
            target = velocity = shown = null;
        },
    };
}

const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });

/**
 * Where the face is on the canvas: each anchor point, the face width (used
 * for scale and offsets), and the on-screen directions of the face's "right"
 * and "down", which carry its orientation.
 *
 * Flat (2-D) orientation: "right" runs along the eyes and "down" is square
 * to it, both full length: the accessory only tilts.
 * 3-D orientation: "right" and "down" are the head's axes from the matrix,
 * seen from the camera. Turning the head shortens "right", nodding shortens
 * "down", tilting rotates both, so a flat accessory turns like a card stuck to
 * the face. (Drawn as an affine transform: the head is small next to its
 * distance from the camera, so perspective within it is negligible.)
 */
function screenPose(pose, { crop, mirrored, width, orientation3d }) {
    const { points, basis } = pose;
    const map = videoToOverlay(crop, mirrored, width);
    const P = (name) => ({ x: map.x(points[name].x), y: map.y(points[name].y) });

    let right;
    let down;
    if (orientation3d && basis) {
        // Camera space has y up; the screen has y down.
        right = { x: basis.x[0], y: -basis.x[1] };
        down = { x: -basis.y[0], y: basis.y[1] };
        if (mirrored) {
            // The mirror flips the picture left–right; flip "right" back so the
            // artwork itself isn't drawn back to front.
            right = { x: right.x, y: -right.y };
            down = { x: -down.x, y: down.y };
        }
    } else {
        // Across the eyes, pointing to the right of the picture. Mirroring
        // swaps which eye is on the right.
        const a = P("leftEyeOuter");
        const b = P("rightEyeOuter");
        right = { x: b.x - a.x, y: b.y - a.y };
        if (mirrored) right = { x: -right.x, y: -right.y };
        const length = Math.hypot(right.x, right.y) || 1;
        right = { x: right.x / length, y: right.y / length };
        down = { x: -right.y, y: right.x };
    }

    // In 3-D, so the size stays put when the head turns sideways.
    const l = points.leftEdge;
    const r = points.rightEdge;
    const faceWidth = Math.hypot(r.x - l.x, r.y - l.y, r.z - l.z) * map.scale;

    const top = P("top");
    const eyes = mid(mid(P("leftEyeOuter"), P("leftEyeInner")), mid(P("rightEyeInner"), P("rightEyeOuter")));
    const anchors = {
        head_top: { x: top.x - down.x * HEAD_TOP_LIFT * faceWidth, y: top.y - down.y * HEAD_TOP_LIFT * faceWidth },
        forehead: P("forehead"),
        eyes,
        nose: P("noseTip"),
        cheeks: mid(P("leftCheek"), P("rightCheek")),
        mouth: mid(P("upperLip"), P("lowerLip")),
        chin: P("chin"),
        face: mid(top, P("chin")),
    };

    return { anchors, faceWidth, right, down };
}

/**
 * Draws accessories on a 2-D context whose pixels cover the preview crop.
 *
 * pose:          a facePose() (smoothed / interpolated), or null (draws nothing).
 * accessories:   [{ anchor, scale, offset_x, offset_y, image }] in drawing
 *                order; image is a loaded image or canvas (loadAccessoryImage).
 * crop, mirrored: as the preview shows the video.
 * width:         the context's width in its own units (CSS pixels for the
 *                overlay, photo pixels at capture).
 * orientation3d: turn accessories with the head in 3-D (needs pose.basis);
 *                false keeps them flat, tilting only.
 */
export function drawAccessories(context, facePoseValue, accessories, { crop, mirrored, width, orientation3d = true }) {
    if (!facePoseValue || !accessories.length || !crop || !width) return;
    const pose = screenPose(facePoseValue, { crop, mirrored, width, orientation3d });
    const F = pose.faceWidth;

    for (const accessory of accessories) {
        const image = accessory.image;
        if (!image?.width) continue;
        const anchor = pose.anchors[accessory.anchor] ?? pose.anchors.face;
        // Offsets are along the face's own right/down, in face widths.
        const dx = (accessory.offset_x / 100) * F;
        const dy = (accessory.offset_y / 100) * F;
        const x = anchor.x + pose.right.x * dx + pose.down.x * dy;
        const y = anchor.y + pose.right.y * dx + pose.down.y * dy;
        // Size in face widths; the transform below turns face widths into
        // screen pixels along the face's axes.
        const w = accessory.scale;
        const h = (w * image.height) / image.width;

        context.save();
        context.transform(pose.right.x * F, pose.right.y * F, pose.down.x * F, pose.down.y * F, x, y);
        // Top of head: the image stands on the point (ears grow upwards).
        // Everything else is centred on it. Same rule as the admin preview.
        context.drawImage(image, -w / 2, accessory.anchor === "head_top" ? -h : -h / 2, w, h);
        context.restore();
    }
}

/**
 * Loads an accessory image and trims its transparent margins, so "scale"
 * means the width of what you see, however much empty space the file has.
 * Resolves to a canvas (or the image itself if it can't be read back).
 */
export function loadAccessoryImage(url) {
    return new Promise((resolve, reject) => {
        const image = new Image();
        image.decoding = "async";
        image.onload = () => resolve(trimTransparent(image));
        image.onerror = () => reject(new Error(`Couldn't load ${url}`));
        image.src = url;
    });
}

function trimTransparent(image) {
    const { naturalWidth: w, naturalHeight: h } = image;
    try {
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        context.drawImage(image, 0, 0);
        const { data } = context.getImageData(0, 0, w, h);
        let minX = w, minY = h, maxX = -1, maxY = -1;
        for (let y = 0; y < h; y++) {
            for (let x = 0; x < w; x++) {
                if (data[(y * w + x) * 4 + 3] > 8) {
                    if (x < minX) minX = x;
                    if (x > maxX) maxX = x;
                    if (y < minY) minY = y;
                    if (y > maxY) maxY = y;
                }
            }
        }
        if (maxX < 0) return image; // fully transparent: nothing to trim to
        const trimmed = document.createElement("canvas");
        trimmed.width = maxX - minX + 1;
        trimmed.height = maxY - minY + 1;
        trimmed.getContext("2d").drawImage(image, minX, minY, trimmed.width, trimmed.height, 0, 0, trimmed.width, trimmed.height);
        return trimmed;
    } catch {
        return image; // cross-origin image: use it as it is
    }
}
