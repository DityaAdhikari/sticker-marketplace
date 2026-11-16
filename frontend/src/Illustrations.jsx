// Small decorative drawings for the studio, in the shop's warm palette.
// All are aria-hidden: they carry no information.

const INK = '#493326'
const CREAM = '#FFFBF6'
const TERRACOTTA = '#C98F70'
const BLUSH = '#E8B4A0'

// Three little dashes, like a "pop" mark beside a drawing
export function Pop({ className = '', flip = false }) {
  return (
    <svg
      className={`pop-mark ${className}`}
      width="24"
      height="24"
      viewBox="0 0 24 24"
      aria-hidden="true"
      style={flip ? { transform: 'scaleX(-1)' } : undefined}
    >
      <path d="M4 4l5 5M3 13h7M5 21l5-4" stroke={TERRACOTTA} strokeWidth="2.2" strokeLinecap="round" fill="none" />
    </svg>
  )
}

// Four-point sparkle
export function Sparkle({ size = 22, filled = false, className = '' }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M12 2c.8 5 2.9 7.2 8 8-5.1.8-7.2 3-8 8-.8-5-2.9-7.2-8-8 5.1-.8 7.2-3 8-8z"
        transform="translate(0 2)"
        fill={filled ? TERRACOTTA : 'none'}
        stroke={TERRACOTTA}
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  )
}

// Empty state: a flower sticker and a bunny sticker, slightly tilted
export function StickerPair() {
  return (
    <svg width="230" height="104" viewBox="0 0 230 104" aria-hidden="true">
      <path d="M22 30l14 6M18 52h15M24 74l13-7M208 30l-14 6M212 54h-15M206 76l-13-7" stroke={TERRACOTTA} strokeWidth="2.4" strokeLinecap="round" />

      <g transform="rotate(-8 82 52)">
        <rect x="44" y="12" width="78" height="80" rx="10" fill={CREAM} stroke={INK} strokeWidth="2.2" />
        <rect x="52" y="20" width="62" height="64" rx="6" fill="#F3D9C8" />
        <g transform="translate(83 52)" fill={TERRACOTTA} stroke={INK} strokeWidth="1.8">
          {[0, 72, 144, 216, 288].map((angle) => (
            <ellipse key={angle} cx="0" cy="-13" rx="9" ry="12" transform={`rotate(${angle})`} />
          ))}
          <circle r="7" fill="#F6C987" />
        </g>
      </g>

      <g transform="rotate(10 150 56)">
        <path d="M116 30h60a9 9 0 0 1 9 9v38l-15 15h-54a9 9 0 0 1-9-9V39a9 9 0 0 1 9-9z" fill={CREAM} stroke={INK} strokeWidth="2.2" />
        <path d="M185 77h-8a7 7 0 0 0-7 7v8z" fill="#EADBCB" stroke={INK} strokeWidth="2" strokeLinejoin="round" />
        <g fill={CREAM} stroke={INK} strokeWidth="2">
          <path d="M136 56c-4-8-4-18 1-19s6 8 5 16" />
          <path d="M158 56c4-8 4-18-1-19s-6 8-5 16" />
          <path d="M126 70c0-9 9-14 21-14s21 5 21 14-9 12-21 12-21-3-21-12z" />
        </g>
        <circle cx="140" cy="67" r="1.9" fill={INK} />
        <circle cx="154" cy="67" r="1.9" fill={INK} />
        <path d="M145 71q2 2 4 0" stroke={INK} strokeWidth="1.5" fill="none" strokeLinecap="round" />
        <ellipse cx="134" cy="72" rx="3" ry="1.8" fill={BLUSH} />
        <ellipse cx="160" cy="72" rx="3" ry="1.8" fill={BLUSH} />
      </g>
    </svg>
  )
}

// Sleepy cat that peeks over the bottom-left of the canvas
export function SleepyCat() {
  return (
    <svg className="sleepy-cat" width="118" height="92" viewBox="0 0 118 92" aria-hidden="true">
      <path d="M78 10c0-5 6-7 8-2 2-5 8-3 8 2 0 5-8 9-8 9s-8-4-8-9z" fill={TERRACOTTA} />
      <path d="M95 26c0-3 4-4 5-1 1-3 5-2 5 1 0 3-5 6-5 6s-5-3-5-6z" fill={TERRACOTTA} opacity="0.75" />
      <g stroke={INK} strokeWidth="2.4" strokeLinejoin="round">
        <path d="M14 82c-2-22 10-38 34-40l6-14 9 13c14 2 22 10 24 20l9-6v16c4 4 5 8 4 11z" fill={CREAM} />
        <path d="M54 28l9 13c-5-1-10-1-15 1z" fill={TERRACOTTA} />
        <path d="M24 46c-2-10 1-17 1-17l11 12" fill={TERRACOTTA} />
        <path d="M14 82h86" fill="none" />
        <path d="M26 82c0-4 3-7 8-7s8 3 8 7M60 82c0-4 3-7 8-7s8 3 8 7" fill={CREAM} />
      </g>
      <path d="M58 46c10-1 22 4 26 14-8-4-16-2-22-6z" fill={TERRACOTTA} opacity="0.9" />
      <path d="M42 60q4 3 8 0M66 60q4 3 8 0" stroke={INK} strokeWidth="2" fill="none" strokeLinecap="round" />
      <path d="M56 65q2 2 4 0" stroke={INK} strokeWidth="1.6" fill="none" strokeLinecap="round" />
      <ellipse cx="38" cy="67" rx="4" ry="2.4" fill={BLUSH} />
      <ellipse cx="78" cy="67" rx="4" ry="2.4" fill={BLUSH} />
    </svg>
  )
}
