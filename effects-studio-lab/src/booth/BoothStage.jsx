// The booth's screen: live video, the photo being reviewed, or a status card.
import { useEffect, useRef, useState } from "react";
import { CameraIcon, CompareIcon, FullscreenIcon } from "./icons";
import FramingToggle from "./FramingToggle";

function StatusCard({ tone = "neutral", title, children }) {
    return (
        <div className={`booth-card booth-card--${tone}`} role={tone === "error" ? "alert" : undefined}>
            <span className="booth-card-icon">
                <CameraIcon size={30} />
            </span>
            <h2>{title}</h2>
            <p>{children}</p>
        </div>
    );
}

// Fullscreen goes on the stage, not the screen: the stage is a size container,
// so the screen inside keeps its exact shape and the face guides stay aligned.
function useFullscreen() {
    const ref = useRef(null);
    const [active, setActive] = useState(false);

    useEffect(() => {
        const sync = () => setActive(document.fullscreenElement === ref.current);
        document.addEventListener("fullscreenchange", sync);
        return () => document.removeEventListener("fullscreenchange", sync);
    }, []);

    function toggle() {
        if (document.fullscreenElement) document.exitFullscreen();
        else ref.current?.requestFullscreen?.();
    }

    return { ref, active, toggle, supported: Boolean(document.fullscreenEnabled) };
}

// Before / after comparison: the original is shown left of a divider the
// user drags, the finished look to its right. For the live camera, a second
// <video> plays the same stream without the filter.
function useCompare(available) {
    const [on, setOn] = useState(false);
    const [split, setSplit] = useState(50);
    return { active: on && available, toggle: () => setOn(!on), split, setSplit };
}

function CompareLayer({ split, onSplit }) {
    return (
        <>
            <span className="booth-compare-line" style={{ left: `${split}%` }} aria-hidden="true">
                <span className="booth-compare-knob" />
            </span>
            <span className="booth-chip booth-compare-label booth-compare-label--before" aria-hidden="true">
                Before
            </span>
            <span className="booth-chip booth-compare-label booth-compare-label--after" aria-hidden="true">
                After
            </span>
            {/* The whole screen is the slider: click or drag anywhere. */}
            <input
                type="range"
                className="booth-compare-range"
                min="0"
                max="100"
                step="0.5"
                value={split}
                onChange={(event) => onSplit(Number(event.target.value))}
                aria-label="Before and after divider"
                aria-valuetext={`${Math.round(split)}% original`}
            />
        </>
    );
}

export default function BoothStage({
    videoRef,
    status,
    error,
    photo,
    liveFilterCss,
    photoFilterCss,
    compareAvailable,
    mirrored,
    frameRatio,
    objectPosition,
    framingId,
    onFraming,
    showGuides,
    accessoriesOverlayRef,
    faceOverlayRef,
    faceStatus,
    faceCount,
    landmarkOverlayRef,
    landmarkStatus,
    occlusionStatus,
    countdown,
    flashKey,
    series,
}) {
    const { ref: stageRef, active: isFullscreen, toggle: toggleFullscreen, supported: canFullscreen } = useFullscreen();
    const showVideo = status === "live" && !photo;
    const showOverlays = showVideo && showGuides;
    const compare = useCompare(Boolean(compareAvailable) && (Boolean(photo) || showVideo));
    const liveCompare = compare.active && showVideo;
    const beforeVideoRef = useRef(null);

    // The live "before" video shows the same camera stream; re-attach it
    // whenever the stream changes (camera switched, restarted).
    useEffect(() => {
        const before = beforeVideoRef.current;
        const stream = videoRef.current?.srcObject ?? null;
        if (!before || !liveCompare) return;
        if (before.srcObject !== stream) before.srcObject = stream;
        if (stream && before.paused) before.play().catch(() => {});
    });

    const faceLabel = {
        loading: "Starting face detection…",
        error: "Face detection unavailable",
        ready: faceCount === 0 ? "No faces detected" : `${faceCount} ${faceCount === 1 ? "face" : "faces"} detected`,
    }[faceStatus];
    const landmarkNote = { loading: "loading landmarks…", error: "landmarks unavailable" }[landmarkStatus];
    const occlusionNote = { loading: "loading occlusion check…", error: "occlusion check unavailable" }[occlusionStatus];
    const trackingLabel = [faceLabel, landmarkNote, occlusionNote].filter(Boolean).join(" · ");

    // The stage is the free space; the screen inside it takes the exact shape
    // of what's shown (frameRatio), as large as fits, so there are no dark bars.
    return (
        <div ref={stageRef} className={`booth-stage ${isFullscreen ? "is-fullscreen" : ""}`}>
            <div className="booth-screen" style={{ "--frame-ratio": frameRatio }}>
                {/* Always mounted and laid out (hidden with visibility, not display:none)
                    so the browser keeps decoding frames; useCamera calls play() itself. */}
                <video
                    ref={videoRef}
                    className={`booth-video ${showVideo ? "is-visible" : ""} ${mirrored ? "is-mirrored" : ""}`}
                    style={{ filter: liveFilterCss, objectPosition }}
                    muted
                    playsInline
                    aria-label="Live camera preview"
                />

                {/* Original camera picture, left of the compare divider. Under the
                    accessories, so they show on both sides. In a mirrored video
                    the element's left is the screen's right, so the clip flips. */}
                {liveCompare && (
                    <video
                        ref={beforeVideoRef}
                        className={`booth-video is-visible ${mirrored ? "is-mirrored" : ""}`}
                        style={{
                            objectPosition,
                            clipPath: mirrored
                                ? `inset(0 0 0 ${100 - compare.split}%)`
                                : `inset(0 ${100 - compare.split}% 0 0)`,
                        }}
                        muted
                        playsInline
                        aria-hidden="true"
                    />
                )}

                {/* Accessories, over the video. The live filter applies to them
                    too, as it does to the saved photo. */}
                <canvas
                    ref={accessoriesOverlayRef}
                    className={`booth-faces ${showVideo ? "is-visible" : ""}`}
                    style={{ filter: liveFilterCss }}
                    aria-hidden="true"
                />

                {/* Transparent overlays, same box as the video: face boxes, and
                    facial landmarks on top. Separate canvases so each loop can
                    redraw its own without erasing the other. */}
                <canvas
                    ref={faceOverlayRef}
                    className={`booth-faces ${showOverlays ? "is-visible" : ""}`}
                    aria-hidden="true"
                />
                <canvas
                    ref={landmarkOverlayRef}
                    className={`booth-faces booth-landmarks ${showOverlays ? "is-visible" : ""}`}
                    aria-hidden="true"
                />

                {photo && (
                    <img
                        key={photo.id}
                        className="booth-photo"
                        src={photo.url}
                        alt="Your photo"
                        width={photo.width}
                        height={photo.height}
                        style={{ filter: photoFilterCss }}
                    />
                )}

                {photo && compare.active && (
                    <img
                        className="booth-photo booth-photo--before"
                        src={photo.url}
                        alt=""
                        width={photo.width}
                        height={photo.height}
                        style={{ clipPath: `inset(0 ${100 - compare.split}% 0 0)` }}
                    />
                )}

                {compare.active && <CompareLayer split={compare.split} onSplit={compare.setSplit} />}


                {!photo && status === "starting" && (
                    <StatusCard title="Waking up the camera…">
                        If your browser asks, allow camera access to continue.
                    </StatusCard>
                )}

                {!photo && status === "error" && (
                    <StatusCard tone="error" title="Camera unavailable">
                        {error?.message}
                    </StatusCard>
                )}

                <div className="booth-screen-top">
                    {photo ? (
                        <span className="booth-chip">Preview</span>
                    ) : (
                        showVideo && (
                            <span className="booth-chip booth-chip--live">
                                <span className="booth-live-dot" aria-hidden="true" /> LIVE
                            </span>
                        )
                    )}
                    <div className="booth-screen-actions">
                        {!photo && <FramingToggle value={framingId} onChange={onFraming} compact />}
                        {compareAvailable && (photo || showVideo) && (
                            <button
                                type="button"
                                className={`booth-glass-btn ${compare.active ? "is-active" : ""}`}
                                onClick={compare.toggle}
                                aria-label="Compare before and after"
                                aria-pressed={compare.active}
                                title="Compare before and after"
                            >
                                <CompareIcon size={18} />
                            </button>
                        )}
                        {canFullscreen && (
                            <button
                                type="button"
                                className="booth-glass-btn"
                                onClick={toggleFullscreen}
                                aria-label={isFullscreen ? "Exit full screen" : "Full screen"}
                                aria-pressed={isFullscreen}
                                title={isFullscreen ? "Exit full screen" : "Full screen"}
                            >
                                <FullscreenIcon size={18} />
                            </button>
                        )}
                    </div>
                </div>

                {showOverlays && trackingLabel && (
                    <span className="booth-chip booth-face-count" role="status">
                        {trackingLabel}
                    </span>
                )}

                {series && showVideo && (
                    <div className="booth-series" role="status" aria-live="polite">
                        <span className="booth-series-text">
                            Photo {series.shot} of {series.total}
                        </span>
                        <span className="booth-series-dots" aria-hidden="true">
                            {Array.from({ length: series.total }, (_, i) => (
                                <span
                                    key={i}
                                    className={i < series.shot - 1 ? "is-done" : i === series.shot - 1 ? "is-now" : ""}
                                />
                            ))}
                        </span>
                    </div>
                )}

                {countdown > 0 && (
                    <span key={`countdown-${countdown}`} className="booth-countdown" aria-live="assertive">
                        {countdown}
                    </span>
                )}

                {/* Re-keyed on every capture so the flash animation replays. */}
                {flashKey > 0 && <span key={`flash-${flashKey}`} className="booth-flash" aria-hidden="true" />}
            </div>
        </div>
    );
}
