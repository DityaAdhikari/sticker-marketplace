// Tone corrections that CSS filters can't express: per-channel curves for
// Auto-enhance (white balance, levels, midtones) and the Warmth, Highlights
// and Shadows sliders.
//
// One curve per channel is built from the look, then used two ways that give
// the same result:
//   - on screen, as an SVG <feComponentTransfer> filter referenced from CSS
//     (filter: url(#…)), so the live video and thumbnails stay GPU-filtered;
//   - when a photo is saved, as a 256-entry lookup table applied to pixels.

const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

// Luma weights (Rec. 709); used to keep white balance from changing exposure.
const LUMA = [0.2126, 0.7152, 0.0722];

/**
 * Auto-enhance settings measured from an image:
 * { gains: [r, g, b], black, white, gamma, contrast, saturation }.
 * gains fix the white balance, black/white/gamma the exposure (levels and
 * midtones), contrast and saturation are CSS multipliers applied after.
 */
export const NEUTRAL_AUTO = { gains: [1, 1, 1], black: 0, white: 1, gamma: 1, contrast: 1, saturation: 1 };

// The three channel curves for a look, or null when it needs none.
export function toneCurves(look) {
    const auto = look?.auto;
    const adjust = look?.adjust ?? {};
    const warmth = (adjust.warmth ?? 0) / 100;
    const highlights = (adjust.highlights ?? 0) / 100;
    const shadows = (adjust.shadows ?? 0) / 100;
    if (!auto && !warmth && !highlights && !shadows) return null;

    // Warm = more red, a touch of green, less blue; cool is the reverse.
    const warm = [1 + 0.1 * warmth, 1 + 0.015 * warmth, 1 - 0.12 * warmth];
    const range = auto ? Math.max(0.05, auto.white - auto.black) : 1;

    return [0, 1, 2].map((channel) => (value) => {
        let v = value;
        if (auto) {
            v = clamp01((v * auto.gains[channel] - auto.black) / range);
            v = v ** auto.gamma;
        }
        v = clamp01(v * warm[channel]);
        // Both curves keep black and white fixed and stay monotonic for
        // -100..100. Shadows peak at a third of the way up, highlights at
        // two thirds, each moving those tones by up to about 0.18.
        if (shadows) v += 1.2 * shadows * v * (1 - v) * (1 - v);
        if (highlights) v += 1.2 * highlights * v * v * (1 - v);
        return clamp01(v);
    });
}

// 256-entry lookup tables [r, g, b] for applying a look's curves to pixels.
export function toneLuts(look) {
    const curves = toneCurves(look);
    if (!curves) return null;
    return curves.map((curve) => {
        const lut = new Uint8ClampedArray(256);
        for (let i = 0; i < 256; i += 1) lut[i] = Math.round(curve(i / 255) * 255);
        return lut;
    });
}

export function applyToneLuts(imageData, luts) {
    const { data } = imageData;
    const [r, g, b] = luts;
    for (let i = 0; i < data.length; i += 4) {
        data[i] = r[data[i]];
        data[i + 1] = g[data[i + 1]];
        data[i + 2] = b[data[i + 2]];
    }
    return imageData;
}

// CSS for the part of Auto-enhance that is a plain filter.
export function autoCss(auto) {
    if (!auto) return "";
    const parts = [];
    if (Math.abs(auto.contrast - 1) > 0.002) parts.push(`contrast(${auto.contrast.toFixed(3)})`);
    if (Math.abs(auto.saturation - 1) > 0.002) parts.push(`saturate(${auto.saturation.toFixed(3)})`);
    return parts.join(" ");
}

// --- SVG filters for the screen ---------------------------------------------

// One table point per 8-bit level, so the screen matches the 256-entry
// tables used when saving exactly (the SVG filter interpolates linearly
// between points, which would bend steep curves near black otherwise).
const TABLE_POINTS = 256;
// Filters stay in the page while in use; the least recently used are removed
// past this many (live auto-enhance and slider drags make new ones).
const MAX_FILTERS = 160;
const SVG_NS = "http://www.w3.org/2000/svg";

const filters = new Map(); // key → element
let svgRoot = null;
let nextId = 1;

function filterRoot() {
    if (!svgRoot) {
        svgRoot = document.createElementNS(SVG_NS, "svg");
        svgRoot.setAttribute("aria-hidden", "true");
        svgRoot.setAttribute("width", "0");
        svgRoot.setAttribute("height", "0");
        svgRoot.style.position = "absolute";
        svgRoot.style.pointerEvents = "none";
        document.body.append(svgRoot);
    }
    return svgRoot;
}

function tableValues(curve) {
    const values = [];
    for (let i = 0; i < TABLE_POINTS; i += 1) values.push(curve(i / (TABLE_POINTS - 1)).toFixed(3));
    return values.join(" ");
}

/** A CSS url(#…) for the look's tone curves, or "" when it has none. */
export function toneFilterUrl(look) {
    if (typeof document === "undefined") return "";
    const curves = toneCurves(look);
    if (!curves) return "";
    const tables = curves.map(tableValues);
    const key = tables.join("|");

    let element = filters.get(key);
    if (element) {
        // Mark as recently used.
        filters.delete(key);
    } else {
        element = document.createElementNS(SVG_NS, "filter");
        element.id = `booth-tone-${nextId++}`;
        // Match the canvas math: work on sRGB values, over the element's box.
        element.setAttribute("color-interpolation-filters", "sRGB");
        element.setAttribute("x", "0");
        element.setAttribute("y", "0");
        element.setAttribute("width", "1");
        element.setAttribute("height", "1");
        const transfer = document.createElementNS(SVG_NS, "feComponentTransfer");
        ["feFuncR", "feFuncG", "feFuncB"].forEach((name, channel) => {
            const func = document.createElementNS(SVG_NS, name);
            func.setAttribute("type", "table");
            func.setAttribute("tableValues", tables[channel]);
            transfer.append(func);
        });
        element.append(transfer);
        filterRoot().append(element);
    }
    filters.set(key, element);

    if (filters.size > MAX_FILTERS) {
        const [oldestKey, oldest] = filters.entries().next().value;
        filters.delete(oldestKey);
        oldest.remove();
    }
    return `url(#${element.id})`;
}

// --- Measuring an image for Auto-enhance --------------------------------------

function percentile(histogram, total, fraction) {
    const target = total * fraction;
    let seen = 0;
    for (let i = 0; i < histogram.length; i += 1) {
        seen += histogram[i];
        if (seen >= target) return i / (histogram.length - 1);
    }
    return 1;
}

/**
 * Auto-enhance settings for an image, from its pixels (an ImageData; a small
 * one, a couple of hundred pixels across, is plenty).
 * Corrections are deliberately partial and capped so a well-exposed photo is
 * left nearly alone and skin tones don't get "corrected" to grey.
 */
export function analyzeImage({ data }) {
    const pixels = data.length / 4;
    if (!pixels) return { ...NEUTRAL_AUTO };

    // 1. White balance, in two passes. First a rough grey-world estimate
    //    from all midtones; then, with that applied, the pixels that look
    //    neutral (walls, white clothes) give the real estimate. Skin and
    //    other coloured things stay coloured after the rough pass, so they
    //    are left out and don't get "corrected" to grey.
    const mid = [0, 0, 0];
    let midCount = 0;
    let saturationSum = 0;
    for (let i = 0; i < data.length; i += 4) {
        const r = data[i] / 255;
        const g = data[i + 1] / 255;
        const b = data[i + 2] / 255;
        const luma = LUMA[0] * r + LUMA[1] * g + LUMA[2] * b;
        if (luma < 0.1 || luma > 0.95) continue;
        const max = Math.max(r, g, b);
        mid[0] += r;
        mid[1] += g;
        mid[2] += b;
        midCount += 1;
        saturationSum += max > 0 ? (max - Math.min(r, g, b)) / max : 0;
    }

    const balance = (means, strength) => {
        const grey = (means[0] + means[1] + means[2]) / 3;
        const raw = means.map((m) => clamp(1 + (grey / Math.max(m, 0.01) - 1) * strength, 0.8, 1.25));
        // Keep overall brightness where it was; levels handle exposure.
        const luma = LUMA[0] * raw[0] + LUMA[1] * raw[1] + LUMA[2] * raw[2];
        return raw.map((gain) => gain / luma);
    };

    let gains = [1, 1, 1];
    if (midCount > 0) {
        const rough = balance(mid.map((sum) => sum / midCount), 1);
        const neutral = [0, 0, 0];
        let neutralCount = 0;
        for (let i = 0; i < data.length; i += 4) {
            const r = (data[i] / 255) * rough[0];
            const g = (data[i + 1] / 255) * rough[1];
            const b = (data[i + 2] / 255) * rough[2];
            const luma = LUMA[0] * r + LUMA[1] * g + LUMA[2] * b;
            if (luma < 0.15 || luma > 0.97) continue;
            if (Math.max(r, g, b) - Math.min(r, g, b) > 0.09) continue;
            neutral[0] += data[i] / 255;
            neutral[1] += data[i + 1] / 255;
            neutral[2] += data[i + 2] / 255;
            neutralCount += 1;
        }
        gains =
            neutralCount > pixels * 0.03
                ? balance(neutral.map((sum) => sum / neutralCount), 0.85)
                : balance(mid.map((sum) => sum / midCount), 0.25);
    }

    // 2. Exposure: luminance histogram after white balance.
    const bins = 256;
    const histogram = new Uint32Array(bins);
    for (let i = 0; i < data.length; i += 4) {
        const luma =
            LUMA[0] * Math.min(1, (data[i] / 255) * gains[0]) +
            LUMA[1] * Math.min(1, (data[i + 1] / 255) * gains[1]) +
            LUMA[2] * Math.min(1, (data[i + 2] / 255) * gains[2]);
        histogram[Math.round(luma * (bins - 1))] += 1;
    }
    const low = percentile(histogram, pixels, 0.005);
    const high = percentile(histogram, pixels, 0.995);
    const median = percentile(histogram, pixels, 0.5);
    // Levels: stretch towards the full range, most of the way, and at most
    // about 2x (a very dark photo is brightened, not blown up).
    const black = Math.min(low, 0.12) * 0.85;
    const white = 1 - (1 - Math.max(high, 0.5)) * 0.85;
    // Midtones: a median between 0.4 and 0.6 is left alone; darker images
    // are brightened towards 0.4, bright ones only gently darkened (a bright
    // scene such as a white wall is usually meant to be bright).
    const m = clamp((median - black) / (white - black), 0.05, 0.95);
    let gamma = 1;
    if (m < 0.4) gamma = clamp(1 + (Math.log(0.4) / Math.log(m) - 1) * 0.8, 0.65, 1);
    else if (m > 0.6) gamma = clamp(1 + (Math.log(0.6) / Math.log(m) - 1) * 0.5, 1, 1.15);

    // 3. Contrast: flat images (low spread after levels) get a small boost.
    let sum = 0;
    let sumSq = 0;
    for (let i = 0; i < bins; i += 1) {
        if (!histogram[i]) continue;
        const v = clamp01((i / (bins - 1) - black) / (white - black)) ** gamma;
        sum += v * histogram[i];
        sumSq += v * v * histogram[i];
    }
    const mean = sum / pixels;
    const spread = Math.sqrt(Math.max(0, sumSq / pixels - mean * mean));
    const contrast = clamp(1 + (0.2 - spread) * 0.6, 1, 1.12);

    // 4. Colour: dull images get more saturation; vivid ones a touch.
    const avgSaturation = midCount ? saturationSum / midCount : 0.3;
    const saturation = clamp(1 + (0.3 - avgSaturation) * 0.8, 1.03, 1.25);

    return { gains, black, white, gamma, contrast, saturation };
}

// Eases live settings towards a new measurement, so the picture doesn't jump
// when the lighting or framing changes. amount 0 = keep, 1 = replace.
export function blendAuto(from, to, amount) {
    if (!from) return to;
    const mix = (a, b) => a + (b - a) * amount;
    return {
        gains: from.gains.map((gain, i) => mix(gain, to.gains[i])),
        black: mix(from.black, to.black),
        white: mix(from.white, to.white),
        gamma: mix(from.gamma, to.gamma),
        contrast: mix(from.contrast, to.contrast),
        saturation: mix(from.saturation, to.saturation),
    };
}

// Rounded, so small measurement noise doesn't create a new SVG filter.
export function roundAuto(auto) {
    const r = (v) => Math.round(v * 200) / 200;
    return {
        gains: auto.gains.map(r),
        black: r(auto.black),
        white: r(auto.white),
        gamma: r(auto.gamma),
        contrast: r(auto.contrast),
        saturation: r(auto.saturation),
    };
}
