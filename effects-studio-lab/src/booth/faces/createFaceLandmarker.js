// Creates a MediaPipe Tasks Vision Face Landmarker: 478 3-D points on one
// face (eyes, irises, eyebrows, nose, lips, face outline …), tracked from
// frame to frame in VIDEO mode.
//
// The .task bundle (face_landmarker, float16) holds its own face detector
// plus the landmark model, so it works on its own.
import { FaceLandmarker } from "@mediapipe/tasks-vision";
import modelAssetPath from "./models/face_landmarker.task?url";
import { createWithFallback } from "./visionFileset";

const OPTIONS = {
    runningMode: "VIDEO",
    baseOptions: { modelAssetPath },
    numFaces: 1,
    // MediaPipe defaults.
    minFaceDetectionConfidence: 0.5,
    minFacePresenceConfidence: 0.5,
    minTrackingConfidence: 0.5,
    // Not needed; leaving it off keeps each frame cheaper.
    outputFaceBlendshapes: false,
    // The head's rotation (pitch, yaw, roll) as a 4×4 matrix per face, used to
    // turn accessories with the head in 3-D (effects/accessories.js).
    outputFacialTransformationMatrixes: true,
};

/**
 * Resolves to a ready FaceLandmarker. The caller owns it and must call
 * close() on it when finished.
 */
export function createFaceLandmarker() {
    return createWithFallback(FaceLandmarker, OPTIONS);
}
