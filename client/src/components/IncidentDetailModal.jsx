import {
  X,
  Camera,
  MapPin,
  Clock,
  Shield,
  Activity,
  AlertTriangle,
  Flame,
  ShieldAlert,
  Radio,
  CheckCircle2,
  ArrowUpRight,
} from 'lucide-react'

function getCategoryIcon(cat) {
  const c = String(cat || '').toLowerCase()
  if (c.includes('smoke') && !c.includes('fire')) {
    return <AlertTriangle size={20} className="text-amber-600" />
  }
  if (c.includes('fire') || c.includes('smoke')) {
    return <Flame size={20} className="text-rose-600" />
  }
  if (c.includes('fall')) {
    return <Activity size={20} className="text-amber-600" />
  }
  if (c.includes('dog')) {
    return <AlertTriangle size={20} className="text-rose-600" />
  }
  if (c.includes('fight') || c.includes('violence')) {
    return <ShieldAlert size={20} className="text-orange-600" />
  }
  return <Shield size={20} className="text-blue-600" />
}

function getSeverityBadge(sev) {
  const s = String(sev || '').toLowerCase()
  if (s === 'critical') return 'bg-rose-100 text-rose-800 border-rose-300'
  if (s === 'high') return 'bg-orange-100 text-orange-800 border-orange-300'
  if (s === 'medium') return 'bg-amber-100 text-amber-800 border-amber-300'
  return 'bg-blue-100 text-blue-800 border-blue-300'
}

export default function IncidentDetailModal({
  isOpen,
  incident,
  onClose,
  currentUser,
  onUpdateStatus,
  onEscalate,
}) {
  if (!isOpen || !incident) return null

  const locationText =
    typeof incident.location === 'object'
      ? incident.location?.rawText || incident.location?.building || 'Main Campus Zone'
      : incident.location || 'Main Campus Zone'

  const cameraId =
    incident.sensor ||
    incident.cameraId ||
    incident.evidenceMetadata?.sensorId ||
    'CAM-01'

  const confidenceVal =
    incident.confidence !== undefined && incident.confidence !== null
      ? (incident.confidence * 100).toFixed(0)
      : null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/60 backdrop-blur-sm animate-in fade-in duration-150">
      <div className="relative w-full max-w-2xl rounded-2xl border border-slate-200/90 bg-white shadow-2xl overflow-hidden animate-in zoom-in-95 duration-150">
        {/* Header */}
        <div className="border-b border-slate-100 bg-slate-50/80 px-6 py-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-white shadow-sm border border-slate-200/70">
                {getCategoryIcon(incident.type || incident.hazardCategory)}
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-bold text-slate-800 bg-slate-200/70 px-2 py-0.5 rounded">
                    {incident.id || incident.incidentId}
                  </span>
                  <span
                    className={`rounded-md border px-2 py-0.5 text-xs font-bold ${getSeverityBadge(
                      incident.severity
                    )}`}
                  >
                    {incident.severity}
                  </span>
                  <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-700">
                    {incident.status || 'New'}
                  </span>
                </div>
                <h3 className="mt-1 text-base font-bold text-slate-900 leading-snug">
                  {incident.title}
                </h3>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              className="rounded-xl p-1.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700 transition"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Content Body */}
        <div className="max-h-[70vh] overflow-y-auto p-6 space-y-5">
          {/* Key Facts Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <p className="flex items-center gap-1 text-[11px] font-semibold text-slate-400">
                <Camera size={12} />
                Camera Source
              </p>
              <p className="mt-1 font-mono text-xs font-bold text-slate-800">{cameraId}</p>
            </div>

            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <p className="flex items-center gap-1 text-[11px] font-semibold text-slate-400">
                <Shield size={12} />
                Hazard Category
              </p>
              <p className="mt-1 text-xs font-bold text-slate-800 truncate">
                {incident.type || incident.hazardCategory}
              </p>
            </div>

            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <p className="flex items-center gap-1 text-[11px] font-semibold text-slate-400">
                <Activity size={12} />
                AI Confidence
              </p>
              <p className="mt-1 text-xs font-bold text-emerald-700">
                {confidenceVal ? `${confidenceVal}%` : 'Perception Match'}
              </p>
            </div>

            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <p className="flex items-center gap-1 text-[11px] font-semibold text-slate-400">
                <Clock size={12} />
                Logged Time
              </p>
              <p className="mt-1 text-xs font-bold text-slate-800">
                {incident.time ||
                  (incident.detectedAt &&
                    new Date(incident.detectedAt).toLocaleTimeString([], {
                      hour: '2-digit',
                      minute: '2-digit',
                    })) ||
                  'Recent'}
              </p>
            </div>
          </div>

          {/* Location Bar */}
          <div className="rounded-xl bg-slate-50 p-3 border border-slate-100 flex items-center gap-2 text-xs">
            <MapPin size={16} className="text-[#a94064] shrink-0" />
            <span className="font-semibold text-slate-700">Location:</span>
            <span className="text-slate-600 truncate">{locationText}</span>
          </div>

          {/* Description & Notes */}
          <div className="space-y-2">
            <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400">
              Incident Description & Details
            </h4>
            <div className="rounded-xl bg-slate-50 p-4 border border-slate-100 text-xs text-slate-700 leading-relaxed whitespace-pre-wrap">
              {incident.description || incident.notes || 'No extra notes logged for this incident.'}
            </div>
          </div>

          {/* Assignment & Operational Responsibility */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <span className="text-[11px] text-slate-400 font-semibold">Department</span>
              <p className="mt-0.5 font-bold text-slate-800">
                {incident.department || 'Central Physical Security'}
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 p-3 border border-slate-100">
              <span className="text-[11px] text-slate-400 font-semibold">Assigned Unit</span>
              <p className="mt-0.5 font-bold text-slate-800">
                {incident.assignee || incident.assignedOfficer || 'Campus Security'}
              </p>
            </div>
          </div>
        </div>

        {/* Footer Actions */}
        <div className="border-t border-slate-100 bg-slate-50/80 px-6 py-3.5 flex flex-wrap items-center justify-between gap-2">
          <div className="text-[11px] text-slate-400">
            Real-Time Campus Safety Incident Record
          </div>

          <div className="flex items-center gap-2">
            {/* Security Officer Patrol Action */}
            {currentUser?.role === 'SECURITY_OFFICER' && incident.status !== 'Resolved' && (
              <button
                type="button"
                onClick={() => {
                  if (onUpdateStatus) onUpdateStatus(incident.id || incident.incidentId, 'Investigating')
                  onClose()
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-2 text-xs font-bold text-white hover:bg-blue-700 transition shadow"
              >
                <Radio size={13} />
                <span>Start Patrol</span>
              </button>
            )}

            {/* Resolve Action */}
            {incident.status !== 'Resolved' &&
              (currentUser?.role === 'SECURITY_OFFICER' ||
                currentUser?.role === 'ADMIN' ||
                currentUser?.role === 'DEPT_HEAD') && (
                <button
                  type="button"
                  onClick={() => {
                    if (onUpdateStatus) onUpdateStatus(incident.id || incident.incidentId, 'Resolved')
                    onClose()
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-bold text-white hover:bg-emerald-700 transition shadow"
                >
                  <CheckCircle2 size={13} />
                  <span>Mark Resolved</span>
                </button>
              )}

            {/* Faculty Escalate Action */}
            {currentUser?.role === 'FACULTY_STAFF' && !incident.isEscalated && (
              <button
                type="button"
                onClick={() => {
                  if (onEscalate) onEscalate(incident.id || incident.incidentId, 'Tier 1 (Dept Head)')
                  onClose()
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-3.5 py-2 text-xs font-bold text-white hover:bg-amber-700 transition shadow"
              >
                <ArrowUpRight size={13} />
                <span>Escalate</span>
              </button>
            )}

            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
