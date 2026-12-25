// Loads (and trims) the images of the accessories the admins published, once
// each, as soon as the booth config arrives, so picking one shows it at once.
import { useEffect, useState } from "react";
import { loadAccessoryImage } from "../effects/accessories";

/**
 * accessories: [{ id, image_url, … }] from /api/booth/config, or null.
 * Returns a Map of id → loaded image (canvas); ids that failed are missing.
 */
export function useAccessoryImages(accessories) {
    const [images, setImages] = useState(() => new Map());

    useEffect(() => {
        if (!accessories?.length) return undefined;
        let cancelled = false;
        for (const accessory of accessories) {
            loadAccessoryImage(accessory.image_url)
                .then((image) => {
                    if (!cancelled) setImages((current) => new Map(current).set(accessory.id, image));
                })
                .catch(() => {});
        }
        return () => {
            cancelled = true;
        };
    }, [accessories]);

    return images;
}
