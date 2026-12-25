import { useEffect, useEffectEvent, useRef, useState } from "react";
import { useCamera } from "./useCamera";
import { captureVideoFrame, canvasToBlob, photoFilename } from "./capture";
import { DEFAULT_LOOK, FILTERS, isOriginal, lookToCss } from "../effects/filters";
import { analyzeImage, blendAuto, roundAuto } from "../effects/tone";
import { bakePhoto, downloadBlob, loadImage, measurePhoto, sampleImageData, snapshotVideo } from "./photoRender";
import { composeTemplateBlob, DEFAULT_CARD_STYLE, defaultShots, getTemplate, groupPhotos, TEMPLATES } from "./templates";
import { getBoothConfig, getCurrentUser, studioUrlFor, uploadToLibrary, STORE_URL } from "./api";
import BoothStage from "./BoothStage";
import BoothControls from "./BoothControls";
import PhotosPanel from "./PhotosPanel";
import SidePanel from "./SidePanel";
import EffectsTab from "./panels/EffectsTab";
import FiltersTab from "./panels/FiltersTab";
import TemplatesTab from "./panels/TemplatesTab";
import { computeCrop, cropToObjectPosition, DEFAULT_FRAMING, FRAMINGS } from "./framing";
import { BackIcon, ImageIcon } from "./icons";
import { useFaceTracking } from "./faces/useFaceTracking";
import { useAccessoryImages } from "./useAccessoryImages";
import "./PhotoBooth.css";

// Timer button cycles through these (seconds; 0 = off).
const TIMER_STEPS = [0, 3, 10];
// Oldest photos are dropped (and their memory freed) past this many.
const MAX_PHOTOS = 24;
// Photos added from the device: same types and limit as the studio upload.
const UPLOAD_TYPES = ["image/png", "image/jpeg", "image/webp"];
const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
// How often the filter thumbnails refresh from the live camera.
const THUMBNAIL_MS = 1500;
// Live Auto-enhance re-measures the camera this often, easing towards each
// new reading so lighting changes are followed without flicker.
const LIVE_AUTO_MS = 700;
const LIVE_AUTO_EASE = 0.35;
// In a series of several photos each shot gets a countdown, this long when
// the timer is off, so there's time to change pose.
const SERIES_SECONDS = 3;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function PhotoBooth() {
    const { videoRef, status, error, start, stop, switchCamera, cameraCount, videoSize, mirrored } =
        useCamera();

    // Session photos, newest first:
    // { id, url, filename, width, height, look, source: "camera" | "upload" }.
    // url holds the raw pixels; the look (filter + adjust) is applied on top.
    const [photos, setPhotos] = useState([]);
    // The photo shown on the stage for review, or null for the live camera.
    const [viewId, setViewId] = useState(null);
    // Ticked photos, in the order they were ticked (that's the template order).
    const [selectedIds, setSelectedIds] = useState([]);
    // The look used by the live preview and given to each new shot.
    const [liveLook, setLiveLook] = useState(DEFAULT_LOOK);
    const [tab, setTab] = useState("filters");
    // The left icons' drop-down (Effects / Filters / Templates options).
    const [toolsOpen, setToolsOpen] = useState(false);
    const [templateId, setTemplateId] = useState("single");
    // How many photos one press of the shutter takes (a series).
    const [shots, setShots] = useState(1);
    // The series being taken: { shot, total }, or null.
    const [series, setSeries] = useState(null);
    // Card colour and caption text colour for the multi-photo templates.
    const [cardStyle, setCardStyle] = useState(DEFAULT_CARD_STYLE);
    const [framingId, setFramingId] = useState(DEFAULT_FRAMING);
    // Face boxes and landmark dots: a debugging aid, off by default now that
    // accessories show the tracking.
    const [showGuides, setShowGuides] = useState(false);
    // Accessories being worn, in the order they were picked (later on top).
    const [wornIds, setWornIds] = useState([]);
    // For comparing tracking modes: 3-D head orientation (vs flat, tilt only)
    // and per-frame interpolation (vs drawing only when a result arrives).
    const [orientation3d, setOrientation3d] = useState(true);
    const [interpolate, setInterpolate] = useState(true);
    const [occlusionAware, setOcclusionAware] = useState(false);
    const [timer, setTimer] = useState(0);
    const [countdown, setCountdown] = useState(0);
    const [capturing, setCapturing] = useState(false);
    const [flashKey, setFlashKey] = useState(0);
    const [thumbnail, setThumbnail] = useState(null);
    // undefined while checking, null when logged out.
    const [user, setUser] = useState(undefined);
    // Admin settings; null while loading. If they can't be loaded the booth
    // still offers every built-in filter and template.
    const [config, setConfig] = useState(null);
    const [configError, setConfigError] = useState(null);
    const [sending, setSending] = useState(null);
    const [downloading, setDownloading] = useState(false);
    // Id of the photo Auto-enhance is measuring, while it does.
    const [enhancingId, setEnhancingId] = useState(null);
    const [notice, setNotice] = useState(null);
    // The Your Photos panel, opened from the top bar. A notice (an error or
    // a message about the photos) shows there, so it opens the panel too.
    const [photosOpen, setPhotosOpen] = useState(false);
    const capturingRef = useRef(false);
    // The running series' cancel token: { cancelled }.
    const seriesRef = useRef(null);
    // Latest photo list, for releasing object URLs when the booth unmounts.
    const photosRef = useRef(photos);

    const showPhotos = photosOpen || Boolean(notice);
    function closePhotos() {
        setPhotosOpen(false);
        setNotice(null);
    }

    const viewPhoto = photos.find((photo) => photo.id === viewId) ?? null;
    const selectedPhotos = selectedIds.map((id) => photos.find((photo) => photo.id === id)).filter(Boolean);
    const filterOptions = config ? FILTERS.filter((f) => config.filters.includes(f.id)) : FILTERS;
    const templateOptions = config ? TEMPLATES.filter((t) => config.templates.includes(t.id)) : TEMPLATES;
    // A template an admin has since hidden falls back to Single.
    const template = templateOptions.some((t) => t.id === templateId) ? getTemplate(templateId) : getTemplate("single");
    const live = status === "live";
    const working = Boolean(sending) || downloading;
    // The Filters tab edits the reviewed photo's look, or the live one.
    const look = viewPhoto ? viewPhoto.look : liveLook;

    // The crop decides both the preview's shape and the photo's pixels.
    const crop = videoSize ? computeCrop(videoSize.width, videoSize.height, framingId) : null;
    const frameRatio = viewPhoto
        ? viewPhoto.width / viewPhoto.height
        : crop
          ? crop.sw / crop.sh
          : FRAMINGS[framingId].placeholderRatio;
    const objectPosition = crop ? cropToObjectPosition(crop, videoSize.width, videoSize.height) : undefined;

    // Face detection + landmarks run on the live preview only, while the guides
    // are shown: not while reviewing a photo, and paused for the instant of a
    // capture (Chrome encodes canvas.toBlob() in idle time, which the model
    // loops would otherwise delay by ~1 s).
    const accessoryImages = useAccessoryImages(config?.accessories);
    const worn = wornIds
        .map((id) => config?.accessories.find((accessory) => accessory.id === id))
        .filter(Boolean)
        .map((accessory) => ({ ...accessory, image: accessoryImages.get(accessory.id) ?? null }));

    const faces = useFaceTracking({
        videoRef,
        enabled: live && !viewPhoto && !capturing,
        guides: showGuides,
        accessories: worn,
        orientation3d,
        interpolate,
        crop,
        mirrored,
        occlusionAware,
    });

    // A series runs across many renders; each shot reads the latest look,
    // crop and accessories from here rather than from the first render.
    const latestRef = useRef(null);
    useEffect(() => {
        latestRef.current = { liveLook, crop, mirrored, faces };
    });

    useEffect(() => {
        photosRef.current = photos;
    }, [photos]);

    useEffect(() => {
        return () => {
            photosRef.current.forEach((photo) => URL.revokeObjectURL(photo.url));
            if (seriesRef.current) seriesRef.current.cancelled = true;
        };
    }, []);

    useEffect(() => {
        getCurrentUser()
            .then(setUser)
            .catch(() => setUser(null));
        getBoothConfig()
            .then(setConfig)
            .catch((err) => setConfigError(err.message));
    }, []);

    // Filter thumbnails show a small, regularly refreshed still of the camera.
    const takeThumbnail = useEffectEvent(() => {
        setThumbnail(snapshotVideo(videoRef.current, { crop: crop ?? undefined, mirror: mirrored }));
    });
    const thumbnailsLive = live && !viewPhoto && toolsOpen && tab === "filters";
    useEffect(() => {
        if (!thumbnailsLive) return undefined;
        const first = setTimeout(takeThumbnail, 300);
        const every = setInterval(takeThumbnail, THUMBNAIL_MS);
        return () => {
            clearTimeout(first);
            clearInterval(every);
        };
    }, [thumbnailsLive, framingId]);

    // Live Auto-enhance: a small sample of the raw camera frame (same crop
    // as the photo), measured regularly while it's on.
    function sampleLive() {
        return sampleImageData(videoRef.current, crop ? { sx: crop.sx, sy: crop.sy, sw: crop.sw, sh: crop.sh } : {});
    }
    const measureLive = useEffectEvent(() => {
        const pixels = sampleLive();
        if (!pixels) return;
        const reading = analyzeImage(pixels);
        setLiveLook((current) =>
            current.auto ? { ...current, auto: roundAuto(blendAuto(current.auto, reading, LIVE_AUTO_EASE)) } : current,
        );
    });
    const liveAutoOn = Boolean(liveLook.auto) && live && !viewPhoto;
    useEffect(() => {
        if (!liveAutoOn) return undefined;
        const every = setInterval(measureLive, LIVE_AUTO_MS);
        return () => clearInterval(every);
    }, [liveAutoOn]);

    // One click: measure the photo on screen (or the camera) and correct its
    // exposure, white balance, contrast and colour. Clicking again turns it off.
    async function handleAutoEnhance() {
        if (look.auto) {
            updateLook({ ...look, auto: null });
            return;
        }
        if (!viewPhoto) {
            const pixels = sampleLive();
            if (pixels) setLiveLook((current) => ({ ...current, auto: roundAuto(analyzeImage(pixels)) }));
            return;
        }
        const { id, url } = viewPhoto;
        setEnhancingId(id);
        try {
            const auto = roundAuto(await measurePhoto(url));
            setPhotos((current) =>
                current.map((photo) => (photo.id === id ? { ...photo, look: { ...photo.look, auto } } : photo)),
            );
        } catch (err) {
            setNotice({ tone: "error", text: err.message });
        } finally {
            setEnhancingId(null);
        }
    }

    function addPhotos(added) {
        setPhotos((current) => {
            const next = [...added, ...current];
            const dropped = next.slice(MAX_PHOTOS);
            dropped.forEach((old) => URL.revokeObjectURL(old.url));
            if (dropped.length) {
                const droppedIds = new Set(dropped.map((photo) => photo.id));
                setSelectedIds((ids) => ids.filter((id) => !droppedIds.has(id)));
            }
            return next.slice(0, MAX_PHOTOS);
        });
    }

    function updateLook(nextLook) {
        if (viewPhoto) {
            setPhotos((current) =>
                current.map((photo) => (photo.id === viewPhoto.id ? { ...photo, look: nextLook } : photo)),
            );
        } else {
            setLiveLook(nextLook);
        }
    }

    // Takes one photo of the live camera and returns it (null if it failed).
    async function captureNow() {
        if (capturingRef.current) return null;
        capturingRef.current = true;
        setCapturing(true);
        setNotice(null);
        const { liveLook, crop, mirrored, faces } = latestRef.current;

        try {
            // The raw frame is saved; the live look rides along and stays editable.
            // Accessories are drawn onto the frame where they are on screen now.
            const canvas = captureVideoFrame(videoRef.current, {
                mirror: mirrored,
                crop: crop ?? undefined,
                process: (context, frame) => faces.drawAccessoriesOnto(context, { width: frame.width }),
            });
            const blob = await canvasToBlob(canvas);
            const photo = {
                id: crypto.randomUUID(),
                url: URL.createObjectURL(blob),
                filename: photoFilename(),
                width: canvas.width,
                height: canvas.height,
                look: liveLook,
                source: "camera",
            };
            setFlashKey((key) => key + 1);
            addPhotos([photo]);
            return photo;
        } catch (err) {
            setNotice({ tone: "error", text: err.message });
            return null;
        } finally {
            capturingRef.current = false;
            setCapturing(false);
        }
    }

    // Counts down on the screen, a second at a time. False if cancelled.
    async function countDown(seconds, token) {
        for (let n = seconds; n > 0; n--) {
            if (token.cancelled) return false;
            setCountdown(n);
            await sleep(1000);
        }
        setCountdown(0);
        return !token.cancelled;
    }

    function cancelSeries() {
        if (seriesRef.current) seriesRef.current.cancelled = true;
        setCountdown(0);
    }

    // One press of the shutter: the chosen number of photos in a row, each
    // after a countdown. A single photo opens for review; a series is
    // selected in the order taken (the template's order) and shown in
    // Your Photos, ready to download or add to Studio.
    async function handleCapture() {
        if (seriesRef.current) return;
        const token = { cancelled: false };
        seriesRef.current = token;
        const total = shots;
        const taken = [];
        try {
            for (let i = 0; i < total; i++) {
                if (total > 1) setSeries({ shot: i + 1, total });
                if (!(await countDown(total > 1 ? timer || SERIES_SECONDS : timer, token))) break;
                const photo = await captureNow();
                if (!photo) break;
                taken.push(photo);
            }
        } finally {
            seriesRef.current = null;
            setCountdown(0);
            setSeries(null);
        }
        if (!taken.length) return;
        if (total === 1 && template.id === "single") {
            setViewId(taken[0].id);
            return;
        }
        setSelectedIds(taken.map((photo) => photo.id));
        setViewId(null);
        setPhotosOpen(true);
    }

    function chooseTemplate(id) {
        setTemplateId(id);
        setShots(defaultShots(getTemplate(id)));
    }


    function handleToggleTimer() {
        setTimer((current) => TIMER_STEPS[(TIMER_STEPS.indexOf(current) + 1) % TIMER_STEPS.length]);
    }

    async function handleUpload(files) {
        const valid = files.filter((file) => UPLOAD_TYPES.includes(file.type) && file.size <= MAX_UPLOAD_BYTES);
        const added = [];
        for (const [index, file] of valid.entries()) {
            const url = URL.createObjectURL(file);
            try {
                const image = await loadImage(url);
                added.push({
                    id: crypto.randomUUID(),
                    url,
                    filename: photoFilename().replace(".jpg", `-upload-${index + 1}.jpg`),
                    width: image.naturalWidth,
                    height: image.naturalHeight,
                    look: DEFAULT_LOOK,
                    source: "upload",
                });
            } catch {
                URL.revokeObjectURL(url);
            }
        }
        if (added.length) {
            addPhotos(added.reverse());
            setViewId(added[0].id);
        }
        const skipped = files.length - added.length;
        setNotice(skipped ? { tone: "error", text: `${skipped} file(s) skipped. Use PNG, JPG or WebP up to 15 MB.` } : null);
    }

    function removePhoto(photo) {
        setPhotos((current) => current.filter((p) => p.id !== photo.id));
        setSelectedIds((ids) => ids.filter((id) => id !== photo.id));
        URL.revokeObjectURL(photo.url);
    }

    function handleRetake() {
        // Discard the photo under review and go straight back to the camera.
        removePhoto(viewPhoto);
        handleBackToCamera();
    }

    function handleBackToCamera() {
        setViewId(null);
        setNotice(null);
        // If the camera was turned off while reviewing, bring it back.
        if (status !== "live") start();
    }

    function handleSwitch() {
        cancelSeries();
        switchCamera();
    }

    function handleStop() {
        cancelSeries();
        stop();
    }

    function toggleSelect(id) {
        setSelectedIds((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
    }

    function handleClearAll() {
        const count = photos.length;
        if (!window.confirm(`Clear all ${count} photo${count === 1 ? "" : "s"}? They aren't saved anywhere yet.`)) return;
        photos.forEach((photo) => URL.revokeObjectURL(photo.url));
        setPhotos([]);
        setSelectedIds([]);
        setViewId(null);
        setNotice(null);
    }

    // What the selected photos turn into: one file each for Single, otherwise
    // one template card per group of photos. [{ blob, filename, captions? }]
    // For the studio (forStudio) cards leave their caption off the picture
    // and carry it as captions, so the studio can add it as editable text.
    async function buildFiles({ forStudio = false } = {}) {
        if (template.id === "single") {
            return Promise.all(
                selectedPhotos.map(async (photo) => ({ blob: await bakePhoto(photo), filename: photo.filename })),
            );
        }
        const groups = groupPhotos(template, selectedPhotos);
        const stamp = photoFilename().replace("stickernest-booth-", "").replace(".jpg", "");
        return Promise.all(
            groups.map(async (group, index) => ({
                ...(await composeTemplateBlob(template, group, cardStyle, { bakeCaption: !forStudio })),
                filename: `stickernest-${template.id}-${stamp}${groups.length > 1 ? `-${index + 1}` : ""}.jpg`,
            })),
        );
    }

    async function handleDownloadSelected() {
        setDownloading(true);
        setNotice(null);
        try {
            const files = await buildFiles();
            files.forEach((file, index) => setTimeout(() => downloadBlob(file.blob, file.filename), index * 250));
        } catch (err) {
            setNotice({ tone: "error", text: err.message });
        } finally {
            setDownloading(false);
        }
    }

    async function handleDownloadPhoto() {
        try {
            downloadBlob(await bakePhoto(viewPhoto), viewPhoto.filename);
        } catch (err) {
            setNotice({ tone: "error", text: err.message });
        }
    }

    // Upload the selection to the user's studio library ("Photo Booth" folder),
    // then open the studio with those images placed on a sheet.
    async function handleSendToStudio() {
        setNotice(null);
        setSending({ done: 0, total: 0 });
        try {
            const files = await buildFiles({ forStudio: true });
            setSending({ done: 0, total: files.length });
            const ids = await uploadToLibrary(files, (done, total) => setSending({ done, total }));
            window.location.href = studioUrlFor(ids, files.map((file) => file.captions ?? null));
        } catch (err) {
            if (err.status === 401) {
                setUser(null);
                setNotice({ tone: "error", text: "Your session has ended. Download your photos, then log in to use Studio." });
            } else {
                setNotice({ tone: "error", text: err.message });
            }
            setSending(null);
        }
    }

    return (
        <div className="booth">
            <header className="booth-topbar">
                <a className="booth-back" href={STORE_URL}>
                    <BackIcon size={20} /> Back
                </a>

                <h1 className="booth-visually-hidden">StickerNest Effects Studio</h1>

                <button
                    type="button"
                    className={`booth-back booth-photos-toggle ${showPhotos ? "is-open" : ""}`}
                    aria-expanded={showPhotos}
                    aria-controls="booth-photos-panel"
                    onClick={() => (showPhotos ? closePhotos() : setPhotosOpen(true))}
                >
                    <ImageIcon size={20} /> Your Photos
                    {photos.length > 0 && (
                        // Re-keyed so the badge pops when a photo is added
                        <span key={photos.length} className="booth-count booth-count--pop">
                            {photos.length}
                        </span>
                    )}
                </button>
            </header>

            {/* is-tall: portrait views are centred on the screen (see CSS) */}
            <div className={`booth-body ${showPhotos ? "" : "is-photos-closed"} ${frameRatio < 1 ? "is-tall" : ""}`}>
                <SidePanel tab={tab} onTab={setTab} open={toolsOpen} onOpenChange={setToolsOpen}>
                    {tab === "effects" && (
                        <EffectsTab
                            effects={config ? config.accessories : null}
                            effectsError={configError}
                            wornIds={wornIds}
                            loadedIds={accessoryImages}
                            onToggle={(id) =>
                                setWornIds((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]))
                            }
                            onClear={() => setWornIds([])}
                            cameraLive={live && !viewPhoto}
                            showGuides={showGuides}
                            onShowGuides={setShowGuides}
                            occlusionAware={occlusionAware}
                            onOcclusionAware={setOcclusionAware}
                            orientation3d={orientation3d}
                            onOrientation3d={setOrientation3d}
                            interpolate={interpolate}
                            onInterpolate={setInterpolate}
                        />
                    )}
                    {tab === "filters" && (
                        <FiltersTab
                            filters={filterOptions}
                            look={look}
                            onChange={updateLook}
                            onAutoEnhance={handleAutoEnhance}
                            autoBusy={Boolean(viewPhoto) && enhancingId === viewPhoto.id}
                            autoAvailable={Boolean(viewPhoto) || live}
                            thumbnail={viewPhoto ? viewPhoto.url : live ? thumbnail : null}
                            target={viewPhoto ? "photo" : "live"}
                        />
                    )}
                    {tab === "templates" && (
                        <TemplatesTab
                            templates={templateOptions}
                            template={template}
                            onChange={chooseTemplate}
                            shots={shots}
                            onShots={setShots}
                            selectedPhotos={selectedPhotos}
                            cardStyle={cardStyle}
                            onCardStyle={setCardStyle}
                        />
                    )}
                </SidePanel>

                <main className="booth-center">
                    <BoothStage
                        videoRef={videoRef}
                        status={status}
                        error={error}
                        photo={viewPhoto}
                        liveFilterCss={lookToCss(liveLook)}
                        photoFilterCss={viewPhoto ? lookToCss(viewPhoto.look) : undefined}
                        compareAvailable={!isOriginal(look)}
                        mirrored={mirrored}
                        frameRatio={frameRatio}
                        objectPosition={objectPosition}
                        framingId={framingId}
                        onFraming={setFramingId}
                        showGuides={showGuides}
                        accessoriesOverlayRef={faces.accessoriesCanvasRef}
                        faceOverlayRef={faces.boxesCanvasRef}
                        faceStatus={faces.detectionStatus}
                        faceCount={faces.faceCount}
                        landmarkOverlayRef={faces.landmarksCanvasRef}
                        landmarkStatus={faces.landmarksStatus}
                        occlusionStatus={faces.occlusionStatus}
                        countdown={countdown}
                        flashKey={flashKey}
                        series={series}
                    />

                    <BoothControls
                        status={status}
                        photo={viewPhoto}
                        busy={capturing || countdown > 0 || Boolean(series)}
                        seriesActive={Boolean(series) || countdown > 0}
                        onCancelSeries={cancelSeries}
                        shots={shots}
                        onShots={setShots}
                        timer={timer}
                        canSwitch={cameraCount > 1}
                        onStart={() => start()}
                        onCapture={handleCapture}
                        onSwitch={handleSwitch}
                        onToggleTimer={handleToggleTimer}
                        onUpload={handleUpload}
                        onRetake={handleRetake}
                        onDownloadPhoto={handleDownloadPhoto}
                        onBackToCamera={handleBackToCamera}
                    />

                    {live && (
                        <div className="booth-camera-off">
                            <button type="button" className="booth-link-btn" onClick={handleStop}>
                                Turn camera off
                            </button>
                        </div>
                    )}
                </main>

                {showPhotos && (
                    <PhotosPanel
                        id="booth-photos-panel"
                        onClose={closePhotos}
                        photos={photos}
                        viewId={viewId}
                        selectedIds={selectedIds}
                        template={template}
                        user={user}
                        sending={sending?.total ? sending : null}
                        working={working}
                        notice={notice}
                        onView={setViewId}
                        onToggleSelect={toggleSelect}
                        onSelectAll={() => setSelectedIds(photos.map((photo) => photo.id))}
                        onClearSelection={() => setSelectedIds([])}
                        onClearAll={handleClearAll}
                        onDownload={handleDownloadSelected}
                        onSendToStudio={handleSendToStudio}
                    />
                )}
            </div>
        </div>
    );
}

export default PhotoBooth;
