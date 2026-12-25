// Right column: this session's photos. Click a photo to see it on the stage;
// tick it to select it. Selected photos (in the order they were ticked) are
// what Download and Add to Studio use, laid out by the chosen template.
import { lookToCss } from "../effects/filters";
import { slotCount } from "./templates";
import { CheckIcon, CloseIcon, DownloadIcon, ImageIcon, StudioIcon, TrashIcon } from "./icons";
import { LOGIN_URL } from "./api";

const MIN_SLOTS = 4;

function sendLabel(sending, count) {
    if (sending) return `Sending ${sending.done}/${sending.total}…`;
    return count ? `Add ${count} to Studio` : "Add to Studio";
}

export default function PhotosPanel({
    id,
    onClose,
    photos,
    viewId,
    selectedIds,
    template,
    user,
    sending,
    working,
    notice,
    onView,
    onToggleSelect,
    onSelectAll,
    onClearSelection,
    onClearAll,
    onDownload,
    onSendToStudio,
}) {
    const emptySlots = Math.max(0, MIN_SLOTS - photos.length);
    const count = selectedIds.length;
    const numbered = slotCount(template) > 1;
    const allSelected = photos.length > 0 && count === photos.length;
    const loggedOut = user === null;
    // Output count: one per photo for Single, otherwise one card per group.
    const outputs = numbered ? Math.ceil(count / slotCount(template)) : count;

    return (
        <aside id={id} className="booth-photos" aria-label="Your photos">
            <div className="booth-photos-head">
                <h2>
                    Your Photos
                    {photos.length > 0 && <span className="booth-count">{photos.length}</span>}
                </h2>
                <button type="button" className="booth-icon-btn" onClick={onClose} aria-label="Close Your Photos" title="Close">
                    <CloseIcon size={18} />
                </button>
            </div>

            {photos.length > 0 && (
                <div className="booth-photos-tools">
                    <button
                        type="button"
                        className="booth-link-btn"
                        onClick={allSelected ? onClearSelection : onSelectAll}
                    >
                        {allSelected ? "Deselect all" : `Select all${count ? ` (${count})` : ""}`}
                    </button>
                    <button
                        type="button"
                        className="booth-text-btn"
                        onClick={onClearAll}
                        disabled={Boolean(sending)}
                    >
                        <TrashIcon size={16} /> Clear All
                    </button>
                </div>
            )}

            <ul className="booth-thumbs">
                {photos.map((photo, index) => {
                    const order = selectedIds.indexOf(photo.id);
                    const selected = order !== -1;
                    const number = photos.length - index;
                    return (
                        <li
                            key={photo.id}
                            className={`booth-thumb ${selected ? "is-selected" : ""} ${photo.id === viewId ? "is-viewing" : ""}`}
                        >
                            <button
                                type="button"
                                className="booth-thumb-view"
                                onClick={() => onView(photo.id)}
                                aria-label={`View photo ${number}`}
                                aria-current={photo.id === viewId ? "true" : undefined}
                            >
                                <img src={photo.url} alt="" style={{ filter: lookToCss(photo.look) }} />
                            </button>
                            <button
                                type="button"
                                className="booth-thumb-check"
                                onClick={() => onToggleSelect(photo.id)}
                                aria-pressed={selected}
                                aria-label={`Select photo ${number}`}
                            >
                                {selected && (numbered ? order + 1 : <CheckIcon size={14} />)}
                            </button>
                        </li>
                    );
                })}
                {Array.from({ length: emptySlots }, (_, i) => (
                    <li key={`empty-${i}`} className="booth-thumb booth-thumb--empty" aria-hidden="true">
                        <ImageIcon size={18} />
                        <span>{photos.length + i + 1}</span>
                    </li>
                ))}
            </ul>

            <div className="booth-photos-foot">
                {notice && (
                    <p className={`booth-message ${notice.tone === "error" ? "is-error" : ""}`} role="status">
                        {notice.text}
                    </p>
                )}
                {loggedOut && (
                    <p className="booth-hint">
                        <a href={LOGIN_URL}>Log in</a> before taking photos to send them to Studio. Photos here
                        aren't saved until you download them or add them to Studio.
                    </p>
                )}
                <button
                    type="button"
                    className="booth-btn booth-btn--primary"
                    onClick={onSendToStudio}
                    disabled={!count || loggedOut || working}
                    title={loggedOut ? "Log in to use Studio" : "Upload to your library and open them in Studio"}
                >
                    <StudioIcon size={17} />
                    {sendLabel(sending, count)}
                </button>
                <button
                    type="button"
                    className="booth-btn"
                    onClick={onDownload}
                    disabled={!count || working}
                >
                    <DownloadIcon size={17} />
                    {outputs > 1 ? `Download ${outputs} files` : "Download"}
                </button>
            </div>
        </aside>
    );
}
