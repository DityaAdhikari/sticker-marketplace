// Small decorative drawings for the studio, in the shop's warm palette.
// All are aria-hidden: they carry no information.

const INK = '#493326'
const CREAM = '#FFFBF6'
const TERRACOTTA = '#C98F70'
const BLUSH = '#E8B4A0'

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
