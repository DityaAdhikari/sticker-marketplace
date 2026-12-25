import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './App.css'
import ProfileMenu from './ProfileMenu.jsx'
import LibraryPanel from './LibraryPanel.jsx'
import { Sparkle, StickerPair } from './Illustrations.jsx'
import {
  BLEED_MM,
  CUSTOM_MAX_MM,
  CUSTOM_MAX_SHORT_MM,
  CUSTOM_MIN_MM,
  EXPORT_DPI,
  EXPORT_SCALE,
  HANDLE_CORNERS,
  MM,
  PAPER_SIZES,
  PREVIEW_SCALE,
  SAFE_MARGIN_MM,
  STICKER_SPACING_MM,
  TEXT_BASE_PX,
  TEXT_FONTS,
  clampCustomSize,
  createCanvas,
  createSpriteCache,
  drawPage,
  getPage,
  renderStickerImage,
  renderTextSource,
  sourceSize,
  stickerExtent,
} from './lib/render.js'
import { removeBackground } from './lib/cutout.js'
import { renderCutlineCanvas, sheetCutPaths } from './lib/cutline.js'
import { canvasToBlob, downloadBlob, pdfSheet, pngWithDpi } from './lib/exportFile.js'
import { arrangeStickers, fitStickersToPage, layoutIssues } from './lib/layout.js'
import {
  FLASK_URL,
  deleteDesign,
  getCurrentUser,
  getDesign,
  getLibrary,
  getOrderSheet,
  listDesigns,
  saveDesign,
  uploadAsset,
} from './lib/api.js'

const DRAFT_KEY = 'stickernest-a5-draft'
const DRAFT_VERSION = 2

const DEFAULT_SHEET = {
  color: '#ffffff',
  transparent: false,
  size: 'A5',
  orientation: 'portrait',
  bleed: false,
  cutline: true,
  // Used when size is 'Custom' (portrait width × height in mm)
  customWidthMm: 120,
  customHeightMm: 170,
}

const DEFAULT_TEXT = {
  content: 'Hello!',
  font: 'Bangers',
  color: '#ff4b0b',
  bold: false,
  italic: false,
  align: 'center',
}

function defaultEffects() {
  return {
    outline: { enabled: false, width: 2, color: '#ffffff' },
    shadow: {
      enabled: false,
      blur: 2,
      offsetX: 0.8,
      offsetY: 1.2,
      color: '#000000',
      opacity: 0.35,
    },
    backdrop: { shape: 'none', color: '#ffffff', padding: 3 },
  }
}

const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

// Resize handles on the sheet: drawn this many screen pixels across, and
// grabbable a little beyond that.
const HANDLE_PX = 9
const HANDLE_HIT_PX = 12
// Smallest a sticker can be dragged to, in mm (its shorter side).
const MIN_STICKER_MM = 8

// Resize cursor for a corner, allowing for the sticker's rotation.
function cornerCursor([sx, sy], rotation) {
  const angle = (Math.atan2(sy, sx) * 180) / Math.PI + rotation
  const a = ((angle % 180) + 180) % 180
  if (a < 22.5 || a >= 157.5) return 'ew-resize'
  if (a < 67.5) return 'nwse-resize'
  if (a < 112.5) return 'ns-resize'
  return 'nesw-resize'
}

// Template caption lines sent by the photo booth in the link
// (?captions={"<image id>": [line, …]}). It comes from a URL, so every
// field is checked and anything odd is dropped.
const HEX_COLOR = /^#[0-9a-f]{6}$/i
function parseBoothCaptions(raw) {
  if (!raw) return {}
  let data
  try {
    data = JSON.parse(raw)
  } catch {
    return {}
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) return {}

  const fraction = (value) => typeof value === 'number' && value >= 0 && value <= 1
  const result = {}
  for (const [id, lines] of Object.entries(data).slice(0, 24)) {
    if (!Array.isArray(lines)) continue
    const clean = lines
      .slice(0, 6)
      .filter(
        (line) =>
          line &&
          typeof line.content === 'string' &&
          line.content.trim() &&
          fraction(line.cx) &&
          fraction(line.cy) &&
          fraction(line.size) &&
          line.size > 0,
      )
      .map((line) => ({
        content: line.content.slice(0, 200),
        font: TEXT_FONTS.includes(line.font) ? line.font : 'DM Sans',
        color: HEX_COLOR.test(line.color) ? line.color : '#493326',
        bold: Boolean(line.bold),
        italic: Boolean(line.italic),
        cx: line.cx,
        cy: line.cy,
        size: line.size,
      }))
    if (clean.length) result[Number(id)] = clean
  }
  return result
}

// A short name for a sticker in messages.
function stickerLabel(sticker) {
  const name =
    sticker.kind === 'text'
      ? sticker.text?.content?.split('\n')[0] || 'Text'
      : (sticker.name || 'Sticker').replace(/\.[a-z0-9]+$/i, '')
  return name.length > 24 ? `${name.slice(0, 23)}…` : name
}
const round1 = (value) => Math.round(value * 10) / 10

function slugify(name) {
  return (
    name
      .replace(/\.[a-z0-9]+$/i, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '') || 'sticker'
  )
}

function fileToDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result)
    reader.onerror = () => reject(new Error('Could not read file'))
    reader.readAsDataURL(file)
  })
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error(`Could not load ${src.slice(0, 60)}`))
    image.src = src
  })
}

// Only plain data is stored; images and text are re-rendered on load.
function serializeSticker(sticker) {
  // eslint-disable-next-line no-unused-vars
  const { source, original, crop, ...data } = sticker
  return data
}

async function hydrateSticker(data) {
  const effects = defaultEffects()
  const sticker = {
    kind: 'image',
    rotation: 0,
    ...data,
    outline: { ...effects.outline, ...data.outline },
    shadow: { ...effects.shadow, ...data.shadow },
    backdrop: { ...effects.backdrop, ...data.backdrop },
  }

  if (sticker.kind === 'text') {
    sticker.text = { ...DEFAULT_TEXT, ...data.text }
    sticker.source = await renderTextSource(sticker.text)
    return sticker
  }

  // Version 1 drafts stored the image as `imageUrl`.
  sticker.originalUrl = data.originalUrl ?? data.imageUrl
  delete sticker.imageUrl
  sticker.cutout = { enabled: false, tolerance: 40, ...data.cutout }
  sticker.original = await loadImage(sticker.originalUrl)

  const { w, h } = sourceSize(sticker.original)
  sticker.source = sticker.original
  sticker.crop = { x: 0, y: 0, w, h }

  if (sticker.cutout.enabled) {
    const result = removeBackground(sticker.original, sticker.cutout.tolerance)
    if (result) {
      sticker.source = result.canvas
      sticker.crop = result.crop
    }
  }

  return sticker
}

// Re-map an image sticker onto a new crop of its original image so the
// artwork stays where it was on the sheet.
function refitCrop(sticker, source, crop) {
  const kx = sticker.width / sticker.crop.w
  const ky = sticker.height / sticker.crop.h
  return {
    source,
    crop,
    x: sticker.x + (crop.x - sticker.crop.x) * kx,
    y: sticker.y + (crop.y - sticker.crop.y) * ky,
    width: crop.w * kx,
    height: crop.h * ky,
  }
}

// Keep the text at the same size per letter when its content changes.
function refitText(sticker, source) {
  const previous = sourceSize(sticker.source)
  const next = sourceSize(source)
  const width = next.w * (sticker.width / previous.w)
  const height = next.h * (sticker.height / previous.h)
  return {
    source,
    width,
    height,
    x: sticker.x + (sticker.width - width) / 2,
    y: sticker.y + (sticker.height - height) / 2,
  }
}

// Numeric input that commits valid values while typing and reverts on blur.
function NumberField({ label, value, onCommit, min, max, step = 0.5, suffix }) {
  const [draft, setDraft] = useState(null)

  return (
    <label className="number-field">
      <span>{label}</span>
      <div>
        <input
          type="number"
          value={draft ?? String(round1(value))}
          min={min}
          max={max}
          step={step}
          onChange={(event) => {
            const text = event.target.value
            setDraft(text)
            const number = Number(text)
            if (text !== '' && Number.isFinite(number) && number >= min && number <= max) {
              onCommit(number)
            }
          }}
          onBlur={() => setDraft(null)}
        />
        <em>{suffix}</em>
      </div>
    </label>
  )
}

// A collapsible group in Sticker properties: the numbered title is always
// shown; clicking it opens the controls underneath
function PropertySection({ number, title, open, onToggle, children }) {
  return (
    <section className={`control-section collapsible${open ? ' open' : ''}`}>
      <button type="button" className="section-toggle" aria-expanded={open} onClick={onToggle}>
        <span className="section-number">{number}</span>
        <span className="section-title">{title}</span>
        <i className="fa-solid fa-chevron-down section-arrow" aria-hidden="true"></i>
      </button>
      {open && <div className="section-body">{children}</div>}
    </section>
  )
}

function useDismiss(ref, open, setOpen) {
  useEffect(() => {
    if (!open) return undefined
    function onClick(event) {
      if (ref.current && !ref.current.contains(event.target)) setOpen(false)
    }
    function onKey(event) {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [ref, open, setOpen])
}

function Toggle({ label, checked, onChange }) {
  return (
    <label className="check-row">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      {label}
    </label>
  )
}

function ColorField({ label, value, onChange }) {
  return (
    <label className="color-row field-label">
      {label}
      <input
        className="color-input"
        type="color"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  )
}

function RangeField({ label, value, display, min, max, step, onChange }) {
  return (
    <>
      <label className="field-label">
        {label}
        <span>{display}</span>
      </label>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </>
  )
}

function App() {
  const canvasRef = useRef(null)
  const fileInputRef = useRef(null)
  const stickersRef = useRef([])
  const dragRef = useRef(null)
  const nextId = useRef(1)
  const textJobs = useRef(new Map())
  const cutoutTimer = useRef(null)

  const [spriteCache] = useState(createSpriteCache)
  const [stickers, setStickers] = useState([])
  // Selected sticker ids. One id: the properties panel edits it; several:
  // they move, duplicate and delete together.
  const [selection, setSelection] = useState([])
  const setSelectedId = useCallback((id) => setSelection(id == null ? [] : [id]), [])
  // Drag-a-box selection on the sheet, in page units
  const [marquee, setMarquee] = useState(null)
  // The slide-out panel beside the tool rail:
  // 'library' | 'text' | 'edit' | 'sheet' | 'projects' | null
  const [panel, setPanel] = useState(null)
  const closePanel = useCallback(() => setPanel(null), [])
  const togglePanel = (name) => setPanel((current) => (current === name ? null : name))
  // Right-click menu: { x, y, onSticker } or null
  const [contextMenu, setContextMenu] = useState(null)
  const [sheet, setSheet] = useState(DEFAULT_SHEET)
  const [lockRatio, setLockRatio] = useState(true)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(
    'Upload images to start arranging your sticker sheet.',
  )

  // Flask account state. `undefined` while loading, `null` when logged out.
  const [user, setUser] = useState(undefined)
  // Edit panel: one property section open at a time (Size starts open)
  const [openSection, setOpenSection] = useState('Size & position')
  const toggleSection = (name) => setOpenSection((current) => (current === name ? null : name))
  const [printMenuOpen, setPrintMenuOpen] = useState(false)
  const printMenuRef = useRef(null)
  const [apiOffline, setApiOffline] = useState(false)
  const [designs, setDesigns] = useState([])
  const [currentDesign, setCurrentDesign] = useState(null)
  const [designTitle, setDesignTitle] = useState('My sticker sheet')

  const selectedStickers = stickers.filter((sticker) => selection.includes(sticker.id))
  const selectedId = selectedStickers.length === 1 ? selectedStickers[0].id : null
  const selectedSticker = selectedStickers.length === 1 ? selectedStickers[0] : null
  const selectedIndex = stickers.findIndex((sticker) => sticker.id === selectedId)
  const sheetBackground = sheet.transparent ? null : sheet.color

  const page = useMemo(
    () =>
      getPage({
        size: sheet.size,
        orientation: sheet.orientation,
        bleed: sheet.bleed,
        customWidthMm: sheet.customWidthMm,
        customHeightMm: sheet.customHeightMm,
      }),
    [sheet.size, sheet.orientation, sheet.bleed, sheet.customWidthMm, sheet.customHeightMm],
  )
  const paperLabel = `${page.size} ${page.orientation}`
  const issues = useMemo(() => layoutIssues(stickers, page), [stickers, page])
  const warnings = useMemo(
    () => ({ outside: new Set(issues.outside), tooClose: new Set(issues.tooClose) }),
    [issues],
  )
  // Page units per screen pixel on the sheet, for handles that keep the same
  // on-screen size however large the sheet is shown.
  const [pagePerPx, setPagePerPx] = useState(1)

  // Keep refs synchronized for pointer events and timers.
  useEffect(() => {
    stickersRef.current = stickers
  }, [stickers])

  const updateSticker = useCallback((id, changes) => {
    setStickers((current) =>
      current.map((sticker) =>
        sticker.id === id ? { ...sticker, ...changes } : sticker,
      ),
    )
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return

    drawPage(canvas, stickers, {
      page,
      activeIds: selection,
      marquee,
      guides: true,
      background: sheetBackground,
      spriteCache,
      warnings,
      handleSize: HANDLE_PX * pagePerPx,
    })
    spriteCache.prune(new Set(stickers.map((sticker) => sticker.id)))
  }, [stickers, selection, marquee, sheetBackground, spriteCache, page, warnings, pagePerPx])

  // Track the sheet's on-screen size (window resizes, panels opening).
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return undefined
    const measure = () => {
      const width = canvas.getBoundingClientRect().width
      if (width > 0) setPagePerPx(page.width / width)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(canvas)
    return () => observer.disconnect()
  }, [page.width])

  // The Download menu closes on an outside click or Escape
  useDismiss(printMenuRef, printMenuOpen, setPrintMenuOpen)

  // Each new message shows as a small notice over the work area for a few
  // seconds (the opening hint stays hidden)
  const [toastVisible, setToastVisible] = useState(false)
  const firstMessage = useRef(true)
  useEffect(() => {
    if (firstMessage.current) {
      firstMessage.current = false
      return undefined
    }
    setToastVisible(true)
    const timer = setTimeout(() => setToastVisible(false), 3500)
    return () => clearTimeout(timer)
  }, [message])

  useEffect(() => {
    getCurrentUser()
      .then((current) => setUser(current ?? null))
      .catch(() => {
        setUser(null)
        setApiOffline(true)
      })
  }, [])

  useEffect(() => {
    if (!user) return

    listDesigns()
      .then(setDesigns)
      .catch((error) => setMessage(error.message))
  }, [user])

  // Upload several image files at once.
  async function handleUpload(event) {
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''

    if (!files.length) return

    const allowedTypes = ['image/png', 'image/jpeg', 'image/webp']
    const validFiles = files.filter(
      (file) => allowedTypes.includes(file.type) && file.size <= 5 * 1024 * 1024,
    )

    if (!validFiles.length) {
      setMessage('Choose PNG, JPG or WebP images up to 5 MB each.')
      return
    }

    if (validFiles.length < files.length) {
      setMessage('Some files were skipped. Use PNG, JPG or WebP up to 5 MB each.')
    }

    const added = []

    for (const file of validFiles) {
      try {
        const originalUrl = await fileToDataURL(file)
        added.push(placeImage(await loadImage(originalUrl), file.name, originalUrl))
      } catch (error) {
        console.error(`Failed to upload ${file.name}:`, error)
        setMessage(`Could not load ${file.name}.`)
      }
    }

    setSelection(added)
    if (added.length > 0 && added.length === validFiles.length) {
      setMessage(`${added.length} image(s) added to your sheet.`)
    }
  }

  // Put a loaded image on the sheet as a new sticker; returns its id.
  function placeImage(image, name, originalUrl) {
    const sticker = makeImageSticker(image, name, originalUrl)
    setStickers((current) => [...current, sticker])
    return sticker.id
  }

  // A new image sticker. Normally small and staggered; `large` fits it to
  // most of the safe area, centred (photo booth cards, whose captions would
  // be unreadably small otherwise).
  function makeImageSticker(image, name, originalUrl, { large = false } = {}) {
    const id = nextId.current++
    let width
    let height
    let x
    let y
    if (large) {
      const margin = SAFE_MARGIN_MM * MM
      const scale = Math.min(
        ((page.width - 2 * margin) * 0.9) / image.naturalWidth,
        ((page.height - 2 * margin) * 0.9) / image.naturalHeight,
      )
      width = image.naturalWidth * scale
      height = image.naturalHeight * scale
      x = (page.width - width) / 2
      y = (page.height - height) / 2
    } else {
      // Start stickers in a staggered arrangement.
      const scale = Math.min(1, 130 / image.naturalWidth, 180 / image.naturalHeight)
      width = image.naturalWidth * scale
      height = image.naturalHeight * scale
      const sx = 28 + ((id - 1) % 3) * 28
      const sy = Math.min(35 + ((id - 1) % 8) * 58, page.height - height - 18)
      x = Math.max(0, Math.min(sx, page.width - width - 18))
      y = Math.max(0, sy)
    }

    return {
      id,
      kind: 'image',
      name,
      originalUrl,
      original: image,
      source: image,
      crop: { x: 0, y: 0, w: image.naturalWidth, h: image.naturalHeight },
      cutout: { enabled: false, tolerance: 40 },
      x,
      y,
      width,
      height,
      rotation: 0,
      ...defaultEffects(),
    }
  }

  // A booth caption line as a text sticker over its card: same wording,
  // font, colour, size and place, but editable in the Text panel.
  async function makeCaptionSticker(line, card) {
    const text = {
      ...DEFAULT_TEXT,
      content: line.content,
      font: line.font,
      color: line.color,
      bold: line.bold,
      italic: line.italic,
      align: 'center',
    }
    const source = await renderTextSource(text)
    const { w, h } = sourceSize(source)
    // Text sources are drawn at TEXT_BASE_PX; scale so the font is the
    // same share of the card's height as in the booth.
    const scale = (line.size * card.height) / TEXT_BASE_PX
    const width = w * scale
    const height = h * scale
    const effects = defaultEffects()
    return {
      id: nextId.current++,
      kind: 'text',
      name: 'Text',
      text,
      source,
      x: card.x + line.cx * card.width - width / 2,
      y: card.y + line.cy * card.height - height / 2,
      width,
      height,
      rotation: 0,
      ...effects,
    }
  }

  // Images picked in the library. They're already on the server, so saving
  // the sheet later doesn't upload them again.
  // captions: { <image id>: [line, …] } from the photo booth; those images
  // are template cards, placed large with their caption as editable text.
  function addLibraryImages(images, captions = {}) {
    if (!images.length) return
    return runTask(async () => {
      const results = await Promise.allSettled(images.map((item) => loadImage(item.url)))
      const added = []
      const selected = []
      let cards = 0
      for (const [index, result] of results.entries()) {
        if (result.status !== 'fulfilled') continue
        const item = images[index]
        const lines = captions[item.id] ?? []
        const card = makeImageSticker(result.value, item.name, item.url, { large: lines.length > 0 })
        added.push(card)
        selected.push(card.id)
        if (lines.length) {
          cards += 1
          const texts = await Promise.all(lines.map((line) => makeCaptionSticker(line, card)))
          added.push(...texts)
          selected.push(...texts.map((text) => text.id))
        }
      }
      setStickers((current) => [...current, ...added])
      setSelection(selected)
      const loaded = added.filter((sticker) => sticker.kind === 'image').length
      const failed = images.length - loaded
      setMessage(
        `${loaded} image${loaded === 1 ? '' : 's'} added to your sheet.` +
          (cards ? ' Double-click the caption to edit its text.' : '') +
          (failed ? ` ${failed} could not be loaded.` : ''),
      )
    }, 'Could not add those images.')
  }

  // `preset` comes from the Text panel: { content, font, bold, color, widthMm }
  async function addText(preset = {}) {
    // Ignore a click event passed straight from onClick
    const { widthMm = 60, ...textChanges } = preset?.nativeEvent ? {} : preset
    const id = nextId.current++
    const text = { ...DEFAULT_TEXT, ...textChanges }
    const source = await renderTextSource(text)
    const { w, h } = sourceSize(source)
    const width = Math.min(widthMm * MM, page.width - 2 * SAFE_MARGIN_MM * MM)
    const height = (width * h) / w
    const effects = defaultEffects()

    setStickers((current) => [
      ...current,
      {
        id,
        kind: 'text',
        name: 'Text',
        text,
        source,
        x: (page.width - width) / 2,
        y: 60,
        width,
        height,
        rotation: 0,
        ...effects,
        outline: { ...effects.outline, enabled: true, width: 1.5 },
      },
    ])
    setSelectedId(id)
    setPanel('text')
    setMessage('Text added. Edit it in the Text panel.')
  }

  async function updateText(changes) {
    if (!selectedSticker) return
    const { id } = selectedSticker
    const text = { ...selectedSticker.text, ...changes }
    updateSticker(id, { text })

    // Only the latest render for a sticker is applied.
    const job = (textJobs.current.get(id) ?? 0) + 1
    textJobs.current.set(id, job)

    const source = await renderTextSource(text)
    if (textJobs.current.get(id) !== job) return

    setStickers((current) =>
      current.map((sticker) =>
        sticker.id === id ? { ...sticker, ...refitText(sticker, source) } : sticker,
      ),
    )
  }

  // Returns false when the background couldn't be removed.
  function applyCutout(id, cutout) {
    const sticker = stickersRef.current.find((item) => item.id === id)
    if (!sticker || sticker.kind !== 'image') return false

    const { w, h } = sourceSize(sticker.original)
    let source = sticker.original
    let crop = { x: 0, y: 0, w, h }

    if (cutout.enabled) {
      const result = removeBackground(sticker.original, cutout.tolerance)
      if (!result) {
        setMessage('That tolerance removes the whole image. Try a lower value.')
        return false
      }
      source = result.canvas
      crop = result.crop
    }

    updateSticker(id, { cutout, ...refitCrop(sticker, source, crop) })
    setMessage(cutout.enabled ? 'Background removed.' : 'Original image restored.')
    return true
  }

  // Shortcut B: remove (or restore) the background of every selected image.
  // If any of them still has its background, all get it removed.
  function toggleBackgrounds() {
    const images = selectedStickers.filter((sticker) => sticker.kind === 'image')
    if (!images.length) {
      setMessage(
        selectedStickers.length
          ? 'Background removal works on images, not text.'
          : 'Select stickers first (Ctrl+A selects all).',
      )
      return
    }

    const enable = images.some((sticker) => !sticker.cutout.enabled)
    const failed = images.filter(
      (sticker) => !applyCutout(sticker.id, { ...sticker.cutout, enabled: enable }),
    ).length
    const done = images.length - failed
    const noun = (n) => `${n} sticker${n === 1 ? '' : 's'}`
    setMessage(
      (enable ? `Background removed from ${noun(done)}.` : `Original background restored on ${noun(done)}.`) +
        (failed ? ` ${noun(failed)} couldn't be changed; try a lower tolerance.` : ''),
    )
  }

  // Shortcut C: die-cut outline (cutline) on or off for every selected sticker
  function toggleCutlines() {
    if (!selectedStickers.length) {
      setMessage('Select stickers first (Ctrl+A selects all).')
      return
    }

    const enable = selectedStickers.some((sticker) => !sticker.outline.enabled)
    const ids = new Set(selectedStickers.map((sticker) => sticker.id))
    setStickers((current) =>
      current.map((sticker) =>
        ids.has(sticker.id) ? { ...sticker, outline: { ...sticker.outline, enabled: enable } } : sticker,
      ),
    )
    const n = ids.size
    setMessage(`Cutline ${enable ? 'added to' : 'removed from'} ${n} sticker${n === 1 ? '' : 's'}.`)
  }

  function selectAll() {
    if (!stickers.length) {
      setMessage('Add some stickers first.')
      return
    }
    setSelection(stickers.map((sticker) => sticker.id))
    setMessage(`All ${stickers.length} stickers selected.`)
  }

  function changeTolerance(tolerance) {
    if (!selectedSticker) return
    const { id } = selectedSticker
    const cutout = { ...selectedSticker.cutout, tolerance }
    updateSticker(id, { cutout })

    clearTimeout(cutoutTimer.current)
    cutoutTimer.current = setTimeout(() => applyCutout(id, cutout), 250)
  }

  function updateEffect(group, changes) {
    if (!selectedSticker) return
    updateSticker(selectedSticker.id, {
      [group]: { ...selectedSticker[group], ...changes },
    })
  }

  function writeLocalDraft(items, sheetSettings) {
    const draft = {
      version: DRAFT_VERSION,
      savedAt: new Date().toISOString(),
      sheet: sheetSettings,
      stickers: items.map(serializeSticker),
    }
    localStorage.setItem(DRAFT_KEY, JSON.stringify(draft))
  }

  async function applyDraft(draft) {
    const restored = await Promise.all((draft.stickers ?? []).map(hydrateSticker))

    setStickers(restored)
    setSelectedId(null)
    setSheet({ ...DEFAULT_SHEET, ...draft.sheet })
    nextId.current =
      Math.max(0, ...restored.map((sticker) => Number(sticker.id) || 0)) + 1
  }

  const saveDraft = () => {
    try {
      writeLocalDraft(stickers, sheet)
      setMessage('Draft saved on this device!')
    } catch (error) {
      console.error(error)
      setMessage('Could not save draft. Try fewer or smaller images.')
    }
  }

  const resumeDraft = async () => {
    try {
      const saved = localStorage.getItem(DRAFT_KEY)

      if (!saved) {
        setMessage('No saved draft found.')
        return
      }

      await applyDraft(JSON.parse(saved))
      setCurrentDesign(null)
      setMessage('Draft restored!')
    } catch (error) {
      console.error(error)
      setMessage('Could not restore draft.')
    }
  }

  const resetSheet = () => {
    if (!window.confirm('Clear this sheet? Your saved draft will remain.')) return

    setStickers([])
    setSelectedId(null)
    setCurrentDesign(null)
    setMessage('Sheet cleared.')
  }

  function getCanvasPoint(event) {
    const canvas = canvasRef.current
    const rect = canvas.getBoundingClientRect()

    return {
      x: ((event.clientX - rect.left) / rect.width) * page.width,
      y: ((event.clientY - rect.top) / rect.height) * page.height,
    }
  }

  // The topmost sticker under a point, including its outline/backdrop
  function stickerAt(point) {
    return [...stickersRef.current].reverse().find((sticker) => {
      const extent = stickerExtent(sticker)
      const cx = sticker.x + sticker.width / 2
      const cy = sticker.y + sticker.height / 2
      const angle = (-sticker.rotation * Math.PI) / 180
      const dx = point.x - cx
      const dy = point.y - cy
      const localX = dx * Math.cos(angle) - dy * Math.sin(angle)
      const localY = dx * Math.sin(angle) + dy * Math.cos(angle)

      return (
        Math.abs(localX) <= sticker.width / 2 + extent.x &&
        Math.abs(localY) <= sticker.height / 2 + extent.y
      )
    })
  }

  // The resize handle under a point, on the single selected sticker:
  // { sticker, corner: [sx, sy] } or null.
  function handleAt(point) {
    if (selection.length !== 1) return null
    const sticker = stickersRef.current.find((item) => item.id === selection[0])
    if (!sticker) return null

    const extent = stickerExtent(sticker)
    const hw = sticker.width / 2 + extent.x
    const hh = sticker.height / 2 + extent.y
    const angle = (sticker.rotation * Math.PI) / 180
    const cos = Math.cos(angle)
    const sin = Math.sin(angle)
    const cx = sticker.x + sticker.width / 2
    const cy = sticker.y + sticker.height / 2
    const reach = HANDLE_HIT_PX * pagePerPx

    for (const corner of HANDLE_CORNERS) {
      const lx = corner[0] * hw
      const ly = corner[1] * hh
      const x = cx + lx * cos - ly * sin
      const y = cy + lx * sin + ly * cos
      if (Math.abs(point.x - x) <= reach && Math.abs(point.y - y) <= reach) return { sticker, corner }
    }
    return null
  }

  // Right-click: select the sticker under the pointer (keeping a group if it
  // is part of one) and open the menu
  function handleContextMenu(event) {
    event.preventDefault()
    const hit = stickerAt(getCanvasPoint(event))
    if (hit && !selection.includes(hit.id)) setSelection([hit.id])
    setContextMenu({ x: event.clientX, y: event.clientY, onSticker: Boolean(hit) })
  }

  // Double-click a sticker to edit it (text opens the Text panel)
  function handleDoubleClick(event) {
    const hit = stickerAt(getCanvasPoint(event))
    if (!hit) return
    setSelection([hit.id])
    setPanel(hit.kind === 'text' ? 'text' : 'edit')
  }

  function handlePointerDown(event) {
    // Right button opens the context menu instead
    if (event.button === 2) return
    setContextMenu(null)

    const point = getCanvasPoint(event)
    const items = stickersRef.current
    const additive = event.shiftKey || event.ctrlKey || event.metaKey
    event.currentTarget.setPointerCapture(event.pointerId)

    // A corner handle of the selected sticker: resize it
    const handle = additive ? null : handleAt(point)
    if (handle) {
      const { sticker, corner } = handle
      const extent = stickerExtent(sticker)
      const angle = (sticker.rotation * Math.PI) / 180
      const cos = Math.cos(angle)
      const sin = Math.sin(angle)
      const cx = sticker.x + sticker.width / 2
      const cy = sticker.y + sticker.height / 2
      // The opposite corner stays where it is
      const ox = -corner[0] * (sticker.width / 2 + extent.x)
      const oy = -corner[1] * (sticker.height / 2 + extent.y)
      dragRef.current = {
        mode: 'resize',
        id: sticker.id,
        corner,
        cos,
        sin,
        extent,
        anchor: { x: cx + ox * cos - oy * sin, y: cy + ox * sin + oy * cos },
        ratio: sticker.width / sticker.height,
        // Text is never stretched; images follow "Lock aspect ratio"
        keepRatio: lockRatio || sticker.kind === 'text',
      }
      return
    }

    const hit = stickerAt(point)

    // Empty space: drag a box to select (Shift/Ctrl adds to the selection)
    if (!hit) {
      const base = additive ? selection : []
      if (!additive) setSelection([])
      dragRef.current = { mode: 'box', start: point, base }
      setMarquee({ x0: point.x, y0: point.y, x1: point.x, y1: point.y })
      return
    }

    // Shift/Ctrl-click adds or removes one sticker
    if (additive) {
      setSelection((current) =>
        current.includes(hit.id) ? current.filter((id) => id !== hit.id) : [...current, hit.id],
      )
      return
    }

    // Dragging a sticker that's part of a group moves the whole group
    const group = selection.includes(hit.id) ? selection : [hit.id]
    if (!selection.includes(hit.id)) setSelection([hit.id])

    dragRef.current = {
      mode: 'move',
      startX: point.x,
      startY: point.y,
      origins: items
        .filter((item) => group.includes(item.id))
        .map((item) => ({ id: item.id, x: item.x, y: item.y, w: item.width, h: item.height })),
    }
  }

  function handlePointerMove(event) {
    const drag = dragRef.current
    const point = getCanvasPoint(event)

    // Not dragging: show a resize cursor over the handles
    if (!drag) {
      const handle = handleAt(point)
      event.currentTarget.style.cursor = handle ? cornerCursor(handle.corner, handle.sticker.rotation) : ''
      return
    }

    if (drag.mode === 'resize') {
      resizeFromHandle(drag, point)
      return
    }

    if (drag.mode === 'box') {
      const box = { x0: drag.start.x, y0: drag.start.y, x1: point.x, y1: point.y }
      setMarquee(box)
      const left = Math.min(box.x0, box.x1)
      const right = Math.max(box.x0, box.x1)
      const top = Math.min(box.y0, box.y1)
      const bottom = Math.max(box.y0, box.y1)
      const inside = stickersRef.current
        .filter((s) => s.x < right && s.x + s.width > left && s.y < bottom && s.y + s.height > top)
        .map((s) => s.id)
      setSelection([...new Set([...drag.base, ...inside])])
      return
    }

    // Keep the whole group on the page
    const { origins } = drag
    const minX = Math.min(...origins.map((o) => o.x))
    const maxX = Math.max(...origins.map((o) => o.x + o.w))
    const minY = Math.min(...origins.map((o) => o.y))
    const maxY = Math.max(...origins.map((o) => o.y + o.h))
    const dx = clamp(point.x - drag.startX, -minX, page.width - maxX)
    const dy = clamp(point.y - drag.startY, -minY, page.height - maxY)

    const moved = new Map(origins.map((o) => [o.id, { x: o.x + dx, y: o.y + dy }]))
    setStickers((current) =>
      current.map((sticker) => (moved.has(sticker.id) ? { ...sticker, ...moved.get(sticker.id) } : sticker)),
    )
  }

  function handlePointerUp() {
    dragRef.current = null
    setMarquee(null)
  }

  // Dragging a corner handle: the sticker's box spans from the fixed
  // opposite corner to the pointer, measured along the sticker's own axes
  // so rotated stickers resize the way they face.
  function resizeFromHandle(drag, point) {
    const { anchor, corner, cos, sin, extent, ratio, keepRatio } = drag
    const dx = point.x - anchor.x
    const dy = point.y - anchor.y
    // Pointer relative to the anchor, in the sticker's frame, towards the corner
    const along = (dx * cos + dy * sin) * corner[0]
    const across = (-dx * sin + dy * cos) * corner[1]

    // At least MIN_STICKER_MM on the shorter side (this also stops the box
    // flipping when the pointer crosses the anchor)
    const min = MIN_STICKER_MM * MM
    let width = along - 2 * extent.x
    let height = across - 2 * extent.y
    if (keepRatio) {
      // Follow whichever direction the pointer has moved further
      const scale = Math.max(width / ratio, height, min / Math.min(ratio, 1))
      height = scale
      width = scale * ratio
    } else {
      width = Math.max(width, min)
      height = Math.max(height, min)
    }

    // Never bigger than the page
    const fit = Math.min(1, page.width / width, page.height / height)
    width *= fit
    height *= fit

    // New centre: half the new box from the anchor, towards the corner
    const hx = (corner[0] * (width + 2 * extent.x)) / 2
    const hy = (corner[1] * (height + 2 * extent.y)) / 2
    const cx = anchor.x + hx * cos - hy * sin
    const cy = anchor.y + hx * sin + hy * cos

    updateSticker(drag.id, {
      width,
      height,
      x: clamp(cx - width / 2, -width / 2, page.width - width / 2),
      y: clamp(cy - height / 2, -height / 2, page.height - height / 2),
    })
  }

  // "“Bus” crosses …", "“Bus” and “Temple” …" or "3 stickers …"
  function describeIssue(ids, predicate) {
    const names = ids
      .map((id) => stickers.find((sticker) => sticker.id === id))
      .filter(Boolean)
      .map((sticker) => `“${stickerLabel(sticker)}”`)
    const subject =
      names.length === 1 ? names[0] : names.length === 2 ? `${names[0]} and ${names[1]}` : `${names.length} stickers`
    return `${subject} ${predicate}.`
  }

  function setSizeMm(dimension, mm) {
    const sticker = selectedSticker
    if (!sticker) return

    let width = sticker.width
    let height = sticker.height

    if (dimension === 'width') {
      width = mm * MM
      if (lockRatio) height = (width * sticker.height) / sticker.width
    } else {
      height = mm * MM
      if (lockRatio) width = (height * sticker.width) / sticker.height
    }

    // Never let a sticker grow beyond the page.
    const fit = Math.min(1, page.width / width, page.height / height)
    width *= fit
    height *= fit

    // Resize around the centre so the sticker stays where it was placed.
    const cx = sticker.x + sticker.width / 2
    const cy = sticker.y + sticker.height / 2

    updateSticker(sticker.id, {
      width,
      height,
      x: clamp(cx - width / 2, 0, page.width - width),
      y: clamp(cy - height / 2, 0, page.height - height),
    })
  }

  function setPositionMm(axis, mm) {
    const sticker = selectedSticker
    if (!sticker) return

    if (axis === 'x') {
      updateSticker(sticker.id, { x: clamp(mm * MM, 0, page.width - sticker.width) })
    } else {
      updateSticker(sticker.id, { y: clamp(mm * MM, 0, page.height - sticker.height) })
    }
  }

  function rotateSticker(rotation) {
    if (!selectedSticker) return
    updateSticker(selectedSticker.id, { rotation: clamp(Number(rotation), -180, 180) })
  }

  // Remove, duplicate and nudge act on every selected sticker
  function deleteSelected() {
    const count = selectedStickers.length
    if (!count) return

    const ids = new Set(selectedStickers.map((sticker) => sticker.id))
    setStickers((current) => current.filter((sticker) => !ids.has(sticker.id)))
    setSelection([])
    setMessage(count === 1 ? 'Sticker removed.' : `${count} stickers removed.`)
  }

  function duplicateSelected() {
    const originals = selectedStickers
    if (!originals.length) return

    const copies = new Map()
    for (const sticker of originals) {
      copies.set(sticker.id, {
        ...sticker,
        id: nextId.current++,
        name: `${sticker.name} copy`,
        x: clamp(sticker.x + 12, 0, page.width - sticker.width),
        y: clamp(sticker.y + 12, 0, page.height - sticker.height),
      })
    }

    // Each copy goes just above its original
    setStickers((current) =>
      current.flatMap((sticker) => (copies.has(sticker.id) ? [sticker, copies.get(sticker.id)] : [sticker])),
    )
    setSelection([...copies.values()].map((copy) => copy.id))
    setMessage(originals.length === 1 ? 'Sticker duplicated.' : `${originals.length} stickers duplicated.`)
  }

  function nudgeSelected(dx, dy) {
    const ids = new Set(selectedStickers.map((sticker) => sticker.id))
    setStickers((current) =>
      current.map((sticker) =>
        ids.has(sticker.id)
          ? {
              ...sticker,
              x: clamp(sticker.x + dx, 0, page.width - sticker.width),
              y: clamp(sticker.y + dy, 0, page.height - sticker.height),
            }
          : sticker,
      ),
    )
  }

  // A group to the front or back, keeping its own stacking order
  function moveGroup(direction) {
    const ids = new Set(selectedStickers.map((sticker) => sticker.id))
    setStickers((current) => {
      const group = current.filter((sticker) => ids.has(sticker.id))
      const rest = current.filter((sticker) => !ids.has(sticker.id))
      return direction === 'front' ? [...rest, ...group] : [...group, ...rest]
    })
  }

  // Stickers later in the array are drawn on top.
  function moveLayer(direction) {
    if (!selectedSticker) return

    setStickers((current) => {
      const index = current.findIndex((item) => item.id === selectedSticker.id)
      const target = {
        forward: Math.min(current.length - 1, index + 1),
        backward: Math.max(0, index - 1),
        front: current.length - 1,
        back: 0,
      }[direction]

      if (target === index) return current
      const next = [...current]
      const [item] = next.splice(index, 1)
      next.splice(target, 0, item)
      return next
    })
  }

  function renderSheet(width, height, background, bleedMm = 0) {
    const canvas = createCanvas(width, height)
    drawPage(canvas, stickers, { page, background, bleedMm })
    return canvas
  }

  // Change paper size / orientation. Stickers keep their printed size and
  // are moved back onto the page if they now fall off it.
  function changePaper(changes) {
    const next = { ...sheet, ...changes }
    // Keep a custom size within the limits (and printable on A4)
    const fixed = clampCustomSize(next.customWidthMm, next.customHeightMm)
    next.customWidthMm = fixed.widthMm
    next.customHeightMm = fixed.heightMm
    const nextPage = getPage(next)
    setSheet(next)
    setStickers((current) => fitStickersToPage(current, nextPage))
    setMessage(
      nextPage.size === 'Custom'
        ? `Custom sheet · ${nextPage.widthMm} × ${nextPage.heightMm} mm (${nextPage.orientation}).`
        : `${nextPage.size} ${nextPage.orientation} · ${nextPage.widthMm} × ${nextPage.heightMm} mm.`,
    )
  }

  function autoArrange() {
    const positions = arrangeStickers(stickers, page)

    if (!positions) {
      setMessage(
        `These stickers don't all fit on ${paperLabel} with ${SAFE_MARGIN_MM} mm margins ` +
          `and ${STICKER_SPACING_MM} mm spacing. Make some smaller or use a larger sheet.`,
      )
      return
    }

    setStickers((current) =>
      current.map((sticker) => ({ ...sticker, ...positions[sticker.id] })),
    )
    setMessage(`Stickers arranged ${STICKER_SPACING_MM} mm apart inside the safe margin.`)
  }

  function exportName(extension, suffix = '') {
    return `stickernest-${page.size.toLowerCase()}-${page.orientation}${suffix}.${extension}`
  }

  async function runTask(task, failure) {
    setBusy(true)
    try {
      await task()
    } catch (error) {
      console.error(error)
      setMessage(error.message ? `${failure} ${error.message}` : failure)
    } finally {
      setBusy(false)
    }
  }

  const bleedNote = page.bleedMm ? ` with ${page.bleedMm} mm bleed` : ''

  async function buildPdf() {
    // JPEG has no transparency, so a transparent sheet prints on white.
    const canvas = renderSheet(page.exportWidth, page.exportHeight, sheet.color, page.bleedMm)
    const cutPaths = sheet.cutline ? sheetCutPaths(stickers, page.bleedMm) : []
    const blob = await pdfSheet({
      canvas,
      widthMm: page.widthMm,
      heightMm: page.heightMm,
      bleedMm: page.bleedMm,
      cutPaths,
    })
    return { blob, cutPaths }
  }

  function exportPdf() {
    return runTask(async () => {
      const { blob, cutPaths } = await buildPdf()
      downloadBlob(blob, exportName('pdf'))
      setMessage(
        `${paperLabel} PDF exported at ${page.widthMm} × ${page.heightMm} mm${bleedNote}` +
          `${cutPaths.length ? ' with a CutContour cutline layer' : ''}. Print at Actual size / 100%.`,
      )
    }, 'PDF export failed.')
  }

  function exportPng() {
    return runTask(async () => {
      const canvas = renderSheet(page.exportWidth, page.exportHeight, sheetBackground, page.bleedMm)
      downloadBlob(await pngWithDpi(canvas, EXPORT_DPI), exportName('png'))

      // The cutline goes in its own file, lined up pixel for pixel.
      if (sheet.cutline) {
        const cutline = renderCutlineCanvas(
          sheetCutPaths(stickers, page.bleedMm),
          page.exportWidth,
          page.exportHeight,
          EXPORT_DPI / 25.4,
        )
        downloadBlob(await pngWithDpi(cutline, EXPORT_DPI), exportName('png', '-cutline'))
      }

      setMessage(
        `${paperLabel} PNG exported at ${EXPORT_DPI} DPI (${page.exportWidth} × ${page.exportHeight} px)` +
          `${bleedNote}${sheet.cutline ? ', plus a separate cutline PNG' : ''}.`,
      )
    }, 'PNG export failed.')
  }

  function downloadSelected() {
    const sticker = selectedSticker
    if (!sticker) return

    return runTask(async () => {
      const blob = await pngWithDpi(renderStickerImage(sticker, EXPORT_SCALE), 300)
      downloadBlob(blob, `${slugify(sticker.name)}.png`)
      setMessage(`${sticker.name} downloaded as a 300 DPI PNG.`)
    }, 'Sticker download failed.')
  }

  function saveToAccount() {
    return runTask(async () => {
      // Upload embedded images once, then store only their URLs in MySQL.
      const uploaded = new Map()
      const items = []

      for (const sticker of stickers) {
        const data = serializeSticker(sticker)
        if (data.kind === 'image' && data.originalUrl.startsWith('data:')) {
          if (!uploaded.has(data.originalUrl)) {
            const blob = await (await fetch(data.originalUrl)).blob()
            uploaded.set(data.originalUrl, await uploadAsset(blob, data.name))
          }
          data.originalUrl = uploaded.get(data.originalUrl)
        }
        items.push(data)
      }

      if (uploaded.size) {
        setStickers((current) =>
          current.map((sticker) =>
            uploaded.has(sticker.originalUrl)
              ? { ...sticker, originalUrl: uploaded.get(sticker.originalUrl) }
              : sticker,
          ),
        )
      }

      const thumbnail = await canvasToBlob(
        renderSheet(page.width / 2, page.height / 2, sheet.color),
        'image/jpeg',
        0.8,
      )

      const design = await saveDesign({
        id: currentDesign?.id,
        title: designTitle.trim() || 'Untitled sheet',
        data: { version: DRAFT_VERSION, sheet, stickers: items },
        thumbnail,
      })

      setCurrentDesign({ id: design.id, title: design.title })
      setDesigns(await listDesigns())
      setMessage(`"${design.title}" saved to your account.`)
    }, 'Could not save to your account.')
  }

  function openDesign(id) {
    return runTask(async () => {
      const design = await getDesign(id)
      await applyDraft(design.data)
      setCurrentDesign({ id: design.id, title: design.title })
      setDesignTitle(design.title)
      setMessage(`"${design.title}" opened.`)
    }, 'Could not open that design.')
  }

  function removeDesign(design) {
    if (!window.confirm(`Delete "${design.title}" from your account?`)) return

    return runTask(async () => {
      await deleteDesign(design.id)
      if (currentDesign?.id === design.id) setCurrentDesign(null)
      setDesigns((current) => current.filter((item) => item.id !== design.id))
      setMessage(`"${design.title}" deleted.`)
    }, 'Could not delete that design.')
  }

  // "Open in Studio" from My Collection on the profile links to
  // /studio/?design=<id>: open that sheet once the account is known, then
  // tidy the address so a reload doesn't reopen it over new work
  const requestedDesign = useRef(new URLSearchParams(window.location.search).get('design'))
  useEffect(() => {
    const id = Number(requestedDesign.current)
    if (!user || !id) return
    requestedDesign.current = null
    window.history.replaceState(null, '', window.location.pathname)
    openDesign(id)
    // openDesign is recreated each render; this should run once per user load
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])

  // "Open print file in Studio" on an admin order links to
  // /studio/?order_sheet=<order item id>: load the sheet as it was ordered
  const requestedOrderSheet = useRef(new URLSearchParams(window.location.search).get('order_sheet'))
  useEffect(() => {
    const id = Number(requestedOrderSheet.current)
    if (!user || !id) return
    requestedOrderSheet.current = null
    window.history.replaceState(null, '', window.location.pathname)
    runTask(async () => {
      const ordered = await getOrderSheet(id)
      await applyDraft(ordered.data)
      setCurrentDesign(null)
      setDesignTitle(`Order SN-${ordered.order_id} print`)
      setMessage(
        `Order SN-${ordered.order_id}: ${ordered.paper_size} sheet × ${ordered.quantity}. ` +
          'Use Download › PDF to print it.',
      )
    }, 'Could not open that order sheet.')
    // runTask and applyDraft are recreated each render; run once per user load
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])

  // "Add to Studio" in the Effects booth uploads photos to the library, then
  // links to /studio/?library_images=<id,id,…>: place those images on the
  // sheet, in that order
  const requestedLibraryImages = useRef(
    new URLSearchParams(window.location.search).get('library_images'),
  )
  const requestedCaptions = useRef(
    parseBoothCaptions(new URLSearchParams(window.location.search).get('captions')),
  )
  useEffect(() => {
    const ids = (requestedLibraryImages.current ?? '').split(',').map(Number).filter(Boolean)
    if (!user || !ids.length) return
    requestedLibraryImages.current = null
    window.history.replaceState(null, '', window.location.pathname)
    getLibrary()
      .then((library) => {
        const byId = new Map(library.images.map((image) => [image.id, image]))
        const images = ids.map((id) => byId.get(id)).filter(Boolean)
        if (images.length) addLibraryImages(images, requestedCaptions.current)
        else setMessage('Those booth photos are no longer in your library.')
      })
      .catch((error) => setMessage(error.message))
    // addLibraryImages is recreated each render; run once per user load
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])

  // Hand the rendered sticker to the Flask Create Sticker form, where the
  // artist sets its name, price and category.
  function sellSelected() {
    const sticker = selectedSticker
    if (!sticker) return

    return runTask(async () => {
      try {
        writeLocalDraft(stickers, sheet)
      } catch (error) {
        console.error('Could not save draft before leaving:', error)
      }

      const image = await pngWithDpi(renderStickerImage(sticker, EXPORT_SCALE), 300)
      const url = await uploadAsset(image, 'sticker.png')
      const name =
        sticker.kind === 'text'
          ? sticker.text.content.split('\n')[0]
          : sticker.name.replace(/\.[a-z0-9]+$/i, '')

      const params = new URLSearchParams({
        studio_asset: url.replace(/^\/static\/uploads\//, ''),
        name: name.trim().slice(0, 100),
      })
      window.location.href = `${FLASK_URL}/create-sticker?${params}`
    }, 'Could not send this sticker to Create Sticker.')
  }

  // Autosave the draft to localStorage one second after the last change.
  useEffect(() => {
    if (stickers.length === 0) return

    const timer = setTimeout(() => {
      try {
        writeLocalDraft(stickers, sheet)
      } catch (error) {
        console.error('StickerNest auto-save failed:', error)
      }
    }, 1000)

    return () => clearTimeout(timer)
  }, [stickers, sheet])

  // Keyboard shortcuts for the selected sticker(s).
  useEffect(() => {
    function handleKey(event) {
      if (event.key === 'Escape' && contextMenu) {
        setContextMenu(null)
        return
      }
      if (event.target.closest?.('input, textarea, select')) return

      const plainKey = !event.ctrlKey && !event.metaKey && !event.altKey

      // Ctrl+A selects every sticker; Escape clears the selection
      if (event.key.toLowerCase() === 'a' && (event.ctrlKey || event.metaKey) && stickers.length) {
        event.preventDefault()
        selectAll()
        return
      }
      // B: remove background · C: cutline (on the selected stickers)
      if (plainKey && event.key.toLowerCase() === 'b') {
        event.preventDefault()
        toggleBackgrounds()
        return
      }
      if (plainKey && event.key.toLowerCase() === 'c') {
        event.preventDefault()
        toggleCutlines()
        return
      }
      if (!selectedStickers.length) return
      if (event.key === 'Escape') {
        setSelection([])
        return
      }

      const step = event.shiftKey ? 10 : 1
      const nudges = {
        ArrowLeft: [-step, 0],
        ArrowRight: [step, 0],
        ArrowUp: [0, -step],
        ArrowDown: [0, step],
      }

      if (nudges[event.key]) {
        event.preventDefault()
        const [dx, dy] = nudges[event.key]
        nudgeSelected(dx, dy)
      } else if (event.key === 'Delete' || event.key === 'Backspace') {
        event.preventDefault()
        deleteSelected()
      } else if (event.key.toLowerCase() === 'd' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault()
        duplicateSelected()
      }
    }

    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  })

  const sticker = selectedSticker
  const hasImageSelected = selectedStickers.some((item) => item.kind === 'image')
  const noun = (n) => `${n} sticker${n === 1 ? '' : 's'}`

  // Runs a context-menu action, then closes the menu
  const runMenu = (action) => {
    setContextMenu(null)
    action()
  }

  // ---------- Slide-out panels ----------

  function panelHeader(title, icon) {
    return (
      <header className="side-panel-head">
        <h2>
          <i className={icon} aria-hidden="true"></i> {title}
        </h2>
        <button type="button" className="side-panel-close" onClick={closePanel} aria-label={`Close ${title}`}>
          <i className="fa-solid fa-xmark" aria-hidden="true"></i>
        </button>
      </header>
    )
  }

  // Text controls for the selected text sticker
  function textEditor() {
    if (sticker?.kind !== 'text') return null
    return (
      <div className="text-editor">
        <p className="text-editor-title">
          <i className="fa-solid fa-pen" aria-hidden="true"></i> Selected text
        </p>
        <textarea
          className="text-input"
          rows={3}
          value={sticker.text.content}
          onChange={(event) => updateText({ content: event.target.value })}
          aria-label="Sticker text"
        />

        <label className="field-label" htmlFor="text-font">Font</label>
        <select
          id="text-font"
          className="text-input"
          value={sticker.text.font}
          onChange={(event) => updateText({ font: event.target.value })}
        >
          {TEXT_FONTS.map((font) => (
            <option key={font} value={font}>{font}</option>
          ))}
        </select>

        <ColorField label="Colour" value={sticker.text.color} onChange={(color) => updateText({ color })} />

        <div className="segmented">
          {['left', 'center', 'right'].map((align) => (
            <button
              key={align}
              className={sticker.text.align === align ? 'selected' : ''}
              onClick={() => updateText({ align })}
            >
              {align}
            </button>
          ))}
        </div>

        <div className="check-pair">
          <Toggle label="Bold" checked={sticker.text.bold} onChange={(bold) => updateText({ bold })} />
          <Toggle label="Italic" checked={sticker.text.italic} onChange={(italic) => updateText({ italic })} />
        </div>
      </div>
    )
  }

  function textPanel() {
    return (
      <>
        {panelHeader('Text', 'fa-solid fa-font')}
        <div className="side-panel-body">
          <button type="button" className="primary-button full-button add-text-box" onClick={() => addText()} disabled={busy}>
            <i className="fa-solid fa-t" aria-hidden="true"></i> Add a text box
          </button>

          {textEditor()}

          <h3 className="side-panel-label">Default text styles</h3>
          <div className="text-presets">
            <button
              type="button"
              className="text-preset text-preset-heading"
              onClick={() => addText({ content: 'Add a heading', font: 'Outfit', bold: true, color: '#493326', widthMm: 100 })}
            >
              Add a heading
            </button>
            <button
              type="button"
              className="text-preset text-preset-sub"
              onClick={() => addText({ content: 'Add a subheading', font: 'DM Sans', bold: true, color: '#493326', widthMm: 80 })}
            >
              Add a subheading
            </button>
            <button
              type="button"
              className="text-preset text-preset-body"
              onClick={() => addText({ content: 'Add a little bit of body text', font: 'DM Sans', color: '#493326', widthMm: 90 })}
            >
              Add a little bit of body text
            </button>
          </div>

          <h3 className="side-panel-label">Font styles</h3>
          <div className="font-grid">
            {TEXT_FONTS.map((font) => (
              <button
                key={font}
                type="button"
                className="font-tile"
                style={{ fontFamily: `"${font}"` }}
                onClick={() => addText({ content: 'Sticker', font })}
                title={`Add text in ${font}`}
              >
                Sticker
                <small>{font}</small>
              </button>
            ))}
          </div>
        </div>
      </>
    )
  }

  function editPanel() {
    return (
      <>
        {panelHeader(
          selectedStickers.length > 1 ? `Edit ${noun(selectedStickers.length)}` : 'Edit sticker',
          'fa-solid fa-sliders',
        )}
        <div className="side-panel-body">
          {sticker ? (
            // Keyed so field drafts reset when a different sticker is selected.
            <Fragment key={sticker.id}>
              {textEditor()}

              <PropertySection
                number="01"
                title="Size & position"
                open={openSection === 'Size & position'}
                onToggle={() => toggleSection('Size & position')}
              >
                <div className="number-grid">
                  <NumberField label="Width" value={sticker.width / MM} min={3} max={page.widthMm} suffix="mm"
                    onCommit={(mm) => setSizeMm('width', mm)} />
                  <NumberField label="Height" value={sticker.height / MM} min={3} max={page.heightMm} suffix="mm"
                    onCommit={(mm) => setSizeMm('height', mm)} />
                  <NumberField label="X" value={sticker.x / MM} min={0} max={page.widthMm} suffix="mm"
                    onCommit={(mm) => setPositionMm('x', mm)} />
                  <NumberField label="Y" value={sticker.y / MM} min={0} max={page.heightMm} suffix="mm"
                    onCommit={(mm) => setPositionMm('y', mm)} />
                </div>

                <Toggle label="Lock aspect ratio" checked={lockRatio} onChange={setLockRatio} />

                <RangeField
                  label="Width"
                  display={`${round1(sticker.width / MM)} mm`}
                  min={5}
                  max={page.widthMm}
                  step={0.5}
                  value={clamp(round1(sticker.width / MM), 5, page.widthMm)}
                  onChange={(mm) => setSizeMm('width', mm)}
                />

                <RangeField
                  label="Rotation"
                  display={`${sticker.rotation}°`}
                  min={-180}
                  max={180}
                  step={1}
                  value={sticker.rotation}
                  onChange={rotateSticker}
                />
              </PropertySection>

              {sticker.kind !== 'text' && (
                <PropertySection
                  number="02"
                  title="Cut-out"
                  open={openSection === 'Cut-out'}
                  onToggle={() => toggleSection('Cut-out')}
                >
                  <Toggle
                    label="Remove background (B)"
                    checked={sticker.cutout.enabled}
                    onChange={(enabled) => applyCutout(sticker.id, { ...sticker.cutout, enabled })}
                  />
                  {sticker.cutout.enabled && (
                    <RangeField
                      label="Tolerance"
                      display={sticker.cutout.tolerance}
                      min={5}
                      max={150}
                      step={1}
                      value={sticker.cutout.tolerance}
                      onChange={changeTolerance}
                    />
                  )}
                  <p className="small-note">
                    Works best on artwork with a plain, even background. Edges are trimmed so
                    outlines follow the shape.
                  </p>
                </PropertySection>
              )}

              <PropertySection
                number={sticker.kind === 'text' ? '02' : '03'}
                title="Outline"
                open={openSection === 'Outline'}
                onToggle={() => toggleSection('Outline')}
              >
                <Toggle
                  label="Die-cut outline / cutline (C)"
                  checked={sticker.outline.enabled}
                  onChange={(enabled) => updateEffect('outline', { enabled })}
                />
                {sticker.outline.enabled && (
                  <>
                    <RangeField
                      label="Thickness"
                      display={`${sticker.outline.width} mm`}
                      min={0.5}
                      max={8}
                      step={0.5}
                      value={sticker.outline.width}
                      onChange={(width) => updateEffect('outline', { width })}
                    />
                    <ColorField
                      label="Colour"
                      value={sticker.outline.color}
                      onChange={(color) => updateEffect('outline', { color })}
                    />
                  </>
                )}
              </PropertySection>

              <PropertySection
                number={sticker.kind === 'text' ? '03' : '04'}
                title="Shadow"
                open={openSection === 'Shadow'}
                onToggle={() => toggleSection('Shadow')}
              >
                <Toggle
                  label="Drop shadow"
                  checked={sticker.shadow.enabled}
                  onChange={(enabled) => updateEffect('shadow', { enabled })}
                />
                {sticker.shadow.enabled && (
                  <>
                    <RangeField label="Blur" display={`${sticker.shadow.blur} mm`} min={0} max={8} step={0.25}
                      value={sticker.shadow.blur} onChange={(blur) => updateEffect('shadow', { blur })} />
                    <RangeField label="Offset X" display={`${sticker.shadow.offsetX} mm`} min={-5} max={5} step={0.1}
                      value={sticker.shadow.offsetX} onChange={(offsetX) => updateEffect('shadow', { offsetX })} />
                    <RangeField label="Offset Y" display={`${sticker.shadow.offsetY} mm`} min={-5} max={5} step={0.1}
                      value={sticker.shadow.offsetY} onChange={(offsetY) => updateEffect('shadow', { offsetY })} />
                    <RangeField label="Opacity" display={`${Math.round(sticker.shadow.opacity * 100)}%`} min={0.05}
                      max={1} step={0.05} value={sticker.shadow.opacity}
                      onChange={(opacity) => updateEffect('shadow', { opacity })} />
                    <ColorField label="Colour" value={sticker.shadow.color}
                      onChange={(color) => updateEffect('shadow', { color })} />
                  </>
                )}
              </PropertySection>

              <PropertySection
                number={sticker.kind === 'text' ? '04' : '05'}
                title="Background"
                open={openSection === 'Background'}
                onToggle={() => toggleSection('Background')}
              >
                <div className="segmented">
                  {['none', 'rect', 'rounded', 'circle'].map((shape) => (
                    <button
                      key={shape}
                      className={sticker.backdrop.shape === shape ? 'selected' : ''}
                      onClick={() => updateEffect('backdrop', { shape })}
                    >
                      {shape}
                    </button>
                  ))}
                </div>
                {sticker.backdrop.shape !== 'none' && (
                  <>
                    <RangeField label="Padding" display={`${sticker.backdrop.padding} mm`} min={0} max={15} step={0.5}
                      value={sticker.backdrop.padding} onChange={(padding) => updateEffect('backdrop', { padding })} />
                    <ColorField label="Colour" value={sticker.backdrop.color}
                      onChange={(color) => updateEffect('backdrop', { color })} />
                  </>
                )}
              </PropertySection>

              <PropertySection
                number={sticker.kind === 'text' ? '05' : '06'}
                title="Arrange & export"
                open={openSection === 'Arrange & export'}
                onToggle={() => toggleSection('Arrange & export')}
              >
                <p className="selected-name">
                  {sticker.name} · layer {selectedIndex + 1} of {stickers.length}
                </p>
                <div className="tool-grid">
                  <button className="secondary-button" onClick={() => moveLayer('forward')}
                    disabled={selectedIndex === stickers.length - 1}>Forward</button>
                  <button className="secondary-button" onClick={() => moveLayer('backward')}
                    disabled={selectedIndex === 0}>Backward</button>
                  <button className="secondary-button" onClick={() => moveLayer('front')}
                    disabled={selectedIndex === stickers.length - 1}>To front</button>
                  <button className="secondary-button" onClick={() => moveLayer('back')}
                    disabled={selectedIndex === 0}>To back</button>
                  <button className="secondary-button" onClick={duplicateSelected}>Duplicate</button>
                  <button className="secondary-button" onClick={downloadSelected} disabled={busy}>Download PNG</button>
                </div>
                <button className="secondary-button full-button" onClick={deleteSelected}>
                  Remove this sticker
                </button>
              </PropertySection>

              {user?.role === 'artist' && (
                <PropertySection
                  number={sticker.kind === 'text' ? '06' : '07'}
                  title="Sell in the shop"
                  open={openSection === 'Sell in the shop'}
                  onToggle={() => toggleSection('Sell in the shop')}
                >
                  <p className="small-note">
                    Send this sticker to Create Sticker to set its name, price and category. Your
                    sheet is saved as a draft first.
                  </p>
                  <button className="primary-button full-button" onClick={sellSelected} disabled={busy}>
                    Sell this sticker
                  </button>
                  <p className="small-note">
                    Already have a finished image?{' '}
                    <a href={`${FLASK_URL}/create-sticker`}>Upload it directly</a>
                  </p>
                </PropertySection>
              )}
            </Fragment>
          ) : selectedStickers.length > 1 ? (
            <div className="group-selection">
              <p className="group-count">
                <i className="fa-solid fa-object-group" aria-hidden="true"></i>
                <strong>{noun(selectedStickers.length)} selected</strong>
              </p>
              <p className="small-note">
                Drag any of them to move the group. Shift- or Ctrl-click a sticker to add or remove
                it, or drag a box on an empty part of the sheet.
              </p>
              <div className="tool-grid">
                <button className="secondary-button" onClick={duplicateSelected}>
                  <i className="fa-regular fa-copy" aria-hidden="true"></i> Duplicate all
                </button>
                <button className="secondary-button" onClick={deleteSelected}>
                  <i className="fa-regular fa-trash-can" aria-hidden="true"></i> Remove all
                </button>
                <button className="secondary-button" onClick={() => moveGroup('front')}>To front</button>
                <button className="secondary-button" onClick={() => moveGroup('back')}>To back</button>
                <button className="secondary-button" onClick={toggleBackgrounds} disabled={!hasImageSelected}>
                  <i className="fa-solid fa-eraser" aria-hidden="true"></i> Backgrounds <kbd>B</kbd>
                </button>
                <button className="secondary-button" onClick={toggleCutlines}>
                  <i className="fa-solid fa-scissors" aria-hidden="true"></i> Cutlines <kbd>C</kbd>
                </button>
              </div>
              <button className="secondary-button full-button" onClick={() => setSelection([])}>
                Clear selection
              </button>
            </div>
          ) : (
            <div className="empty-selection">
              <StickerPair />
              <h3>No sticker selected</h3>
              <p>Click a sticker on the sheet to edit it, or right-click for quick actions.</p>
            </div>
          )}
        </div>
      </>
    )
  }

  function sheetPanel() {
    return (
      <>
        {panelHeader('Sheet', 'fa-regular fa-file')}
        <div className="side-panel-body">
          <h3 className="side-panel-label">Paper size</h3>
          <div className="segmented paper-sizes">
            {[...Object.keys(PAPER_SIZES), 'Custom'].map((size) => (
              <button
                key={size}
                className={page.size === size ? 'selected' : ''}
                onClick={() => changePaper({ size })}
              >
                {size}
              </button>
            ))}
          </div>

          {page.size === 'Custom' && (
            // Custom sheet: width × height as a portrait sheet
            <div className="custom-size">
              <div className="number-grid">
                <NumberField
                  label="Width"
                  value={sheet.customWidthMm}
                  min={CUSTOM_MIN_MM}
                  max={CUSTOM_MAX_MM}
                  step={1}
                  suffix="mm"
                  onCommit={(mm) => changePaper({ customWidthMm: mm })}
                />
                <NumberField
                  label="Height"
                  value={sheet.customHeightMm}
                  min={CUSTOM_MIN_MM}
                  max={CUSTOM_MAX_MM}
                  step={1}
                  suffix="mm"
                  onCommit={(mm) => changePaper({ customHeightMm: mm })}
                />
              </div>
              <p className="small-note">
                {CUSTOM_MIN_MM}–{CUSTOM_MAX_MM} mm a side; it must fit on A4, so the shorter side
                is at most {CUSTOM_MAX_SHORT_MM} mm. Prints are priced as the smallest standard sheet
                it fits on.
              </p>
            </div>
          )}

          <h3 className="side-panel-label">Orientation</h3>
          <div className="orientation-pick">
            {['portrait', 'landscape'].map((orientation) => (
              <button
                key={orientation}
                type="button"
                className={`orientation-tile ${orientation}${page.orientation === orientation ? ' selected' : ''}`}
                onClick={() => changePaper({ orientation })}
                aria-pressed={page.orientation === orientation}
              >
                <span className="orientation-shape" aria-hidden="true"></span>
                {orientation === 'portrait' ? 'Portrait' : 'Landscape'}
              </button>
            ))}
          </div>

          <h3 className="side-panel-label">Sheet options</h3>
          <ColorField label="Sheet background" value={sheet.color} onChange={(color) => setSheet({ ...sheet, color })} />
          <Toggle label="Transparent background (PNG only)" checked={sheet.transparent}
            onChange={(transparent) => setSheet({ ...sheet, transparent })} />
          <Toggle label={`Add ${BLEED_MM} mm bleed to exports`} checked={sheet.bleed}
            onChange={(bleed) => setSheet({ ...sheet, bleed })} />
          <Toggle label="Export cutline layer" checked={sheet.cutline}
            onChange={(cutline) => setSheet({ ...sheet, cutline })} />

          <div className="info-row">
            <span>Size</span>
            <strong>{page.widthMm} × {page.heightMm} mm</strong>
          </div>
          <div className="info-row">
            <span>Export</span>
            <strong>
              {page.exportWidth} × {page.exportHeight} px · {EXPORT_DPI} DPI
              {page.bleedMm ? ` · incl. ${page.bleedMm} mm bleed` : ''}
            </strong>
          </div>
          <div className="info-row">
            <span>Safe margin · spacing</span>
            <strong>{SAFE_MARGIN_MM} mm · {STICKER_SPACING_MM} mm</strong>
          </div>
          <p className="small-note">
            Keep stickers inside the dashed {SAFE_MARGIN_MM} mm safe margin and at least{' '}
            {STICKER_SPACING_MM} mm apart for cutting. The cutline traces each sticker&apos;s edge: a
            “CutContour” layer in the PDF, a second file with PNG.
          </p>

          <button className="secondary-button full-button" onClick={autoArrange} disabled={!stickers.length || busy}>
            <i className="fa-solid fa-table-cells-large" aria-hidden="true"></i> Auto-arrange stickers
          </button>
          <button className="secondary-button full-button danger-button" onClick={resetSheet} disabled={!stickers.length}>
            <i className="fa-solid fa-rotate-left" aria-hidden="true"></i> Clear sheet
          </button>
        </div>
      </>
    )
  }

  function projectsPanel() {
    return (
      <>
        {panelHeader('Projects', 'fa-regular fa-folder')}
        <div className="side-panel-body">
          {user === undefined && <p className="small-note">Checking your account…</p>}

          {user === null && (
            <p className="small-note">
              {apiOffline
                ? 'The StickerNest server is not reachable, so designs can only be saved on this device.'
                : 'Log in to save sheets to your StickerNest account and open them on any device.'}{' '}
              {!apiOffline && <a href={`${FLASK_URL}/login`}>Log in</a>}
            </p>
          )}

          {user && (
            <>
              <label className="field-label" htmlFor="design-title">Sheet name</label>
              <label className="title-field">
                <Sparkle size={20} filled />
                <input
                  id="design-title"
                  value={designTitle}
                  maxLength={120}
                  onChange={(event) => setDesignTitle(event.target.value)}
                />
                <i className="fa-solid fa-pen" aria-hidden="true"></i>
              </label>
              {currentDesign && <p className="small-note">Editing “{currentDesign.title}”.</p>}

              <button className="primary-button full-button" onClick={saveToAccount} disabled={busy || !stickers.length}>
                <i className="fa-solid fa-cloud-arrow-up" aria-hidden="true"></i>{' '}
                {currentDesign ? 'Update saved sheet' : 'Save to account'}
              </button>
              {currentDesign && (
                <button className="secondary-button full-button" onClick={() => setCurrentDesign(null)}>
                  Save as a new sheet instead
                </button>
              )}

              <h3 className="side-panel-label">Your saved sheets</h3>
              {designs.length ? (
                <ul className="design-list">
                  {designs.map((design) => (
                    <li key={design.id}>
                      {design.thumbnail_url ? <img src={design.thumbnail_url} alt="" /> : <span className="design-thumb" />}
                      <div>
                        <strong>{design.title}</strong>
                        <small>{new Date(design.updated_at).toLocaleString()}</small>
                      </div>
                      <button className="secondary-button" onClick={() => openDesign(design.id)} disabled={busy}>
                        Open
                      </button>
                      <button className="secondary-button" onClick={() => removeDesign(design)} disabled={busy}
                        aria-label={`Delete ${design.title}`}>
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="small-note">No saved sheets yet.</p>
              )}
            </>
          )}

          <h3 className="side-panel-label">On this device</h3>
          <div className="tool-grid">
            <button className="secondary-button" onClick={saveDraft} disabled={busy}>
              <i className="fa-regular fa-floppy-disk" aria-hidden="true"></i> Save draft
            </button>
            <button className="secondary-button" onClick={resumeDraft} disabled={busy}>
              <i className="fa-solid fa-clock-rotate-left" aria-hidden="true"></i> Resume draft
            </button>
          </div>
        </div>
      </>
    )
  }

  const panels = { text: textPanel, edit: editPanel, sheet: sheetPanel, projects: projectsPanel }

  // ---------- Right-click menu ----------

  function contextMenuView() {
    if (!contextMenu) return null
    const width = 250
    const height = contextMenu.onSticker ? 360 : 420
    const left = Math.min(contextMenu.x, window.innerWidth - width - 8)
    const top = Math.min(contextMenu.y, window.innerHeight - height - 8)
    const flip = left + width * 2 > window.innerWidth

    return (
      <div className="ctx-layer" onMouseDown={() => setContextMenu(null)} onContextMenu={(event) => {
        event.preventDefault()
        setContextMenu(null)
      }}>
        <ul
          className={`ctx-menu${flip ? ' flip' : ''}`}
          role="menu"
          style={{ left, top: Math.max(8, top) }}
          onMouseDown={(event) => event.stopPropagation()}
        >
          {contextMenu.onSticker ? (
            <>
              <li className="ctx-title">
                {selectedStickers.length > 1 ? noun(selectedStickers.length) : selectedStickers[0]?.name}
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => setPanel('edit'))}>
                  <i className="fa-solid fa-sliders"></i> {selectedStickers.length > 1 ? 'Edit group' : 'Edit sticker'}
                </button>
              </li>
              {sticker?.kind === 'text' && (
                <li>
                  <button role="menuitem" onClick={() => runMenu(() => setPanel('text'))}>
                    <i className="fa-solid fa-font"></i> Edit text
                  </button>
                </li>
              )}
              <li>
                <button role="menuitem" onClick={() => runMenu(duplicateSelected)}>
                  <i className="fa-regular fa-copy"></i> Duplicate <kbd>Ctrl+D</kbd>
                </button>
              </li>
              <li>
                <button role="menuitem" className="ctx-danger" onClick={() => runMenu(deleteSelected)}>
                  <i className="fa-regular fa-trash-can"></i> Delete <kbd>Del</kbd>
                </button>
              </li>
              <li className="ctx-sep" role="separator"></li>
              <li>
                <button role="menuitem" onClick={() => runMenu(toggleBackgrounds)} disabled={!hasImageSelected}>
                  <i className="fa-solid fa-eraser"></i>
                  {hasImageSelected && selectedStickers.filter((s) => s.kind === 'image').every((s) => s.cutout.enabled)
                    ? 'Restore background'
                    : 'Remove background'}{' '}
                  <kbd>B</kbd>
                </button>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(toggleCutlines)}>
                  <i className="fa-solid fa-scissors"></i>
                  {selectedStickers.every((s) => s.outline.enabled) ? 'Remove cutline' : 'Add cutline'} <kbd>C</kbd>
                </button>
              </li>
              <li className="ctx-sep" role="separator"></li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => moveGroup('front'))}>
                  <i className="fa-solid fa-arrow-up"></i> Bring to front
                </button>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => moveGroup('back'))}>
                  <i className="fa-solid fa-arrow-down"></i> Send to back
                </button>
              </li>
              {sticker && (
                <li>
                  <button role="menuitem" onClick={() => runMenu(downloadSelected)} disabled={busy}>
                    <i className="fa-solid fa-download"></i> Download PNG
                  </button>
                </li>
              )}
              <li className="ctx-sep" role="separator"></li>
              <li>
                <button role="menuitem" onClick={() => runMenu(selectAll)}>
                  <i className="fa-solid fa-object-group"></i> Select all <kbd>Ctrl+A</kbd>
                </button>
              </li>
            </>
          ) : (
            <>
              <li className="ctx-title">{page.label} sheet</li>
              <li className="ctx-sub">
                <button role="menuitem" aria-haspopup="true">
                  <i className="fa-regular fa-file"></i> Paper size <span className="ctx-value">{page.size}</span>
                  <i className="fa-solid fa-chevron-right ctx-arrow"></i>
                </button>
                <ul className="ctx-menu ctx-submenu" role="menu">
                  {Object.keys(PAPER_SIZES).map((size) => (
                    <li key={size}>
                      <button role="menuitemradio" aria-checked={page.size === size}
                        onClick={() => runMenu(() => changePaper({ size }))}>
                        <i className={page.size === size ? 'fa-solid fa-check' : 'ctx-blank'}></i> {size}
                      </button>
                    </li>
                  ))}
                  <li>
                    <button role="menuitemradio" aria-checked={page.size === 'Custom'}
                      onClick={() => runMenu(() => { changePaper({ size: 'Custom' }); setPanel('sheet') })}>
                      <i className={page.size === 'Custom' ? 'fa-solid fa-check' : 'ctx-blank'}></i> Custom…
                    </button>
                  </li>
                </ul>
              </li>
              <li className="ctx-sub">
                <button role="menuitem" aria-haspopup="true">
                  <i className="fa-solid fa-rotate"></i> Orientation
                  <span className="ctx-value">{page.orientation === 'portrait' ? 'Portrait' : 'Landscape'}</span>
                  <i className="fa-solid fa-chevron-right ctx-arrow"></i>
                </button>
                <ul className="ctx-menu ctx-submenu" role="menu">
                  {['portrait', 'landscape'].map((orientation) => (
                    <li key={orientation}>
                      <button role="menuitemradio" aria-checked={page.orientation === orientation}
                        onClick={() => runMenu(() => changePaper({ orientation }))}>
                        <i className={page.orientation === orientation ? 'fa-solid fa-check' : 'ctx-blank'}></i>{' '}
                        {orientation === 'portrait' ? 'Portrait' : 'Landscape'}
                      </button>
                    </li>
                  ))}
                </ul>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => setPanel('sheet'))}>
                  <i className="fa-solid fa-palette"></i> Background & options…
                </button>
              </li>
              <li className="ctx-sep" role="separator"></li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => fileInputRef.current?.click())}>
                  <i className="fa-regular fa-image"></i> Upload images
                </button>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => addText())}>
                  <i className="fa-solid fa-font"></i> Add text
                </button>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(() => setPanel('library'))}>
                  <i className="fa-regular fa-folder-open"></i> Open library
                </button>
              </li>
              <li className="ctx-sep" role="separator"></li>
              <li>
                <button role="menuitem" onClick={() => runMenu(autoArrange)} disabled={!stickers.length}>
                  <i className="fa-solid fa-table-cells-large"></i> Auto-arrange
                </button>
              </li>
              <li>
                <button role="menuitem" onClick={() => runMenu(selectAll)} disabled={!stickers.length}>
                  <i className="fa-solid fa-object-group"></i> Select all <kbd>Ctrl+A</kbd>
                </button>
              </li>
              <li>
                <button role="menuitem" className="ctx-danger" onClick={() => runMenu(resetSheet)} disabled={!stickers.length}>
                  <i className="fa-solid fa-rotate-left"></i> Clear sheet
                </button>
              </li>
            </>
          )}
        </ul>
      </div>
    )
  }

  const railItems = [
    { key: 'library', label: 'Library', icon: 'fa-regular fa-folder-open' },
    { key: 'text', label: 'Text', icon: 'fa-solid fa-font' },
    { key: 'edit', label: 'Edit', icon: 'fa-solid fa-sliders' },
    { key: 'sheet', label: 'Sheet', icon: 'fa-regular fa-file' },
    { key: 'projects', label: 'Projects', icon: 'fa-regular fa-folder' },
  ]

  return (
    <div className="studio-app">
      <header className="topbar">
        {/* Same logo as the shop navbar (templates/components/navbar.html) */}
        <a className="brand" href={`${FLASK_URL}/`} aria-label="StickerNest home">
          Sticker<span className="brand-accent">Nest</span>
          <i className="fa-solid fa-hand-holding-heart brand-icon" aria-hidden="true"></i>
        </a>


        <div className="topbar-end">
          {user && (
            <button type="button" className="topbar-button topbar-icon" onClick={saveToAccount}
              disabled={busy || !stickers.length}
              title={currentDesign ? 'Save (update the saved sheet)' : 'Save to your account'}
              aria-label={currentDesign ? 'Save: update the saved sheet' : 'Save to your account'}>
              <i className="fa-solid fa-cloud-arrow-up" aria-hidden="true"></i>
            </button>
          )}
          <div className="sheet-options print-options" ref={printMenuRef}>
            <button
              type="button"
              className="topbar-button topbar-primary topbar-icon"
              aria-haspopup="true"
              aria-expanded={printMenuOpen}
              title="Download (PDF or PNG)"
              aria-label="Download"
              onClick={() => setPrintMenuOpen((open) => !open)}
            >
              <i className="fa-solid fa-download" aria-hidden="true"></i>
            </button>
            {printMenuOpen && (
              <div className="sheet-options-panel menu-panel download-menu" role="menu">
                <button type="button" role="menuitem" disabled={!stickers.length || busy}
                  onClick={() => { setPrintMenuOpen(false); exportPdf() }}>
                  <i className="fa-solid fa-file-pdf" aria-hidden="true"></i> PDF (print)
                </button>
                <button type="button" role="menuitem" disabled={!stickers.length || busy}
                  onClick={() => { setPrintMenuOpen(false); exportPng() }}>
                  <i className="fa-regular fa-image" aria-hidden="true"></i> PNG image
                </button>
              </div>
            )}
          </div>
          <a className="cart-link" href={`${FLASK_URL}/cart`} aria-label="Cart">
            <i className="fa-solid fa-cart-shopping" aria-hidden="true"></i>
          </a>
          <ProfileMenu user={user} />
        </div>
      </header>

      <h1 className="visually-hidden">StickerNest Print Studio</h1>

      <div className="studio-body">
        {/* Tools down the left edge; each opens its panel beside the rail */}
        <nav className="tool-rail" aria-label="Tools">
          <button type="button" onClick={() => fileInputRef.current?.click()} disabled={busy}>
            <i className="fa-solid fa-cloud-arrow-up" aria-hidden="true"></i>
            <span>Upload</span>
          </button>
          {railItems.map((item) => (
            <button
              key={item.key}
              type="button"
              className={panel === item.key ? 'active' : ''}
              onClick={() => togglePanel(item.key)}
              aria-expanded={panel === item.key}
              aria-controls={item.key === 'library' ? 'library-panel' : 'side-panel'}
            >
              <i className={item.icon} aria-hidden="true"></i>
              <span>{item.label}</span>
            </button>
          ))}
          <span className="rail-divider" aria-hidden="true" />
          <button type="button" onClick={selectAll} disabled={!stickers.length} title="Select all stickers (Ctrl+A)">
            <i className="fa-solid fa-object-group" aria-hidden="true"></i>
            <span>Select All</span>
          </button>
        </nav>

        {panel === 'library' && (
          <LibraryPanel
            user={user}
            apiOffline={apiOffline}
            busy={busy}
            onAddToSheet={addLibraryImages}
            onClose={closePanel}
          />
        )}
        {panels[panel] && (
          <aside id="side-panel" className="side-panel" aria-label={panel}>
            {panels[panel]()}
          </aside>
        )}

        <main className="canvas-area">
          <section className="sheet-panel" onContextMenu={(event) => event.target === event.currentTarget && handleContextMenu(event)}>
            <div className="sheet-stage">
              <div
                className={`a5-paper ${page.orientation} ${sheet.transparent ? 'transparent' : ''}`}
                style={{ '--paper-ratio': page.widthMm / page.heightMm }}
              >
                <canvas
                  ref={canvasRef}
                  width={page.width * PREVIEW_SCALE}
                  height={page.height * PREVIEW_SCALE}
                  onPointerDown={handlePointerDown}
                  onPointerMove={handlePointerMove}
                  onPointerUp={handlePointerUp}
                  onPointerCancel={handlePointerUp}
                  onContextMenu={handleContextMenu}
                  onDoubleClick={handleDoubleClick}
                  aria-label={`${paperLabel} sticker sheet editor. Right-click for options.`}
                />
              </div>
            </div>

            {(issues.outside.length > 0 || issues.tooClose.length > 0) && (
              <p className="layout-warning" role="status">
                {issues.outside.length > 0 && (
                  <span className="layout-warning-item is-outside">
                    {describeIssue(issues.outside, `cross${issues.outside.length === 1 ? 'es' : ''} the ${SAFE_MARGIN_MM} mm safe margin`)}
                  </span>
                )}
                {issues.tooClose.length > 0 && (
                  <span className="layout-warning-item is-close">
                    {describeIssue(issues.tooClose, `${issues.tooClose.length === 1 ? 'is' : 'are'} closer than ${STICKER_SPACING_MM} mm to another`)}
                  </span>
                )}
                <button
                  type="button"
                  className="link-button"
                  onClick={() => setSelection([...new Set([...issues.outside, ...issues.tooClose])])}
                >
                  Select them
                </button>
                <button type="button" className="link-button" onClick={autoArrange}>
                  Auto-arrange
                </button>
              </p>
            )}

            <input
              ref={fileInputRef}
              className="hidden-input"
              type="file"
              accept="image/png,image/jpeg,image/webp"
              multiple
              onChange={handleUpload}
            />
          </section>

          {/* Latest message ("Saved", "Background removed"…), shown briefly */}
          <p className={`studio-toast${busy || toastVisible ? ' visible' : ''}`} role="status" aria-live="polite">
            {busy ? 'Working…' : message}
          </p>

          {/* Status bar under the sheet */}
          <footer className="canvas-bar">
            <span className="canvas-bar-item">
              <i className="fa-regular fa-file" aria-hidden="true"></i>
              {page.size === 'Custom' ? 'Custom' : page.size} · {page.widthMm} × {page.heightMm} mm
            </span>
            <span className="canvas-bar-item">
              <i className="fa-regular fa-note-sticky" aria-hidden="true"></i>
              {noun(stickers.length)}
              {selectedStickers.length > 0 && ` · ${selectedStickers.length} selected`}
            </span>
            <span className="canvas-bar-keys">
              <strong>Right-click</strong> for options · double-click to edit · <kbd>B</kbd> background ·{' '}
              <kbd>C</kbd> cutline · <kbd>Ctrl</kbd>+<kbd>D</kbd> duplicate · <kbd>Del</kbd> remove
            </span>
          </footer>
        </main>
      </div>

      {contextMenuView()}
    </div>
  )
}

export default App
