// How many photos one press of the shutter takes (beside Start camera,
// beside the shutter and in the Templates tab), and the small layout drawings.
import { MAX_SHOTS, MIN_SHOTS, slotCount } from "./templates";

export function TemplateArt({ template }) {
    const slots = slotCount(template);
    return (
        <span
            className={`booth-template-art is-${template.id}`}
            style={{ "--cols": template.cols, "--rows": template.rows }}
            aria-hidden="true"
        >
            {Array.from({ length: slots }, (_, i) => (
                <span key={i} />
            ))}
        </span>
    );
}

// compact: just "− N +" (beside the Start camera button and the shutter),
// named for screen readers and on hover.
export function ShotsStepper({ value, onChange, label = "Photos per go", compact = false, disabled = false }) {
    return (
        <div className={`booth-shots ${compact ? "is-compact" : ""}`} title={compact ? label : undefined}>
            {!compact && <span className="booth-shots-label">{label}</span>}
            <div className="booth-shots-control" role="group" aria-label={label}>
                <button
                    type="button"
                    onClick={() => onChange(Math.max(MIN_SHOTS, value - 1))}
                    disabled={disabled || value <= MIN_SHOTS}
                    aria-label="Fewer photos"
                >
                    −
                </button>
                <output aria-live="polite">{value}</output>
                <button
                    type="button"
                    onClick={() => onChange(Math.min(MAX_SHOTS, value + 1))}
                    disabled={disabled || value >= MAX_SHOTS}
                    aria-label="More photos"
                >
                    +
                </button>
            </div>
        </div>
    );
}
