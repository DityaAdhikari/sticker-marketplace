// Small line icons used around the booth. All decorative (aria-hidden);
// the buttons that hold them carry their own labels.

function Icon({ size = 20, children }) {
    return (
        <svg
            viewBox="0 0 24 24"
            width={size}
            height={size}
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
        >
            {children}
        </svg>
    );
}

export function CameraIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M4 8.5A2.5 2.5 0 0 1 6.5 6h1.6l1.3-1.8a1.5 1.5 0 0 1 1.2-.7h2.8a1.5 1.5 0 0 1 1.2.7L15.9 6h1.6A2.5 2.5 0 0 1 20 8.5v8a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 16.5z" />
            <circle cx="12" cy="12.4" r="3.4" />
        </Icon>
    );
}

export function SwitchIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
            <path d="M4 4v4h4" />
            <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
            <path d="M20 20v-4h-4" />
        </Icon>
    );
}

export function TimerIcon({ size }) {
    return (
        <Icon size={size}>
            <circle cx="12" cy="13.5" r="7" />
            <path d="M12 10v3.5l2 1.5" />
            <path d="M10 3h4" />
        </Icon>
    );
}

export function BackIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M19 12H5" />
            <path d="M11 6l-6 6 6 6" />
        </Icon>
    );
}

export function ImageIcon({ size }) {
    return (
        <Icon size={size}>
            <rect x="4" y="4" width="16" height="16" rx="2.5" />
            <circle cx="9.5" cy="9.5" r="1.5" />
            <path d="M20 15.5l-4.5-4.5L6 20" />
        </Icon>
    );
}

export function PortraitIcon({ size }) {
    return (
        <Icon size={size}>
            <rect x="7" y="3.5" width="10" height="17" rx="2" />
        </Icon>
    );
}

export function LandscapeIcon({ size }) {
    return (
        <Icon size={size}>
            <rect x="3.5" y="7" width="17" height="10" rx="2" />
        </Icon>
    );
}

export function SparklesIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M10 4l1.6 4.4L16 10l-4.4 1.6L10 16l-1.6-4.4L4 10l4.4-1.6z" />
            <path d="M18 14l.8 2.2L21 17l-2.2.8L18 20l-.8-2.2L15 17l2.2-.8z" />
            <path d="M17.5 3.5l.5 1.5 1.5.5-1.5.5-.5 1.5-.5-1.5-1.5-.5 1.5-.5z" />
        </Icon>
    );
}

export function SunIcon({ size }) {
    return (
        <Icon size={size}>
            <circle cx="12" cy="12" r="3.6" />
            <path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4" />
        </Icon>
    );
}

export function TemplateIcon({ size }) {
    return (
        <Icon size={size}>
            <rect x="4" y="4" width="16" height="16" rx="2" />
            <path d="M12 4v16M4 12h16" />
        </Icon>
    );
}

export function FullscreenIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M4 9V5.5A1.5 1.5 0 0 1 5.5 4H9M15 4h3.5A1.5 1.5 0 0 1 20 5.5V9M20 15v3.5a1.5 1.5 0 0 1-1.5 1.5H15M9 20H5.5A1.5 1.5 0 0 1 4 18.5V15" />
        </Icon>
    );
}

export function TrashIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M5 7h14M10 7V5h4v2M7 7l.8 12h8.4L17 7M10.5 10.5v5M13.5 10.5v5" />
        </Icon>
    );
}

export function CheckIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M5 12.5l4.5 4.5L19 7.5" />
        </Icon>
    );
}

export function DownloadIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14" />
        </Icon>
    );
}

export function StudioIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M4 20l4.5-1L19 8.5a2.1 2.1 0 0 0-3-3L5.5 16z" />
            <path d="M14.5 7l2.5 2.5" />
        </Icon>
    );
}

export function ChevronIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M6 15l6-6 6 6" />
        </Icon>
    );
}

// Before / after: a frame split down the middle.
export function CompareIcon({ size }) {
    return (
        <Icon size={size}>
            <rect x="3.5" y="5" width="17" height="14" rx="2" />
            <path d="M12 3v18" />
            <path d="M12 5h6.5a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H12z" fill="currentColor" stroke="none" opacity="0.35" />
        </Icon>
    );
}

// A magic wand, for Auto-enhance.
export function WandIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M4 20L15 9" />
            <path d="M13.5 7.5l3 3" />
            <path d="M18 3v3M16.5 4.5h3M20 10v2M19 11h2M10 3v2M9 4h2" />
        </Icon>
    );
}

export function CloseIcon({ size }) {
    return (
        <Icon size={size}>
            <path d="M6 6l12 12M18 6L6 18" />
        </Icon>
    );
}
