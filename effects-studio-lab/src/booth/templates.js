// Photo templates: layouts that put several selected photos on one card
// (a strip, a grid, a polaroid). "Single" keeps each photo as its own file.
//
// Each layout is a grid of slots: cols × rows, every slot slotWidth wide with
// the given width/height ratio, `pad` around the edge, `gap` between slots and
// a `caption` band at the bottom for the StickerNest signature.
import { canvasToBlob } from "./capture";
import { drawCover, loadImage } from "./photoRender";

export const TEMPLATES = [
    { id: "single", label: "Single", hint: "Each photo on its own", cols: 1, rows: 1 },
    {
        id: "polaroid",
        label: "Polaroid",
        hint: "1 photo, instant-film frame",
        cols: 1,
        rows: 1,
        slotRatio: 1,
        slotWidth: 1000,
        pad: 56,
        gap: 0,
        caption: 200,
    },
    {
        id: "duo",
        label: "Side by Side",
        hint: "2 photos",
        cols: 2,
        rows: 1,
        slotRatio: 3 / 4,
        slotWidth: 760,
        pad: 48,
        gap: 28,
        caption: 130,
    },
    {
        id: "strip",
        label: "Photo Strip",
        hint: "3 photos, booth strip",
        cols: 1,
        rows: 3,
        slotRatio: 4 / 3,
        slotWidth: 640,
        pad: 40,
        gap: 24,
        caption: 140,
    },
    {
        id: "grid",
        label: "2 × 2 Grid",
        hint: "4 photos",
        cols: 2,
        rows: 2,
        slotRatio: 1,
        slotWidth: 720,
        pad: 48,
        gap: 28,
        caption: 130,
    },
];

// Card colours. The default is a warm cream that matches the booth.
export const CARD_COLORS = [
    { id: "cream", label: "Cream", value: "#F6EEE3" },
    { id: "white", label: "White", value: "#FFFFFF" },
    { id: "black", label: "Black", value: "#1F1B19" },
    { id: "blush", label: "Blush pink", value: "#F2D5CF" },
    { id: "chocolate", label: "Chocolate brown", value: "#5A3B2C" },
    { id: "green", label: "Muted green", value: "#A3AC8C" },
];

// The text colours Auto picks from: the booth's dark ink, or a warm white.
const DARK_INK = "#493326";
const LIGHT_INK = "#FFF8F0";

// background: a hex colour; text: "auto" (best contrast) or a hex colour.
export const DEFAULT_CARD_STYLE = { background: CARD_COLORS[0].value, text: "auto" };

function hexToRgb(hex) {
    const value = hex.replace("#", "");
    const full = value.length === 3 ? [...value].map((c) => c + c).join("") : value;
    const n = parseInt(full, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbToHex(rgb) {
    return `#${rgb.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
}

// WCAG relative luminance and contrast ratio (1–21).
function luminance(hex) {
    const [r, g, b] = hexToRgb(hex).map((v) => {
        const c = v / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a, b) {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
}

// The more readable of the two inks on this background.
export function autoTextColor(background) {
    return contrastRatio(background, DARK_INK) >= contrastRatio(background, LIGHT_INK) ? DARK_INK : LIGHT_INK;
}

// a → b by amount (0–1), as hex.
function mix(a, b, amount) {
    const ca = hexToRgb(a);
    const cb = hexToRgb(b);
    return rgbToHex(ca.map((v, i) => v + (cb[i] - v) * amount));
}

// Every colour a card needs, from the user's choice.
export function cardColors(style = DEFAULT_CARD_STYLE) {
    const paper = style.background;
    const ink = style.text === "auto" ? autoTextColor(paper) : style.text;
    return {
        paper,
        ink,
        // The date line: the ink, softened towards the card.
        muted: mix(ink, paper, 0.28),
        // Slots still waiting for a photo: a shade off the card.
        empty: mix(paper, ink, 0.1),
    };
}

export function getTemplate(id) {
    return TEMPLATES.find((template) => template.id === id) ?? TEMPLATES[0];
}

export function slotCount(template) {
    return template.cols * template.rows;
}

// How many photos one press of the shutter takes (a series).
export const MIN_SHOTS = 1;
export const MAX_SHOTS = 8;

// The photo count a layout starts with: one per slot (Single: one).
export function defaultShots(template) {
    return template.id === "single" ? 1 : slotCount(template);
}

// What a series of `shots` photos becomes in this layout.
export function shotsSummary(template, shots) {
    if (template.id === "single") return shots === 1 ? "1 photo" : `${shots} photos in a row`;
    const slots = slotCount(template);
    const cards = Math.ceil(shots / slots);
    const name = template.label.toLowerCase();
    const card = cards === 1 ? `1 ${name}` : `${cards} ${name}s`;
    const spare = cards * slots - shots;
    return `${shots} photo${shots === 1 ? "" : "s"} → ${card}${spare ? ` (${spare} empty)` : ""}`;
}

// Photos split into one group per card: 5 photos in a 4-slot grid make 2 cards.
export function groupPhotos(template, photos) {
    const size = slotCount(template);
    const groups = [];
    for (let i = 0; i < photos.length; i += size) groups.push(photos.slice(i, i + size));
    return groups;
}

// Slots take the shape of the card's photos (its first photo), so portrait
// shots get portrait slots and nothing is cut off. Within limits, so an odd
// upload doesn't make a strip kilometres long.
const MIN_SLOT_RATIO = 0.6;
const MAX_SLOT_RATIO = 1.8;

export function slotRatioFor(template, photos = []) {
    const first = photos[0];
    if (!first?.width || !first?.height) return template.slotRatio;
    return Math.min(MAX_SLOT_RATIO, Math.max(MIN_SLOT_RATIO, first.width / first.height));
}

function layout(template, slotRatio = template.slotRatio) {
    const { cols, rows, slotWidth, pad, gap, caption } = template;
    const slotHeight = Math.round(slotWidth / slotRatio);
    const width = pad * 2 + cols * slotWidth + (cols - 1) * gap;
    const height = pad + rows * slotHeight + (rows - 1) * gap + Math.max(pad, caption);
    const slots = [];
    for (let row = 0; row < rows; row++) {
        for (let col = 0; col < cols; col++) {
            slots.push({
                x: pad + col * (slotWidth + gap),
                y: pad + row * (slotHeight + gap),
                width: slotWidth,
                height: slotHeight,
            });
        }
    }
    return { width, height, slots, captionTop: height - Math.max(pad, caption) };
}

/**
 * The caption under the photos, as text lines:
 * [{ content, font, weight, italic, size, color, x, y }] in card pixels,
 * each centred on (x, y). The same lines are drawn into downloads and sent
 * to the studio as editable text.
 */
function captionLines({ width, height, captionTop }, { ink, muted }) {
    const band = height - captionTop;
    const centre = width / 2;
    const titleSize = Math.round(Math.min(band * 0.34, width * 0.075));
    const date = new Date().toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    return [
        {
            content: "StickerNest",
            font: "Playfair Display",
            fallback: "Georgia, serif",
            weight: 600,
            italic: true,
            size: titleSize,
            color: ink,
            x: centre,
            y: captionTop + band * 0.44,
        },
        {
            content: `${date}  ·  Capture · Decorate · Keep the memories`,
            font: "DM Sans",
            fallback: "system-ui, sans-serif",
            weight: 500,
            italic: false,
            size: Math.round(titleSize * 0.42),
            color: muted,
            x: centre,
            y: captionTop + band * 0.74,
        },
    ];
}

function drawCaption(context, lines) {
    context.textAlign = "center";
    context.textBaseline = "middle";
    for (const line of lines) {
        context.fillStyle = line.color;
        context.font = `${line.italic ? "italic " : ""}${line.weight} ${line.size}px "${line.font}", ${line.fallback}`;
        context.fillText(line.content, line.x, line.y);
    }
}

/**
 * One template card from up to slotCount(template) photos, each drawn with
 * its own look, on the chosen card colour. Empty slots are a shade off it.
 *
 * Returns { canvas, captions }. With bakeCaption false the caption is left
 * off the picture, and captions describes it (positions and sizes as
 * fractions of the card) so the studio can add it back as editable text.
 */
export async function composeTemplateCard(template, photos, style = DEFAULT_CARD_STYLE, { bakeCaption = true } = {}) {
    const colors = cardColors(style);
    const geometry = layout(template, slotRatioFor(template, photos));
    const images = await Promise.all(photos.map((photo) => loadImage(photo.url)));
    // Canvas text only uses web fonts that have finished loading.
    await document.fonts?.ready;

    const canvas = document.createElement("canvas");
    canvas.width = geometry.width;
    canvas.height = geometry.height;
    const context = canvas.getContext("2d");
    context.fillStyle = colors.paper;
    context.fillRect(0, 0, canvas.width, canvas.height);

    const radius = Math.round(template.slotWidth * 0.018);
    geometry.slots.forEach((slot, index) => {
        if (images[index]) {
            drawCover(context, images[index], slot, { look: photos[index].look, radius });
        } else {
            context.fillStyle = colors.empty;
            context.beginPath();
            context.roundRect(slot.x, slot.y, slot.width, slot.height, radius);
            context.fill();
        }
    });

    const lines = captionLines(geometry, colors);
    if (bakeCaption) drawCaption(context, lines);
    const captions = lines.map((line) => ({
        content: line.content,
        font: line.font,
        bold: line.weight >= 600,
        italic: line.italic,
        color: line.color,
        cx: line.x / geometry.width,
        cy: line.y / geometry.height,
        // Font size as a share of the card's height
        size: line.size / geometry.height,
    }));
    return { canvas, captions };
}

export async function composeTemplate(template, photos, style) {
    return (await composeTemplateCard(template, photos, style)).canvas;
}

export async function composeTemplateBlob(template, photos, style, options) {
    const { canvas, captions } = await composeTemplateCard(template, photos, style, options);
    return { blob: await canvasToBlob(canvas), captions };
}
