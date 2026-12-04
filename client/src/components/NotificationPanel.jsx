import { useState, useRef, useEffect } from 'react'
import {
  Bell,
  CheckCheck,
  Check,
  Flame,
  Activity,
  AlertTriangle,
  ShieldAlert,
  Clock,
  MapPin,
  Camera,
  Inbox,
} from 'lucide-react'

function getCategoryIcon(cat) {
  const c = String(cat || '').toLowerCase()
  if (c.includes('smoke') && !c.includes('fire')) {
    return <AlertTriangle size={15} className="text-amber-600" />
  }
  if (c.includes('fire') || c.includes('smoke')) {
    return <Flame size={15} className="text-rose-600" />
  }
  if (c.includes('fall')) {
    return <Activity size={15} className="text-amber-600" />
  }
  if (c.includes('dog')) {
    return <AlertTriangle size={15} className="text-rose-600" />
  }
  if (c.includes('fight') || c.includes('violence')) {
    return <ShieldAlert size={15} className="text-orange-600" />
  }
  return <Bell size={15} className="text-blue-600" />
}

function getSeverityBadge(sev) {
  const s = String(sev || '').toLowerCase()
  if (s === 'critical') {
    return {
      label: 'Critical',
      classes: 'bg-rose-50 text-rose-700 border-rose-200',
      dot: 'bg-rose-600',
    }
  }
  if (s === 'high') {
    return {
      label: 'High',
      classes: 'bg-orange-50 text-orange-700 border-orange-200',
      dot: 'bg-orange-600',
    }
  }
  if (s === 'medium') {
    return {
      label: 'Medium',
      classes: 'bg-amber-50 text-amber-800 border-amber-200',
      dot: 'bg-amber-600',
    }
  }
  return {
    label: 'Low',
    classes: 'bg-blue-50 text-blue-700 border-blue-200',
    dot: 'bg-blue-600',
  }
}

function formatRelativeTime(dateInput) {
  if (!dateInput) return 'Just now'
  const date = new Date(dateInput)
  const now = new Date()
  const diffSec = Math.floor((now - date) / 1000)

  if (diffSec < 45) return 'Just now'
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`
  return date.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export default function NotificationPanel({
  notifications = [],
  unreadCount = 0,
  onMarkAsRead,
  onMarkAllAsRead,
  onSelectNotification,
}) {
  const [isOpen, setIsOpen] = useState(false)
  const [activeFilter, setActiveFilter] = useState('ALL') // 'ALL' or 'UNREAD'
  const panelRef = useRef(null)

  // Close panel when clicking outside
  useEffect(() => {
    function handleClickOutside(event) {
      if (panelRef.current && !panelRef.current.contains(event.target)) {
        setIsOpen(false)
      }
    }
    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside)
    }
    return () => {
      document.removeEventListener('mousedown', handleClickOutside)
    }
  }, [isOpen])

  const filteredNotifications = notifications.filter((notif) => {
    if (activeFilter === 'UNREAD') {
      return !notif.isRead
    }
    return true
  })

  const handleCardClick = (notif) => {
    if (!notif.isRead && onMarkAsRead) {
      onMarkAsRead(notif.notificationId || notif._id || notif.incidentId)
    }
    if (onSelectNotification) {
      onSelectNotification(notif)
    }
    setIsOpen(false)
  }

  return (
    <div className="relative" ref={panelRef}>
      {/* Bell Button with Unread Badge */}
      <button
        type="button"
        aria-label="Incident Notifications"
        title={unreadCount > 0 ? `${unreadCount} unread incident notifications` : 'Incident Notifications'}
        onClick={() => setIsOpen((prev) => !prev)}
        className={`relative rounded-xl border p-2 transition ${
          isOpen
            ? 'border-[#a94064] bg-[#a94064]/5 text-[#a94064]'
            : 'border-slate-200 text-slate-600 hover:bg-slate-50'
        }`}
      >
        <Bell size={18} />
        {unreadCount > 0 && (
          <span className="absolute -top-1 -right-1 flex h-5 min-w-[20px] items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-extrabold text-white shadow-sm shadow-rose-600/40 animate-pulse">
            {unreadCount > 99 ? '99+' : unreadCount}
          </span>
        )}
      </button>

      {/* Dropdown Panel */}
      {isOpen && (
        <div className="absolute right-0 top-full z-50 mt-2.5 w-[380px] sm:w-[420px] rounded-2xl border border-slate-200/90 bg-white shadow-2xl shadow-slate-900/15 overflow-hidden animate-in fade-in slide-in-from-top-2 duration-150">
          {/* Header */}
          <div className="border-b border-slate-100 bg-slate-50/80 px-4 py-3.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-bold text-slate-900">Incident Notifications</h3>
                {unreadCount > 0 && (
                  <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-bold text-rose-700">
                    {unreadCount} new
                  </span>
                )}
              </div>

              {unreadCount > 0 && (
                <button
                  type="button"
                  onClick={() => onMarkAllAsRead && onMarkAllAsRead()}
                  className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-[#a94064] hover:bg-[#a94064]/10 transition"
                  title="Mark all as read"
                >
                  <CheckCheck size={14} />
                  <span>Mark all read</span>
                </button>
              )}
            </div>

            {/* Filter Tabs */}
            <div className="mt-2.5 flex items-center gap-1 rounded-xl bg-slate-200/60 p-1 text-xs">
              <button
                type="button"
                onClick={() => setActiveFilter('ALL')}
                className={`flex-1 rounded-lg py-1 text-center font-semibold transition ${
                  activeFilter === 'ALL'
                    ? 'bg-white text-slate-900 shadow-sm'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                All ({notifications.length})
              </button>
              <button
                type="button"
                onClick={() => setActiveFilter('UNREAD')}
                className={`flex-1 rounded-lg py-1 text-center font-semibold transition ${
                  activeFilter === 'UNREAD'
                    ? 'bg-white text-slate-900 shadow-sm'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                Unread ({unreadCount})
              </button>
            </div>
          </div>

          {/* Notification List Body */}
          <div className="max-h-[420px] overflow-y-auto divide-y divide-slate-100">
            {filteredNotifications.length === 0 ? (
              <div className="flex flex-col items-center justify-center p-8 text-center text-slate-400">
                <div className="mb-2.5 flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
                  <Inbox size={24} />
                </div>
                <p className="text-xs font-bold text-slate-700">
                  {activeFilter === 'UNREAD' ? 'No unread notifications' : 'No notifications yet'}
                </p>
                <p className="mt-1 max-w-[240px] text-[11px] text-slate-400">
                  {activeFilter === 'UNREAD'
                    ? "You've read all incident alerts."
                    : 'Real-time hazard alerts detected by the camera pipeline will appear here.'}
                </p>
              </div>
            ) : (
              filteredNotifications.map((notif) => {
                const sev = getSeverityBadge(notif.severity)
                const locationText =
                  typeof notif.location === 'object'
                    ? notif.location?.rawText || notif.location?.building || 'Campus Zone'
                    : notif.location || 'Campus Zone'

                return (
                  <div
                    key={notif.notificationId || notif._id || notif.incidentId}
                    onClick={() => handleCardClick(notif)}
                    className={`group relative flex cursor-pointer gap-3 p-3.5 transition hover:bg-slate-50 ${
                      !notif.isRead
                        ? 'bg-[#a94064]/[0.03] border-l-4 border-l-[#a94064]'
                        : 'border-l-4 border-l-transparent opacity-85'
                    }`}
                  >
                    {/* Category Icon */}
                    <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 shadow-sm">
                      {getCategoryIcon(notif.hazardCategory)}
                    </div>

                    {/* Content */}
                    <div className="min-w-0 flex-1">
                      {/* Top Badges & Time */}
                      <div className="flex items-center justify-between gap-1.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span
                            className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-bold ${sev.classes}`}
                          >
                            <span className={`h-1.5 w-1.5 rounded-full ${sev.dot}`} />
                            {sev.label}
                          </span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                            {notif.incidentId}
                          </span>
                          {notif.confidence !== undefined && notif.confidence !== null && (
                            <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-700 border border-emerald-200/60">
                              {(notif.confidence * 100).toFixed(0)}% conf
                            </span>
                          )}
                        </div>

                        <span className="flex items-center gap-1 shrink-0 text-[10px] text-slate-400">
                          <Clock size={11} />
                          {formatRelativeTime(notif.detectedAt || notif.createdAt)}
                        </span>
                      </div>

                      {/* Title & Description */}
                      <h4
                        className={`mt-1.5 text-xs text-slate-900 leading-snug ${
                          !notif.isRead ? 'font-bold' : 'font-medium'
                        }`}
                      >
                        {notif.title}
                      </h4>
                      <p className="mt-0.5 text-[11px] text-slate-500 line-clamp-2 leading-relaxed">
                        {notif.description}
                      </p>

                      {/* Bottom Info: Camera & Location */}
                      <div className="mt-2 flex flex-wrap items-center gap-2.5 text-[10px] text-slate-400">
                        {notif.cameraId && (
                          <span className="flex items-center gap-1 font-mono text-slate-600">
                            <Camera size={11} className="text-slate-400" />
                            {notif.cameraId}
                          </span>
                        )}
                        <span className="flex items-center gap-1 truncate text-slate-500">
                          <MapPin size={11} className="text-slate-400 shrink-0" />
                          <span className="truncate">{locationText}</span>
                        </span>
                      </div>
                    </div>

                    {/* Quick Mark Read Button on Hover */}
                    {!notif.isRead && (
                      <button
                        type="button"
                        aria-label="Mark as read"
                        title="Mark as read"
                        onClick={(e) => {
                          e.stopPropagation()
                          if (onMarkAsRead) {
                            onMarkAsRead(notif.notificationId || notif._id || notif.incidentId)
                          }
                        }}
                        className="self-center rounded-lg p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700 transition"
                      >
                        <Check size={14} />
                      </button>
                    )}
                  </div>
                )
              })
            )}
          </div>

          {/* Footer */}
          <div className="border-t border-slate-100 bg-slate-50/60 px-4 py-2 text-center">
            <span className="text-[11px] font-semibold text-slate-500">
              Live Camera AI Detection Stream Active
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
