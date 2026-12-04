import { useEffect } from 'react'
import {
  X,
  Flame,
  Activity,
  AlertTriangle,
  ShieldAlert,
  Bell,
  Camera,
  ExternalLink,
} from 'lucide-react'

function getCategoryIcon(cat) {
  const c = String(cat || '').toLowerCase()
  if (c.includes('smoke') && !c.includes('fire')) {
    return <AlertTriangle size={16} className="text-amber-600" />
  }
  if (c.includes('fire') || c.includes('smoke')) {
    return <Flame size={16} className="text-rose-600" />
  }
  if (c.includes('fall')) {
    return <Activity size={16} className="text-amber-600" />
  }
  if (c.includes('dog')) {
    return <AlertTriangle size={16} className="text-rose-600" />
  }
  if (c.includes('fight') || c.includes('violence')) {
    return <ShieldAlert size={16} className="text-orange-600" />
  }
  return <Bell size={16} className="text-blue-600" />
}

function getSeverityClasses(sev) {
  const s = String(sev || '').toLowerCase()
  if (s === 'critical') {
    return {
      border: 'border-rose-500/80',
      badge: 'bg-rose-100 text-rose-800 border-rose-300',
      glow: 'shadow-rose-500/20',
    }
  }
  if (s === 'high') {
    return {
      border: 'border-orange-500/80',
      badge: 'bg-orange-100 text-orange-800 border-orange-300',
      glow: 'shadow-orange-500/20',
    }
  }
  if (s === 'medium') {
    return {
      border: 'border-amber-500/80',
      badge: 'bg-amber-100 text-amber-800 border-amber-300',
      glow: 'shadow-amber-500/20',
    }
  }
  return {
    border: 'border-blue-500/80',
    badge: 'bg-blue-100 text-blue-800 border-blue-300',
    glow: 'shadow-blue-500/20',
  }
}

export default function NotificationToast({ notification, onClose, onViewIncident }) {
  useEffect(() => {
    if (!notification) return
    const timer = setTimeout(() => {
      onClose()
    }, 6000)
    return () => clearTimeout(timer)
  }, [notification, onClose])

  if (!notification) return null

  const sevStyle = getSeverityClasses(notification.severity)

  return (
    <div className="fixed top-5 right-5 z-50 max-w-sm sm:max-w-md w-full animate-in slide-in-from-top-3 fade-in duration-200">
      <div
        className={`relative overflow-hidden rounded-2xl border-2 ${sevStyle.border} bg-white p-4 shadow-2xl ${sevStyle.glow}`}
      >
        <div className="flex items-start gap-3">
          {/* Icon Badge */}
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-100 shadow-sm">
            {getCategoryIcon(notification.hazardCategory)}
          </div>

          {/* Details */}
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <span
                className={`rounded-md border px-1.5 py-0.5 text-[10px] font-extrabold uppercase tracking-wide ${sevStyle.badge}`}
              >
                {notification.severity || 'Medium'}
              </span>
              <span className="font-mono text-xs font-bold text-slate-900">
                {notification.incidentId}
              </span>
              {notification.cameraId && (
                <span className="flex items-center gap-1 font-mono text-[11px] text-slate-500">
                  <Camera size={11} />
                  {notification.cameraId}
                </span>
              )}
            </div>

            <h4 className="mt-1 text-xs font-bold text-slate-900 line-clamp-1">
              {notification.title}
            </h4>
            <p className="mt-0.5 text-[11px] text-slate-600 line-clamp-2">
              {notification.description}
            </p>

            <div className="mt-2.5 flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  if (onViewIncident) onViewIncident(notification)
                  onClose()
                }}
                className="inline-flex items-center gap-1 rounded-lg bg-[#a94064] px-2.5 py-1 text-xs font-bold text-white hover:bg-[#8f3454] shadow transition"
              >
                <span>View Incident</span>
                <ExternalLink size={12} />
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg px-2 py-1 text-xs font-medium text-slate-500 hover:bg-slate-100 transition"
              >
                Dismiss
              </button>
            </div>
          </div>

          {/* Close X Button */}
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 transition"
          >
            <X size={15} />
          </button>
        </div>
      </div>
    </div>
  )
}
