// Effects tab. The accessories themselves (ears, glasses, crowns…) are added
// by StickerNest admins (Admin › Effects Studio) and come from
// /api/booth/config; the booth ships none of its own. Tap one to wear it,
// tap again to take it off; several can be worn at once. Face tracking's
// guide switches are here too.
import Section from "./Section";
import { CheckIcon, SparklesIcon } from "../icons";

function AccessoryGrid({ effects, error, wornIds, loadedIds, onToggle }) {
    if (error) {
        return <p className="booth-empty">Couldn't load effects right now. {error}</p>;
    }
    if (effects === null) {
        return <p className="booth-empty">Loading effects…</p>;
    }
    if (effects.length === 0) {
        return (
            <div className="booth-empty booth-empty--art">
                <span className="booth-empty-icon">
                    <SparklesIcon size={26} />
                </span>
                <strong>No accessories yet</strong>
                <span>Ears, glasses, crowns and more will show up here once the StickerNest team adds them.</span>
            </div>
        );
    }

    // Grouped by the categories admins set; uncategorised ones come last.
    const groups = new Map();
    for (const effect of effects) {
        const key = effect.category ?? "More";
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(effect);
    }

    return [...groups].map(([category, items]) => (
        <div key={category} className="booth-effect-group">
            {groups.size > 1 && <h3>{category}</h3>}
            <ul className="booth-effect-grid">
                {items.map((effect) => {
                    const on = wornIds.includes(effect.id);
                    const ready = loadedIds.has(effect.id);
                    return (
                        <li key={effect.id}>
                            <button
                                type="button"
                                className={`booth-effect-tile ${on ? "is-on" : ""}`}
                                aria-pressed={on}
                                aria-label={effect.name}
                                title={effect.name}
                                disabled={!ready}
                                onClick={() => onToggle(effect.id)}
                            >
                                <img src={effect.image_url} alt="" loading="lazy" />
                                {on && (
                                    <span className="booth-effect-check" aria-hidden="true">
                                        <CheckIcon size={12} />
                                    </span>
                                )}
                            </button>
                        </li>
                    );
                })}
            </ul>
        </div>
    ));
}

export default function EffectsTab({
    effects,
    effectsError,
    wornIds,
    loadedIds,
    onToggle,
    onClear,
    cameraLive,
    showGuides,
    onShowGuides,
    occlusionAware,
    onOcclusionAware,
    orientation3d,
    onOrientation3d,
    interpolate,
    onInterpolate,
}) {
    return (
        <>
            {wornIds.length > 0 && !cameraLive && (
                <p className="booth-note">Accessories show on the live camera. Start it or go back to the camera to see them.</p>
            )}

            <Section
                title="Decorations"
                action={
                    wornIds.length > 0 && (
                        <button type="button" className="booth-link-btn" onClick={onClear}>
                            Remove all
                        </button>
                    )
                }
            >
                <AccessoryGrid
                    effects={effects}
                    error={effectsError}
                    wornIds={wornIds}
                    loadedIds={loadedIds}
                    onToggle={onToggle}
                />
            </Section>

            <Section title="Face tracking" defaultOpen={false}>
                <label className="booth-switch" title="Accessories turn with your head when you look up, down or to the side. Off: they stay flat and only tilt.">
                    <input
                        type="checkbox"
                        role="switch"
                        checked={orientation3d}
                        onChange={(event) => onOrientation3d(event.target.checked)}
                    />
                    <span>3D head orientation</span>
                </label>
                <label className="booth-switch" title="Redraws accessories on every screen frame between tracking results. Off: they move only when a new result arrives.">
                    <input
                        type="checkbox"
                        role="switch"
                        checked={interpolate}
                        onChange={(event) => onInterpolate(event.target.checked)}
                    />
                    <span>Smooth motion</span>
                </label>
                <label className="booth-switch">
                    <input
                        type="checkbox"
                        role="switch"
                        checked={showGuides}
                        onChange={(event) => onShowGuides(event.target.checked)}
                    />
                    <span>Show face guides</span>
                </label>
                <label
                    className="booth-switch"
                    title="Hides face landmarks that aren't on visible face skin, e.g. a mouth behind a hand"
                >
                    <input
                        type="checkbox"
                        role="switch"
                        checked={occlusionAware}
                        disabled={!showGuides}
                        onChange={(event) => onOcclusionAware(event.target.checked)}
                    />
                    <span>Hide covered landmarks</span>
                    <span className="booth-beta">Experimental</span>
                </label>
            </Section>
        </>
    );
}
