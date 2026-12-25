// Left: just the Effects · Filters · Templates icons. Clicking one drops its
// options down beneath; clicking it again (or Escape) puts them away. A tab's
// name pops up on hover, keyboard focus, or briefly on touch.
import { useEffect, useId, useState } from "react";
import { CloseIcon, SparklesIcon, SunIcon, TemplateIcon } from "./icons";

// How long a tab's name stays up after a touch.
const PEEK_MS = 1200;

const TABS = [
    { id: "effects", label: "Effects", Icon: SparklesIcon },
    { id: "filters", label: "Filters", Icon: SunIcon },
    { id: "templates", label: "Templates", Icon: TemplateIcon },
];

export default function SidePanel({ tab, onTab, open, onOpenChange, children }) {
    const baseId = useId();
    const panelId = `${baseId}-panel`;
    // The tab whose name is showing because it was just touched.
    const [peek, setPeek] = useState(null);
    const current = TABS.find((t) => t.id === tab) ?? TABS[0];

    useEffect(() => {
        if (!peek) return undefined;
        const hide = setTimeout(() => setPeek(null), PEEK_MS);
        return () => clearTimeout(hide);
    }, [peek]);

    // Escape puts the options away and returns focus to their icon.
    useEffect(() => {
        if (!open) return undefined;
        function onKey(event) {
            if (event.key !== "Escape") return;
            onOpenChange(false);
            document.getElementById(`${baseId}-${tab}`)?.focus();
        }
        document.addEventListener("keydown", onKey);
        return () => document.removeEventListener("keydown", onKey);
    }, [open, onOpenChange, baseId, tab]);

    function handleClick(id) {
        if (open && id === tab) {
            onOpenChange(false);
        } else {
            onTab(id);
            onOpenChange(true);
        }
    }

    return (
        <aside className={`booth-side ${open ? "is-open" : ""}`} aria-label="Effects, filters and templates">
            <div className="booth-tabs">
                {TABS.map(({ id, label, Icon }) => {
                    const showing = open && tab === id;
                    return (
                        <button
                            key={id}
                            id={`${baseId}-${id}`}
                            type="button"
                            aria-expanded={showing}
                            aria-controls={showing ? panelId : undefined}
                            aria-label={label}
                            className={`booth-tab ${showing ? "is-active" : ""} ${peek === id ? "is-peeking" : ""}`}
                            onClick={() => handleClick(id)}
                            onPointerDown={(event) => {
                                if (event.pointerType !== "mouse") setPeek(id);
                            }}
                        >
                            <Icon size={20} />
                            <span className="booth-tab-tip" aria-hidden="true">
                                {label}
                            </span>
                        </button>
                    );
                })}
            </div>

            {open && (
                <div id={panelId} className="booth-side-body" role="region" aria-label={current.label}>
                    <div className="booth-side-head">
                        <h2>{current.label}</h2>
                        <button
                            type="button"
                            className="booth-icon-btn"
                            onClick={() => onOpenChange(false)}
                            aria-label={`Close ${current.label}`}
                            title="Close"
                        >
                            <CloseIcon size={18} />
                        </button>
                    </div>
                    {children}
                </div>
            )}
        </aside>
    );
}
