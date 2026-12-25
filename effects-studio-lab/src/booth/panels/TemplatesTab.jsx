// Templates tab: pick a layout, select photos in "Your Photos", and they're
// put together into a strip / grid / polaroid when you download or add them
// to Studio. Shows a preview of the first card, and lets the card colour and
// caption text colour be chosen.
import { useEffect, useState } from "react";
import Section from "./Section";
import { CheckIcon } from "../icons";
import { ShotsStepper, TemplateArt } from "../LayoutPicker";
import {
    autoTextColor,
    CARD_COLORS,
    cardColors,
    composeTemplate,
    contrastRatio,
    groupPhotos,
    shotsSummary,
    slotCount,
} from "../templates";
import { canvasToBlob } from "../capture";

// A key that changes whenever the preview would look different.
function previewKey(template, photos, style) {
    return `${template.id}|${style.background}|${style.text}|${photos.map((p) => `${p.id}:${JSON.stringify(p.look)}`).join(",")}`;
}

function TemplatePreview({ template, photos, style }) {
    const [preview, setPreview] = useState({ key: null, url: null });
    const key = previewKey(template, photos, style);

    useEffect(() => {
        let cancelled = false;
        let url = null;
        composeTemplate(template, photos, style)
            .then((canvas) => canvasToBlob(canvas, "image/jpeg", 0.8))
            .then((blob) => {
                if (cancelled) return;
                url = URL.createObjectURL(blob);
                setPreview({ key, url });
            })
            .catch(() => {});
        return () => {
            cancelled = true;
            if (url) URL.revokeObjectURL(url);
        };
        // key captures every input that changes the picture
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [key]);

    return (
        <div className="booth-template-preview">
            {preview.key === key && preview.url ? (
                <img src={preview.url} alt={`${template.label} preview`} />
            ) : (
                <span className="booth-empty">Building preview…</span>
            )}
        </div>
    );
}

// Below this contrast, custom caption text is flagged as hard to read
// (WCAG's minimum for large text).
const MIN_CONTRAST = 3;

function Swatch({ color, label, active, onClick }) {
    return (
        <button
            type="button"
            className={`booth-swatch ${active ? "is-active" : ""}`}
            style={{ "--swatch": color, "--swatch-ink": autoTextColor(color) }}
            aria-pressed={active}
            aria-label={label}
            title={label}
            onClick={onClick}
        >
            {active && <CheckIcon size={14} />}
        </button>
    );
}

function CardColors({ style, onChange }) {
    const preset = CARD_COLORS.find((c) => c.value.toLowerCase() === style.background.toLowerCase());
    const customText = style.text !== "auto";
    const { ink } = cardColors(style);
    const lowContrast = customText && contrastRatio(style.background, style.text) < MIN_CONTRAST;

    return (
        <Section title="Card colour">
            <div className="booth-swatches" role="group" aria-label="Card colour">
                {CARD_COLORS.map((color) => (
                    <Swatch
                        key={color.id}
                        color={color.value}
                        label={color.label}
                        active={preset?.id === color.id}
                        onClick={() => onChange({ ...style, background: color.value })}
                    />
                ))}
                <label
                    className={`booth-swatch booth-swatch--custom ${preset ? "" : "is-active"}`}
                    style={preset ? undefined : { "--swatch": style.background, "--swatch-ink": autoTextColor(style.background) }}
                    title="Custom colour"
                >
                    {!preset && <CheckIcon size={14} />}
                    <input
                        type="color"
                        value={style.background}
                        onChange={(event) => onChange({ ...style, background: event.target.value })}
                        aria-label="Custom card colour"
                    />
                </label>
            </div>
            <p className="booth-swatch-name">{preset ? preset.label : `Custom ${style.background.toUpperCase()}`}</p>

            <div className="booth-text-color">
                <span>Text colour</span>
                <div className="booth-segmented booth-segmented--small" role="group" aria-label="Text colour">
                    <button
                        type="button"
                        className={customText ? "" : "is-active"}
                        aria-pressed={!customText}
                        onClick={() => onChange({ ...style, text: "auto" })}
                    >
                        Auto
                    </button>
                    <button
                        type="button"
                        className={customText ? "is-active" : ""}
                        aria-pressed={customText}
                        onClick={() => onChange({ ...style, text: ink })}
                    >
                        Custom
                    </button>
                </div>
                {customText && (
                    <label className="booth-swatch booth-swatch--small is-active" style={{ "--swatch": style.text }} title="Pick text colour">
                        <input
                            type="color"
                            value={style.text}
                            onChange={(event) => onChange({ ...style, text: event.target.value })}
                            aria-label="Custom text colour"
                        />
                    </label>
                )}
            </div>
            <p className={`booth-swatch-hint ${lowContrast ? "is-warning" : ""}`} role={lowContrast ? "alert" : undefined}>
                {lowContrast
                    ? "This text colour is hard to read on the card. Try Auto or a stronger colour."
                    : customText
                      ? "Your text colour is used for the caption."
                      : "Auto picks dark or light text so the caption stays readable."}
            </p>
        </Section>
    );
}

export default function TemplatesTab({
    templates,
    template,
    onChange,
    shots,
    onShots,
    selectedPhotos,
    cardStyle,
    onCardStyle,
}) {
    const slots = slotCount(template);
    const groups = groupPhotos(template, selectedPhotos);
    const count = selectedPhotos.length;

    let status;
    if (count === 0) {
        status = template.id === "single"
            ? "Select photos in Your Photos to download them or add them to Studio."
            : `Select ${slots === 1 ? "a photo" : `up to ${slots} photos`} in Your Photos to fill this template.`;
    } else if (template.id === "single") {
        status = `${count} photo${count === 1 ? "" : "s"} selected, each kept as its own picture.`;
    } else {
        const cards = groups.length;
        status = `${count} photo${count === 1 ? "" : "s"} selected → ${cards} ${template.label.toLowerCase()}${cards === 1 ? "" : "s"}.`;
    }

    return (
        <>
            <Section title="Layouts">
                <div className="booth-template-grid">
                    {templates.map((option) => {
                        const active = option.id === template.id;
                        return (
                            <button
                                key={option.id}
                                type="button"
                                className={`booth-template-tile ${active ? "is-active" : ""}`}
                                aria-pressed={active}
                                onClick={() => onChange(option.id)}
                            >
                                <TemplateArt template={option} />
                                <span className="booth-template-label">{option.label}</span>
                                <span className="booth-template-hint">{option.hint}</span>
                            </button>
                        );
                    })}
                </div>
            </Section>

            <Section title="Camera">
                <ShotsStepper value={shots} onChange={onShots} />
                <p className="booth-swatch-hint">
                    One press of the shutter takes {shotsSummary(template, shots)}, with a countdown before each.
                </p>
            </Section>

            <p className="booth-note" role="status">
                {status}
            </p>

            {template.id !== "single" && <CardColors style={cardStyle} onChange={onCardStyle} />}

            {template.id !== "single" && count > 0 && (
                <Section title={groups.length > 1 ? "Preview (first card)" : "Preview"}>
                    <TemplatePreview template={template} photos={groups[0]} style={cardStyle} />
                </Section>
            )}
        </>
    );
}
