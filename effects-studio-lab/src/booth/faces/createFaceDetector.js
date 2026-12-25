// Creates a MediaPipe Tasks Vision face detector (BlazeFace short range).
// Finds every face in the frame; used for the face count and boxes.
import { FaceDetector } from "@mediapipe/tasks-vision";
import modelAssetPath from "./models/blaze_face_short_range.tflite?url";
import { createWithFallback } from "./visionFileset";

const OPTIONS = {
    runningMode: "VIDEO",
    baseOptions: { modelAssetPath },
    // MediaPipe defaults; tuned for faces within about 2 m of a webcam.
    minDetectionConfidence: 0.5,
    minSuppressionThreshold: 0.3,
};

/**
 * Resolves to a ready FaceDetector. The caller owns it and must call close()
 * on it when finished.
 */
export function createFaceDetector() {
    return createWithFallback(FaceDetector, OPTIONS);
}
