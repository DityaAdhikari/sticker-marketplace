// Portrait / Landscape switch. `compact` shows icons only, for the stage corner.
import { FRAMINGS } from "./framing";
import { LandscapeIcon, PortraitIcon } from "./icons";

const ICONS = { portrait: PortraitIcon, landscape: LandscapeIcon };

export default function FramingToggle({ value, onChange, compact = false }) {
    return (
        <div className={`booth-segmented ${compact ? "booth-segmented--glass" : ""}`} role="group" aria-label="Framing">
            {Object.values(FRAMINGS).map((framing) => {
                const FramingIcon = ICONS[framing.id];
                return (
                    <button
                        key={framing.id}
                        type="button"
                        className={value === framing.id ? "is-active" : ""}
                        aria-pressed={value === framing.id}
                        aria-label={compact ? framing.label : undefined}
                        title={framing.label}
                        onClick={() => onChange(framing.id)}
                    >
                        <FramingIcon size={16} />
                        {!compact && framing.label}
                    </button>
                );
            })}
        </div>
    );
}
