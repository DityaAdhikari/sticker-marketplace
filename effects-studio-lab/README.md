# Effects Booth

StickerNest's webcam photo booth: start the camera, snap a photo, retake or
download it. A React + Vite app that Flask serves at `/booth/` (see `../booth.py`).

## Structure

- `src/booth/useCamera.js`: webcam stream, permissions, errors and cleanup
- `src/booth/capture.js`: grabs a video frame as a JPEG
- `src/booth/framing.js`: Portrait / Landscape crop of the camera image
- `src/booth/PhotoBooth.jsx`: the page; `BoothStage.jsx` and `BoothControls.jsx` are its parts
- `src/booth/faces/`: MediaPipe face tracking on the live preview, separate from the camera code
  - `useFaceTracking.js`: runs both models and draws their overlays
  - `useVisionTask.js`: loads a model once and runs it on new video frames
  - `createFaceDetector.js`, `createFaceLandmarker.js`: model setup (GPU first, CPU fallback)
  - `drawFaceBoxes.js`, `drawFaceLandmarks.js`, `overlay.js`: overlay drawing
  - Experimental "Hide covered landmarks" switch (off by default):
    `useFaceSegmentation.js` + `segmenterWorker.js` (MediaPipe Image Segmenter in a Web Worker)
    and `landmarkVisibility.js` (which landmarks sit on visible face skin)
  - `models/`: bundled model files, so no CDN is needed
- `src/effects/filters.js`: colour filters (CSS filter strings) for the preview and photo

## Scripts

```bash
npm install
npm run dev      # dev server on http://localhost:5174/booth/
npm run build    # build to dist/, which Flask serves at /booth/
npm run lint     # ESLint
```
