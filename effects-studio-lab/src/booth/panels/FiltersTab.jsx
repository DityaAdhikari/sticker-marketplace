// Filters tab: one-click Auto-enhance, preset filters with thumbnails, and
// optional manual adjustments. It edits whichever "look" is on screen: the
// live camera's (used for new shots) or, while reviewing, that photo's own.
import Section from "./Section";
import { SunIcon, WandIcon } from "../icons";
import { ADJUSTMENTS, DEFAULT_ADJUST, isAdjusted, previewCss } from "../../effects/filters";

// The tone sliders are grouped after the basic three.
const BASIC = ADJUSTMENTS.slice(0, 3);
const TONE = ADJUSTMENTS.slice(3);

function Slider({ id, label, value, onChange }) {
    return (
        <label className="booth-slider">
            <span>{label}</span>
            <input
                type="range"
                min="-100"
                max="100"
                step="1"
                value={value}
                style={{ "--fill": `${(value + 100) / 2}%` }}
                onChange={(event) => onChange(id, Number(event.target.value))}
                onDoubleClick={() => onChange(id, 0)}
                title="Double-click to reset"
            />
            <output>{value > 0 ? `+${value}` : value}</output>
        </label>
    );
}

function AutoEnhance({ on, busy, available, target, onClick }) {
    const status = busy ? "Enhancing…" : on ? "On" : null;
    return (
        <div className="booth-auto">
            <button
                type="button"
                className={`booth-auto-btn ${on ? "is-on" : ""}`}
                aria-pressed={on}
                disabled={busy || (!on && !available)}
                onClick={onClick}
            >
                <span className="booth-auto-icon">
                    <WandIcon size={20} />
                </span>
                <span className="booth-auto-text">
                    <strong>Auto-enhance</strong>
                    <small>
                        {on
                            ? target === "live"
                                ? "Correcting the camera as the light changes"
                                : "Exposure, white balance, contrast and colour corrected"
                            : "Fix exposure, white balance, contrast and colour in one click"}
                    </small>
                </span>
                {status && <span className="booth-auto-status">{status}</span>}
            </button>
            {!available && !on && <p className="booth-auto-hint">Start the camera or open a photo to use it.</p>}
            {on && <p className="booth-auto-hint">Use the compare button on the preview to check before and after.</p>}
        </div>
    );
}

export default function FiltersTab({
    filters,
    look,
    onChange,
    onAutoEnhance,
    autoBusy,
    autoAvailable,
    thumbnail,
    target,
}) {
    const adjust = { ...DEFAULT_ADJUST, ...look.adjust };
    const setAdjust = (id, value) => onChange({ ...look, adjust: { ...adjust, [id]: value } });
    const adjusted = isAdjusted(adjust);

    return (
        <>
            <p className="booth-note">
                {target === "photo"
                    ? "Editing the photo on screen. Its look is saved when you download it or add it to Studio."
                    : "Applies to the live camera and the photos you take next."}
            </p>

            <AutoEnhance
                on={Boolean(look.auto)}
                busy={autoBusy}
                available={autoAvailable}
                target={target}
                onClick={onAutoEnhance}
            />

            <Section title="Filter Options">
                <div className="booth-filter-grid">
                    {filters.map((filter) => {
                        const active = look.filterId === filter.id;
                        const css = previewCss(look, filter.id);
                        return (
                            <button
                                key={filter.id}
                                type="button"
                                className={`booth-filter-tile ${active ? "is-active" : ""}`}
                                aria-pressed={active}
                                onClick={() => onChange({ ...look, filterId: filter.id })}
                            >
                                <span className="booth-filter-thumb">
                                    {thumbnail ? (
                                        <img src={thumbnail} alt="" style={{ filter: css }} />
                                    ) : (
                                        <span className="booth-filter-swatch" style={{ filter: css }} />
                                    )}
                                </span>
                                <span>{filter.label}</span>
                            </button>
                        );
                    })}
                </div>
            </Section>

            {/* Optional: closed until opened, or already in use. */}
            <Section
                key={target}
                title="Manual adjustments"
                icon={<SunIcon size={17} />}
                defaultOpen={adjusted}
                action={
                    adjusted && (
                        <button type="button" className="booth-link-btn" onClick={() => onChange({ ...look, adjust: DEFAULT_ADJUST })}>
                            Reset
                        </button>
                    )
                }
            >
                {BASIC.map(({ id, label }) => (
                    <Slider key={id} id={id} label={label} value={adjust[id]} onChange={setAdjust} />
                ))}
                <span className="booth-slider-group">Tone</span>
                {TONE.map(({ id, label }) => (
                    <Slider key={id} id={id} label={label} value={adjust[id]} onChange={setAdjust} />
                ))}
            </Section>
        </>
    );
}
