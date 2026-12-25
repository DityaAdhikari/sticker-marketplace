// Talking to Flask. Requests are same-origin: Flask serves the built booth,
// and in `npm run dev` Vite proxies /api and /static to Flask (vite.config.js),
// so the login session cookie comes along either way.

// Flask pages and the print studio. During `npm run dev` they run elsewhere.
export const STORE_URL = import.meta.env.DEV ? "http://localhost:5000/" : "/";
export const LOGIN_URL = import.meta.env.DEV ? "http://localhost:5000/login" : "/login";
export const STUDIO_URL = import.meta.env.DEV ? "http://localhost:5173/studio/" : "/studio/";

// Flask's studio API refuses changes without this header (CSRF guard, see studio_api.py).
const CLIENT_HEADER = { "X-StickerNest-Client": "studio" };

// Booth photos sent to the studio are filed here in the user's library.
const LIBRARY_FOLDER = "Photo Booth";

export class ApiError extends Error {
    constructor(message, status) {
        super(message);
        this.status = status;
    }
}

async function request(path, { method = "GET", body, json } = {}) {
    const headers = { ...CLIENT_HEADER };
    if (json !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(json);
    }
    const response = await fetch(path, { method, body, headers, credentials: "same-origin" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new ApiError(data.error || `Request failed (${response.status})`, response.status);
    }
    return data;
}

export function getCurrentUser() {
    return request("/api/me").then((data) => data.user ?? null);
}

// What admins set under Admin › Effects Studio (booth.py, effects_admin.py):
// { accessories: [{ id, name, image_url, category, anchor, scale, offset_x, offset_y }],
//   filters: [enabled filter ids], templates: [enabled template ids] }
export function getBoothConfig() {
    return request("/api/booth/config");
}

async function boothFolderId() {
    const library = await request("/api/studio/library");
    const existing = library.folders.find((folder) => folder.name === LIBRARY_FOLDER);
    if (existing) return existing.id;
    const created = await request("/api/studio/library/folders", {
        method: "POST",
        json: { name: LIBRARY_FOLDER },
    });
    return created.folder.id;
}

/**
 * Uploads files ([{ blob, filename }]) to the user's studio library, in the
 * "Photo Booth" folder, one per request to stay under the upload limit.
 * Returns the new library image ids, in order.
 */
export async function uploadToLibrary(files, onProgress) {
    const folderId = await boothFolderId();
    const ids = [];
    for (const [index, file] of files.entries()) {
        const form = new FormData();
        form.append("files", file.blob, file.filename);
        form.append("folder_id", folderId);
        const result = await request("/api/studio/library/images", { method: "POST", body: form });
        if (!result.images?.length) throw new ApiError(`Couldn't upload ${file.filename}.`, 400);
        ids.push(result.images[0].id);
        onProgress?.(index + 1, files.length);
    }
    return ids;
}

// The studio places these library images on a new sheet (frontend/src/App.jsx).
// captions, one entry per image (or null), are template caption lines the
// studio adds over each card as editable text: { "<image id>": [line, …] }.
export function studioUrlFor(imageIds, captions = []) {
    const params = new URLSearchParams({ library_images: imageIds.join(",") });
    const byImage = {};
    imageIds.forEach((id, index) => {
        if (captions[index]?.length) byImage[id] = captions[index];
    });
    if (Object.keys(byImage).length) params.set("captions", JSON.stringify(byImage));
    return `${STUDIO_URL}?${params}`;
}
