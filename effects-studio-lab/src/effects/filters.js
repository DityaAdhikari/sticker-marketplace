// Booth filter presets, Auto-enhance and the Adjust sliders.
//
// A "look" is { filterId, auto, adjust }:
//   auto    null, or Auto-enhance settings measured from the image (tone.js)
//   adjust  { brightness, contrast, saturation, warmth, highlights, shadows }
// Photos keep their look separately from their pixels, so it can still be
// changed after the shot; it's baked in on download or Add to Studio.
//
// A look is drawn in two steps, in this order:
//   1. tone curves (Auto-enhance levels and white balance, warmth,
//      highlights, shadows): an SVG filter on screen, a lookup table on save;
//   2. a CSS filter string (Auto-enhance contrast and colour, the preset,
//      brightness / contrast / saturation), used as-is on screen and as
//      CanvasRenderingContext2D.filter on save.
import { autoCss, toneFilterUrl } from "./tone";

export const FILTERS = [
    { id: "original", label: "Original", css: "none" },
    { id: "warm", label: "Warm", css: "sepia(0.22) saturate(1.25) brightness(1.04)" },
    { id: "cool", label: "Cool", css: "hue-rotate(-12deg) saturate(0.9) brightness(1.04) contrast(1.04)" },
    { id: "vintage", label: "Vintage", css: "sepia(0.45) contrast(0.9) brightness(1.08) saturate(0.85)" },
    { id: "sepia", label: "Sepia", css: "sepia(0.85)" },
    { id: "mono", label: "Mono", css: "grayscale(1) contrast(1.1)" },
    { id: "pop", label: "Pop", css: "saturate(1.6) contrast(1.1)" },
    { id: "soft", label: "Soft", css: "brightness(1.08) contrast(0.88) saturate(0.95)" },
];

// Sliders run from -100 to 100; 0 leaves the image unchanged.
export const ADJUSTMENTS = [
    { id: "brightness", label: "Brightness" },
    { id: "contrast", label: "Contrast" },
    { id: "saturation", label: "Saturation" },
    { id: "warmth", label: "Warmth" },
    { id: "highlights", label: "Highlights" },
    { id: "shadows", label: "Shadows" },
];

export const DEFAULT_ADJUST = { brightness: 0, contrast: 0, saturation: 0, warmth: 0, highlights: 0, shadows: 0 };
export const DEFAULT_LOOK = { filterId: "original", auto: null, adjust: DEFAULT_ADJUST };

export function getFilter(id) {
    return FILTERS.find((filter) => filter.id === id) ?? FILTERS[0];
}

// -100..100 → brightness/contrast 0.5–1.5, saturation 0–2.
function adjustCss({ brightness = 0, contrast = 0, saturation = 0 } = {}) {
    const parts = [];
    if (brightness) parts.push(`brightness(${1 + brightness / 200})`);
    if (contrast) parts.push(`contrast(${1 + contrast / 200})`);
    if (saturation) parts.push(`saturate(${1 + saturation / 100})`);
    return parts.join(" ");
}

// Step 2 only: the CSS filter part of a look, for canvas drawing (the tone
// curves are applied to the pixels separately; see photoRender.js).
export function lookCanvasCss(look = DEFAULT_LOOK) {
    const preset = getFilter(look.filterId).css;
    const css = [autoCss(look.auto), preset === "none" ? "" : preset, adjustCss(look.adjust)]
        .filter(Boolean)
        .join(" ");
    return css || "none";
}

// The full filter for showing a look on screen: tone curves, then the rest.
export function lookToCss(look = DEFAULT_LOOK) {
    const rest = lookCanvasCss(look);
    const css = [toneFilterUrl(look), rest === "none" ? "" : rest].filter(Boolean).join(" ");
    return css || "none";
}

// The same look with a different preset's CSS, for the filter thumbnails.
export function previewCss(look, filterId) {
    return lookToCss({ ...look, filterId });
}

export function isAdjusted(adjust) {
    return ADJUSTMENTS.some(({ id }) => (adjust?.[id] ?? 0) !== 0);
}

// True when the look leaves the picture untouched (nothing to compare).
export function isOriginal(look) {
    return look.filterId === "original" && !look.auto && !isAdjusted(look.adjust);
}
