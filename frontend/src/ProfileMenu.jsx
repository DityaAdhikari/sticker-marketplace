import { useEffect, useRef, useState } from 'react'
import { FLASK_URL } from './lib/api.js'

// The account menu from the shop navbar (templates/components/navbar.html),
// for the studio header. `user` is undefined while loading, null when
// logged out.
export default function ProfileMenu({ user }) {
  const [open, setOpen] = useState(false)
  const wrapper = useRef(null)
  const toggle = useRef(null)

  // Close on an outside click or Escape
  useEffect(() => {
    if (!open) return undefined
    function onClick(event) {
      if (wrapper.current && !wrapper.current.contains(event.target)) setOpen(false)
    }
    function onKey(event) {
      if (event.key === 'Escape') {
        setOpen(false)
        toggle.current?.focus()
      }
    }
    document.addEventListener('mousedown', onClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  if (user === undefined) return <span className="profile-placeholder" aria-hidden="true" />

  if (user === null) {
    return (
      <a className="login-link" href={`${FLASK_URL}/login`}>
        <i className="fa-regular fa-user" aria-hidden="true"></i> Log in
      </a>
    )
  }

  const initial = (user.name || '?').trim().charAt(0).toUpperCase()
  const firstName = (user.name || '').split(' ')[0]
  const roleLabel = { artist: 'Artist', admin: 'Admin' }[user.role] || 'Member'

  const avatar = (large) =>
    user.avatar ? (
      <img className={`account-avatar${large ? ' large' : ''}`} src={user.avatar} alt="" />
    ) : (
      <span className={`account-avatar${large ? ' large' : ''}`}>{initial}</span>
    )

  return (
    <div className="profile-menu" ref={wrapper}>
      <button
        type="button"
        ref={toggle}
        className="account-toggle"
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {avatar(false)}
        <span className="account-name">Hi, {firstName}</span>
        <i className="fa-solid fa-chevron-down account-arrow" aria-hidden="true"></i>
      </button>

      {open && (
        <div className="account-dropdown" role="menu">
          <div className="account-dropdown-head">
            {avatar(true)}
            <div>
              <strong>{user.name}</strong>
              <span>{roleLabel}</span>
            </div>
          </div>
          <a role="menuitem" href={`${FLASK_URL}/profile`}>
            <i className="fa-regular fa-user"></i> My Profile
          </a>
          <a role="menuitem" href={`${FLASK_URL}/orders`}>
            <i className="fa-solid fa-receipt"></i> My Orders
          </a>
          {user.role === 'artist' && (
            <a role="menuitem" href={`${FLASK_URL}/artist-dashboard`}>
              <i className="fa-solid fa-palette"></i> Artist Dashboard
            </a>
          )}
          {user.role === 'admin' && (
            <a role="menuitem" href={`${FLASK_URL}/admin/dashboard`}>
              <i className="fa-solid fa-user-check"></i> Admin Dashboard
            </a>
          )}
          <a role="menuitem" href={`${FLASK_URL}/settings`}>
            <i className="fa-solid fa-gear"></i> Settings
          </a>
          <a role="menuitem" className="account-logout" href={`${FLASK_URL}/logout`}>
            <i className="fa-solid fa-right-from-bracket"></i> Log out
          </a>
        </div>
      )}
    </div>
  )
}
