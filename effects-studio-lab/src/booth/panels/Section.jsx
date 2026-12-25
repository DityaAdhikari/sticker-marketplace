// A collapsible group inside the left panel ("Decorations ⌃", "Adjust").
import { useId, useState } from "react";
import { ChevronIcon } from "../icons";

export default function Section({ title, icon, action, children, defaultOpen = true }) {
    const [open, setOpen] = useState(defaultOpen);
    const bodyId = useId();

    return (
        <section className="booth-section">
            <div className="booth-section-head">
                <button
                    type="button"
                    className={`booth-section-toggle ${open ? "is-open" : ""}`}
                    aria-expanded={open}
                    aria-controls={bodyId}
                    onClick={() => setOpen(!open)}
                >
                    {icon}
                    <span>{title}</span>
                    <ChevronIcon size={15} />
                </button>
                {action}
            </div>
            {open && (
                <div id={bodyId} className="booth-section-body">
                    {children}
                </div>
            )}
        </section>
    );
}
