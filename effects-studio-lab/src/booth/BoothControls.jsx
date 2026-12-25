// The row under the booth screen.
// Live: upload · timer · shutter (takes the chosen number of photos;
// a stop button while they're being taken) · photos per go · switch camera.
// Reviewing a photo: retake/remove · download · back to camera.
// Camera off: upload · start camera · photos per go (− N +).
import { useRef } from "react";
import { CameraIcon, DownloadIcon, ImageIcon, SwitchIcon, TimerIcon } from "./icons";
import { ShotsStepper } from "./LayoutPicker";

function UploadButton({ onUpload, disabled }) {
    const inputRef = useRef(null);
    return (
        <>
            <button
                type="button"
                className="booth-round-btn"
                onClick={() => inputRef.current?.click()}
                disabled={disabled}
                aria-label="Add photos from your device"
                title="Add photos from your device"
            >
                <ImageIcon size={22} />
            </button>
            <input
                ref={inputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                multiple
                hidden
                onChange={(event) => {
                    onUpload(Array.from(event.target.files ?? []));
                    event.target.value = "";
                }}
            />
        </>
    );
}

export default function BoothControls({
    status,
    photo,
    busy,
    seriesActive,
    onCancelSeries,
    shots = 1,
    onShots,
    timer,
    canSwitch,
    onStart,
    onCapture,
    onSwitch,
    onToggleTimer,
    onUpload,
    onRetake,
    onDownloadPhoto,
    onBackToCamera,
}) {
    if (photo) {
        return (
            <div className="booth-controls">
                <button type="button" className="booth-btn" onClick={onRetake}>
                    {photo.source === "camera" ? "Retake" : "Remove"}
                </button>
                <button type="button" className="booth-btn booth-btn--primary" onClick={onDownloadPhoto}>
                    <DownloadIcon size={17} /> Download
                </button>
                <button type="button" className="booth-btn booth-btn--ghost" onClick={onBackToCamera}>
                    Back to camera
                </button>
            </div>
        );
    }

    if (status !== "live") {
        const startLabel = status === "starting" ? "Starting…" : status === "error" ? "Try again" : "Start camera";
        return (
            <div className="booth-controls">
                <UploadButton onUpload={onUpload} />
                {/* Just the camera symbol, then how many photos per go. */}
                <button
                    type="button"
                    className="booth-btn booth-btn--primary booth-start-btn"
                    onClick={onStart}
                    disabled={status === "starting"}
                    aria-label={startLabel}
                    title={startLabel}
                >
                    <CameraIcon size={20} />
                </button>
                <ShotsStepper value={shots} onChange={onShots} compact />
            </div>
        );
    }

    const shutterLabel =
        shots > 1
            ? `Take ${shots} photos, ${timer || 3} seconds apart`
            : timer
              ? `Capture photo in ${timer} seconds`
              : "Capture photo";

    return (
        <div className="booth-controls booth-controls--live">
            <div className="booth-controls-side">
                <UploadButton onUpload={onUpload} disabled={busy} />
                <button
                    type="button"
                    className={`booth-round-btn ${timer ? "is-on" : ""}`}
                    onClick={onToggleTimer}
                    disabled={busy}
                    aria-label={`Timer: ${timer ? `${timer} seconds` : "off"}`}
                    title="Countdown timer"
                >
                    <TimerIcon size={22} />
                    {timer > 0 && <span className="booth-icon-badge">{timer}s</span>}
                </button>
            </div>

            {seriesActive ? (
                // While counting down / taking a series the shutter stops it.
                <button
                    type="button"
                    className="booth-shutter is-stop"
                    onClick={onCancelSeries}
                    aria-label="Stop taking photos"
                    title="Stop"
                >
                    <span className="booth-stop-square" aria-hidden="true" />
                </button>
            ) : (
                <button
                    type="button"
                    className="booth-shutter"
                    onClick={onCapture}
                    disabled={busy}
                    aria-label={shutterLabel}
                    title={shutterLabel}
                >
                    <CameraIcon size={34} />
                </button>
            )}

            <div className="booth-controls-side">
                {/* Photos per go, right of the shutter; locked while taking them. */}
                <ShotsStepper value={shots} onChange={onShots} compact disabled={busy} />
                <button
                    type="button"
                    className="booth-round-btn"
                    onClick={onSwitch}
                    disabled={!canSwitch || busy}
                    aria-label="Switch camera"
                    title={canSwitch ? "Switch camera" : "Only one camera found"}
                >
                    <SwitchIcon size={22} />
                </button>
            </div>
        </div>
    );
}
