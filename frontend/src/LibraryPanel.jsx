import { useEffect, useMemo, useRef, useState } from 'react'
import {
  FLASK_URL,
  createLibraryFolder,
  deleteLibraryFolder,
  deleteLibraryImages,
  getLibrary,
  moveLibraryImages,
  renameLibraryFolder,
  uploadLibraryImage,
} from './lib/api.js'

const ALLOWED_TYPES = ['image/png', 'image/jpeg', 'image/webp']
const MAX_BYTES = 5 * 1024 * 1024

// The user's saved images, sorted into folders. Several images can be ticked
// and added to the sheet in one go. `user` is null when logged out.
export default function LibraryPanel({ user, apiOffline, busy, onAddToSheet, onClose }) {
  const [folders, setFolders] = useState([])
  const [images, setImages] = useState([])
  const [loading, setLoading] = useState(true)
  const [status, setStatus] = useState('')
  const [folder, setFolder] = useState('all') // 'all' | 'unfiled' | folder id
  const [selected, setSelected] = useState(() => new Set())
  const [uploading, setUploading] = useState(null) // { done, total }
  const fileInput = useRef(null)
  const panelRef = useRef(null)

  useEffect(() => {
    if (!user) return
    getLibrary()
      .then((data) => {
        setFolders(data.folders)
        setImages(data.images)
      })
      .catch((error) => setStatus(error.message))
      .finally(() => setLoading(false))
  }, [user])

  // Escape closes the panel; focus starts inside it
  useEffect(() => {
    panelRef.current?.focus()
    function onKey(event) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const counts = useMemo(() => {
    const map = { all: images.length, unfiled: 0 }
    for (const image of images) {
      const key = image.folder_id ?? 'unfiled'
      map[key] = (map[key] ?? 0) + 1
    }
    return map
  }, [images])

  const shown = images.filter((image) =>
    folder === 'all' ? true : folder === 'unfiled' ? image.folder_id == null : image.folder_id === folder,
  )
  const selectedImages = images.filter((image) => selected.has(image.id))
  const allShownSelected = shown.length > 0 && shown.every((image) => selected.has(image.id))
  const activeFolder = typeof folder === 'number' ? folders.find((f) => f.id === folder) : null

  function toggle(id) {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  function toggleAllShown() {
    setSelected((current) => {
      const next = new Set(current)
      for (const image of shown) {
        if (allShownSelected) next.delete(image.id)
        else next.add(image.id)
      }
      return next
    })
  }

  async function handleFiles(event) {
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''
    const valid = files.filter((file) => ALLOWED_TYPES.includes(file.type) && file.size <= MAX_BYTES)
    if (!valid.length) {
      setStatus('Choose PNG, JPG or WebP images up to 5 MB each.')
      return
    }

    const target = typeof folder === 'number' ? folder : null
    const added = []
    setUploading({ done: 0, total: valid.length })
    for (const file of valid) {
      try {
        const result = await uploadLibraryImage(file, target)
        added.push(...result.images)
      } catch (error) {
        console.error(error)
      }
      setUploading((current) => ({ ...current, done: current.done + 1 }))
    }
    setUploading(null)

    setImages((current) => [...added.reverse(), ...current])
    const skipped = files.length - added.length
    setStatus(
      `${added.length} image${added.length === 1 ? '' : 's'} added to ` +
        `${activeFolder ? `“${activeFolder.name}”` : 'Unfiled'}.` +
        (skipped ? ` ${skipped} skipped (PNG, JPG or WebP up to 5 MB).` : ''),
    )
  }

  async function newFolder() {
    const name = window.prompt('Folder name')
    if (!name?.trim()) return
    try {
      const created = await createLibraryFolder(name)
      setFolders((current) => [...current, created].sort((a, b) => a.name.localeCompare(b.name)))
      setFolder(created.id)
      setStatus(`Folder “${created.name}” created.`)
    } catch (error) {
      setStatus(error.message)
    }
  }

  async function renameFolder() {
    if (!activeFolder) return
    const name = window.prompt('Rename folder', activeFolder.name)
    if (!name?.trim() || name.trim() === activeFolder.name) return
    try {
      const renamed = await renameLibraryFolder(activeFolder.id, name)
      setFolders((current) =>
        current.map((f) => (f.id === renamed.id ? renamed : f)).sort((a, b) => a.name.localeCompare(b.name)),
      )
    } catch (error) {
      setStatus(error.message)
    }
  }

  async function removeFolder() {
    if (!activeFolder) return
    if (!window.confirm(`Delete the folder “${activeFolder.name}”? Its images move to Unfiled.`)) return
    try {
      await deleteLibraryFolder(activeFolder.id)
      setFolders((current) => current.filter((f) => f.id !== activeFolder.id))
      setImages((current) =>
        current.map((image) => (image.folder_id === activeFolder.id ? { ...image, folder_id: null } : image)),
      )
      setFolder('unfiled')
      setStatus('Folder deleted. Its images are in Unfiled.')
    } catch (error) {
      setStatus(error.message)
    }
  }

  async function moveSelected(event) {
    const value = event.target.value
    event.target.value = ''
    if (!value) return
    const target = value === 'unfiled' ? null : Number(value)
    const ids = [...selected]
    try {
      await moveLibraryImages(ids, target)
      setImages((current) =>
        current.map((image) => (selected.has(image.id) ? { ...image, folder_id: target } : image)),
      )
      const name = target ? folders.find((f) => f.id === target)?.name : 'Unfiled'
      setStatus(`${ids.length} image${ids.length === 1 ? '' : 's'} moved to “${name}”.`)
      setSelected(new Set())
    } catch (error) {
      setStatus(error.message)
    }
  }

  async function deleteSelected() {
    const ids = [...selected]
    if (!window.confirm(`Delete ${ids.length} image${ids.length === 1 ? '' : 's'} from your library?`)) return
    try {
      await deleteLibraryImages(ids)
      setImages((current) => current.filter((image) => !selected.has(image.id)))
      setSelected(new Set())
      setStatus(`${ids.length} image${ids.length === 1 ? '' : 's'} deleted. Sheets that use them still open.`)
    } catch (error) {
      setStatus(error.message)
    }
  }

  function addSelected() {
    onAddToSheet(selectedImages)
    setSelected(new Set())
  }

  return (
    <div className="library-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <section className="library-panel" role="dialog" aria-label="My library" tabIndex={-1} ref={panelRef}>
        <header className="library-head">
          <h2>
            <i className="fa-regular fa-folder-open" aria-hidden="true"></i> My Library
          </h2>
          <button type="button" className="library-close" onClick={onClose} aria-label="Close library">
            <i className="fa-solid fa-xmark" aria-hidden="true"></i>
          </button>
        </header>

        {!user ? (
          <div className="library-empty">
            <p>
              {apiOffline
                ? 'The StickerNest server is not reachable right now.'
                : 'Log in to keep your images in folders and reuse them on any sheet.'}
            </p>
            {!apiOffline && (
              <a className="primary-button" href={`${FLASK_URL}/login`}>
                Log in
              </a>
            )}
          </div>
        ) : (
          <>
            {/* Folders */}
            <div className="library-folders" role="tablist" aria-label="Folders">
              {[
                { key: 'all', label: 'All', icon: 'fa-images' },
                { key: 'unfiled', label: 'Unfiled', icon: 'fa-inbox' },
                ...folders.map((f) => ({ key: f.id, label: f.name, icon: 'fa-folder' })),
              ].map(({ key, label, icon }) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={folder === key}
                  className={`folder-chip${folder === key ? ' active' : ''}`}
                  onClick={() => setFolder(key)}
                >
                  <i className={`fa-solid ${icon}`} aria-hidden="true"></i>
                  <span>{label}</span>
                  <small>{counts[key] ?? 0}</small>
                </button>
              ))}
              <button type="button" className="folder-chip folder-new" onClick={newFolder}>
                <i className="fa-solid fa-folder-plus" aria-hidden="true"></i> New folder
              </button>
            </div>

            {/* Toolbar */}
            <div className="library-toolbar">
              <button
                type="button"
                className="secondary-button"
                onClick={() => fileInput.current?.click()}
                disabled={!!uploading}
              >
                <i className="fa-solid fa-cloud-arrow-up" aria-hidden="true"></i>
                {uploading ? ` Uploading ${uploading.done}/${uploading.total}…` : ' Upload'}
              </button>
              <input
                ref={fileInput}
                type="file"
                className="hidden-input"
                accept="image/png,image/jpeg,image/webp"
                multiple
                onChange={handleFiles}
              />
              {shown.length > 0 && (
                <button type="button" className="link-button" onClick={toggleAllShown}>
                  {allShownSelected ? 'Clear selection' : 'Select all'}
                </button>
              )}
              {activeFolder && (
                <span className="library-folder-tools">
                  <button type="button" onClick={renameFolder} aria-label={`Rename ${activeFolder.name}`} title="Rename folder">
                    <i className="fa-solid fa-pen" aria-hidden="true"></i>
                  </button>
                  <button type="button" onClick={removeFolder} aria-label={`Delete ${activeFolder.name}`} title="Delete folder">
                    <i className="fa-regular fa-trash-can" aria-hidden="true"></i>
                  </button>
                </span>
              )}
            </div>

            {/* Images */}
            <div className="library-grid-wrap">
              {loading ? (
                <p className="small-note">Loading your library…</p>
              ) : shown.length === 0 ? (
                <div className="library-empty">
                  <i className="fa-regular fa-image" aria-hidden="true"></i>
                  <p>
                    {images.length === 0
                      ? 'Your library is empty. Upload images to keep them here.'
                      : 'No images in this folder yet.'}
                  </p>
                </div>
              ) : (
                <ul className="library-grid">
                  {shown.map((image) => {
                    const isOn = selected.has(image.id)
                    return (
                      <li key={image.id}>
                        <button
                          type="button"
                          className={`library-item${isOn ? ' selected' : ''}`}
                          aria-pressed={isOn}
                          title={`${image.name} — double-click to add`}
                          onClick={() => toggle(image.id)}
                          onDoubleClick={() => onAddToSheet([image])}
                        >
                          <img src={image.url} alt="" loading="lazy" />
                          <span className="library-check" aria-hidden="true">
                            <i className="fa-solid fa-check"></i>
                          </span>
                          <span className="library-name">{image.name}</span>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            {status && (
              <p className="library-status" role="status">
                {status}
              </p>
            )}

            {/* Actions for the ticked images */}
            <footer className={`library-actions${selected.size ? ' visible' : ''}`}>
              <span className="library-count">{selected.size} selected</span>
              <select aria-label="Move selected to folder" onChange={moveSelected} defaultValue="" disabled={!selected.size}>
                <option value="" disabled>
                  Move to…
                </option>
                <option value="unfiled">Unfiled</option>
                {folders.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="secondary-button"
                onClick={deleteSelected}
                disabled={!selected.size}
                aria-label="Delete selected images"
                title="Delete"
              >
                <i className="fa-regular fa-trash-can" aria-hidden="true"></i>
              </button>
              <button type="button" className="primary-button" onClick={addSelected} disabled={!selected.size || busy}>
                <i className="fa-solid fa-plus" aria-hidden="true"></i> Add {selected.size || ''} to sheet
              </button>
            </footer>
          </>
        )}
      </section>
    </div>
  )
}
