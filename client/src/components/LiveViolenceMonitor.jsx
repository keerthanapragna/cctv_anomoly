import { useState, useEffect, useCallback } from 'react'
import {
  Camera,
  VideoOff,
  Upload,
  Play,
  Square,
  AlertTriangle,
  CheckCircle2,
  Radio,
  RefreshCw,
  ExternalLink,
} from 'lucide-react'
import { aiAPI, violenceAPI } from '../services/api'

export default function LiveViolenceMonitor({
  onNavigateToIncidents,
  onIncidentCreated,
}) {
  // Navigation tabs: 'live_stream', 'upload_video'
  const [activeTab, setActiveTab] = useState('live_stream')

  // Subsystem health state
  const [aiStatus, setAiStatus] = useState(null)
  const [statusLoading, setStatusLoading] = useState(false)
  const [cameraStreaming, setCameraStreaming] = useState(false)
  const [streamError, setStreamError] = useState(null)
  const [fps, setFps] = useState(0)

  // Live detections & simultaneous active hazards
  const [activeHazards, setActiveHazards] = useState([])
  const [fireSmokeDetections, setFireSmokeDetections] = useState([])
  const [testingScenario, setTestingScenario] = useState(null)
  const [scenarioSuccess, setScenarioSuccess] = useState(null)

  // Offline Video Upload State (Preserved from original component)
  const [uploadFile, setUploadFile] = useState(null)
  const [isAnalyzingVideo, setIsAnalyzingVideo] = useState(false)
  const [uploadResult, setUploadResult] = useState(null)
  const uploadThreshold = 0.65
  const [uploadError, setUploadError] = useState(null)

  const feedUrl = aiAPI.getVideoFeedUrl()

  // 1. Fetch AI Subsystem and Camera status
  const fetchStatus = useCallback(async () => {
    setStatusLoading(true)
    try {
      const res = await aiAPI.getStatus()
      if (res?.data) {
        setAiStatus(res.data)
        const isCamActive = !!res.data.inferenceService?.camera_active
        setCameraStreaming(isCamActive)
        if (res.data.inferenceService?.capture_fps) {
          setFps(res.data.inferenceService.capture_fps)
        }
      }
    } catch (err) {
      console.warn('Could not fetch AI subsystem status:', err.message)
    } finally {
      setStatusLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchStatus()
  }, [fetchStatus])

  // 2. Poll latest frame data & active hazards while live stream tab is active
  useEffect(() => {
    if (activeTab !== 'live_stream') return

    const intervalId = setInterval(async () => {
      try {
        const res = await aiAPI.getLatestFrame()
        if (res?.data) {
          if (res.data.active_hazards) {
            setActiveHazards(res.data.active_hazards)
          }
          if (res.data.results?.fire_smoke_detections) {
            setFireSmokeDetections(res.data.results.fire_smoke_detections)
          } else {
            setFireSmokeDetections([])
          }
          if (res.data.capture_fps !== undefined) {
            setFps(res.data.capture_fps)
          }
          if (res.data.camera_active !== undefined) {
            setCameraStreaming(res.data.camera_active)
          }
        }
      } catch {
        // Service might be temporarily offline or camera standby
      }
    }, 1500)

    return () => clearInterval(intervalId)
  }, [activeTab])

  // 3. Toggle single camera stream in background inference service
  const handleToggleCamera = async () => {
    setStreamError(null)
    try {
      if (cameraStreaming) {
        await aiAPI.stopCamera()
        setCameraStreaming(false)
        setActiveHazards([])
        setFireSmokeDetections([])
      } else {
        await aiAPI.startCamera()
        setCameraStreaming(true)
        // Refresh status shortly after start
        setTimeout(fetchStatus, 800)
      }
    } catch (err) {
      setStreamError(err.message || 'Failed to toggle camera stream.')
    }
  }

  // 4. Trigger Staged Verification Scenario
  const handleTriggerScenario = async (scId, label) => {
    setTestingScenario(scId)
    setScenarioSuccess(null)
    setStreamError(null)
    try {
      await aiAPI.triggerTestScenario(scId, 'CAM-01')
      setScenarioSuccess(`Scenario #${scId} (${label}) executed successfully. Detection dispatched to incident system.`)
      if (onIncidentCreated) {
        onIncidentCreated()
      }
      // Re-fetch status to capture event
      setTimeout(fetchStatus, 600)
    } catch (err) {
      setStreamError(err.message || `Failed to trigger scenario ${scId}`)
    } finally {
      setTestingScenario(null)
    }
  }

// 5. Offline Video Upload Handler (Preserved functionality)
const handleFileSelect = (e) => {
  const file = e.target.files?.[0]
  if (!file) return
  setUploadFile(file)
  setUploadResult(null)
  setUploadError(null)
}

const handleUploadAnalyze = async () => {
  if (!uploadFile) return
  setIsAnalyzingVideo(true)
  setUploadError(null)
  try {
    const formData = new FormData()
    formData.append('file', uploadFile)
    formData.append('threshold', uploadThreshold)
    formData.append('cameraId', 'CAM-FILE-01')

    const res = await violenceAPI.analyzeVideo(formData)
    if (res?.data) {
      setUploadResult(res.data)
      if (onIncidentCreated) {
        onIncidentCreated()
      }
    }
  } catch (err) {
    setUploadError(err.message || 'Video analysis failed.')
  } finally {
    setIsAnalyzingVideo(false)
  }
}

const modelsReady = aiStatus?.inferenceService?.models_loaded ?? false
const inferenceServiceInfo = aiStatus?.inferenceService ?? {}
const modelStatuses = inferenceServiceInfo.models_status || {}

return (
  <div className="space-y-6">
    {/* Header and Mode Selector */}
    <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
      <div>
        <div className="flex items-center gap-2.5">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#a94064]/10 text-[#a94064]">
            <Radio size={22} />
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-xl font-bold text-slate-900">Unified Real-Time CCTV AI Detection Pipeline</h2>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${cameraStreaming
                  ? 'bg-rose-100 text-rose-800'
                  : 'bg-slate-100 text-slate-700'
                  }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${cameraStreaming ? 'bg-rose-600 animate-ping' : 'bg-slate-400'
                    }`}
                />
                {cameraStreaming ? 'LIVE MONITORING ACTIVE' : 'CAMERA STANDBY'}
              </span>
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              ONE live camera stream processed simultaneously by Fall, Violence (ResNet18+Transformer), Dog Attack, Fire, Smoke, Pose & Object models.
            </p>
          </div>
        </div>
      </div>

      {/* Tab Controls */}
      <div className="flex items-center rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-semibold">
        <button
          type="button"
          onClick={() => setActiveTab('live_stream')}
          className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${activeTab === 'live_stream'
            ? 'bg-white text-slate-900 shadow-sm'
            : 'text-slate-600 hover:text-slate-900'
            }`}
        >
          <Camera size={14} />
          <span>Live Camera Feed</span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('upload_video')}
          className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${activeTab === 'upload_video'
            ? 'bg-white text-slate-900 shadow-sm'
            : 'text-slate-600 hover:text-slate-900'
            }`}
        >
          <Upload size={14} />
          <span>Recorded Video File</span>
        </button>
      </div>
    </div>

    {/* Notifications & Banners */}
    {streamError && (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <AlertTriangle size={16} className="text-rose-600 shrink-0" />
          <span>{streamError}</span>
        </div>
        <button
          type="button"
          onClick={() => setStreamError(null)}
          className="text-rose-600 hover:underline font-bold"
        >
          Dismiss
        </button>
      </div>
    )}

    {scenarioSuccess && (
      <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-800 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <CheckCircle2 size={16} className="text-emerald-600 shrink-0" />
          <span>{scenarioSuccess}</span>
        </div>
        <button
          type="button"
          onClick={() => setScenarioSuccess(null)}
          className="text-emerald-600 hover:underline font-bold"
        >
          Dismiss
        </button>
      </div>
    )}

    {/* TAB 1: UNIFIED LIVE CAMERA STREAM */}
    {activeTab === 'live_stream' && (
      <div className="space-y-6">
        {/* Main Camera Video Viewport */}
        <div className="relative overflow-hidden rounded-2xl border border-slate-900/10 bg-slate-950 shadow-xl">
          {cameraStreaming ? (
            <div className="relative aspect-video w-full flex items-center justify-center bg-black">
              {/* Real-Time Continuous 30 FPS Live Stream */}
              <img
                src={feedUrl}
                alt="Unified CCTV AI Stream"
                className="h-full w-full object-contain"
                onError={() => {
                  setStreamError('Camera stream connection dropped. Click Start Stream to reconnect.')
                }}
              />

              {/* Floating Top HUD */}
              <div className="absolute top-3 left-3 flex flex-wrap items-center gap-2">
                <span className="flex items-center gap-1.5 rounded-lg bg-rose-600/90 backdrop-blur-md px-2.5 py-1 text-[11px] font-bold text-white shadow">
                  <span className="h-2 w-2 rounded-full bg-white animate-pulse" />
                  LIVE PIPELINE
                </span>
                <span className="rounded-lg bg-black/70 backdrop-blur-md px-2.5 py-1 text-[11px] font-mono font-semibold text-slate-200 border border-white/10">
                  CAM: {inferenceServiceInfo.camera_source !== undefined ? `SOURCE ${inferenceServiceInfo.camera_source}` : 'CAM-01'}
                </span>
                <span className="rounded-lg bg-black/70 backdrop-blur-md px-2.5 py-1 text-[11px] font-mono font-semibold text-emerald-300 border border-white/10">
                  {fps > 0 ? `${fps.toFixed(1)} FPS` : '30.0 FPS'}
                </span>
                <span className={`rounded-lg backdrop-blur-md px-2.5 py-1 text-[11px] font-semibold border ${inferenceServiceInfo.fire_smoke_dispatch_enabled
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30'
                  : 'bg-amber-500/20 text-amber-300 border-amber-500/30'
                  }`}>
                  {inferenceServiceInfo.fire_smoke_dispatch_enabled ? 'Auto Dispatch Active' : 'Safe Evaluation Mode'}
                </span>
              </div>

              {/* Floating Bottom HUD Controls */}
              <div className="absolute bottom-3 right-3 flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleToggleCamera}
                  className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-rose-700 shadow-lg transition"
                >
                  <Square size={13} />
                  <span>Stop Camera</span>
                </button>
              </div>
            </div>
          ) : (
            <div className="flex aspect-video w-full flex-col items-center justify-center bg-gradient-to-b from-slate-900 to-slate-950 p-8 text-center text-white">
              <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-slate-800/80 text-slate-400 ring-1 ring-white/10">
                <VideoOff size={32} />
              </div>
              <h3 className="text-lg font-bold text-slate-100">CCTV Camera Stream is Standby</h3>
              <p className="mt-1.5 max-w-md text-xs text-slate-400">
                Click the button below to turn on the live camera stream. The unified capture loop will feed all 7 detection models simultaneously.
              </p>

              <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
                <button
                  type="button"
                  onClick={handleToggleCamera}
                  className="inline-flex items-center gap-2 rounded-xl bg-[#a94064] px-5 py-2.5 text-xs font-bold text-white shadow-lg shadow-[#a94064]/20 hover:bg-[#8f3454] transition"
                >
                  <Play size={16} />
                  <span>Start Live Camera Pipeline</span>
                </button>
                <button
                  type="button"
                  onClick={fetchStatus}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-4 py-2.5 text-xs font-semibold text-slate-300 hover:bg-white/10 transition"
                >
                  <RefreshCw size={14} className={statusLoading ? 'animate-spin' : ''} />
                  <span>Refresh Models</span>
                </button>
              </div>
            </div>
          )}
        </div>

        {/* SIMULTANEOUS ACTIVE HAZARDS PANEL */}
        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <AlertTriangle size={18} className="text-amber-500" />
              <h3 className="text-sm font-bold text-slate-900">Simultaneous Multi-Hazard Perception Feed</h3>
            </div>
            <span className="text-xs text-slate-400 font-medium">
              {activeHazards.length > 0
                ? `${activeHazards.length} Active Hazard${activeHazards.length > 1 ? 's' : ''} Detected`
                : fireSmokeDetections.length > 0
                  ? `${fireSmokeDetections.length} Fire/Smoke Region${fireSmokeDetections.length > 1 ? 's' : ''} Tracking`
                  : 'All Clear · No Active Hazards'}
            </span>
          </div>

          {activeHazards.length === 0 && fireSmokeDetections.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-6 text-center text-xs text-slate-500">
              <CheckCircle2 size={24} className="mx-auto mb-2 text-emerald-500" />
              <p className="font-semibold text-slate-700">Area Secure — All AI Models Monitoring Live Feed</p>
              <p className="mt-0.5 text-slate-400">
                Fall, Violence, Dog Attack, Fire, and Smoke detectors are running continuously on the shared camera stream.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {activeHazards.map((haz, idx) => {
                const isCrit = haz.severity === 'Critical'
                return (
                  <div
                    key={`haz-${idx}`}
                    className={`rounded-xl border p-4 shadow-sm transition ${isCrit
                      ? 'border-rose-300 bg-rose-50/70'
                      : 'border-amber-300 bg-amber-50/70'
                      }`}
                  >
                    <div className="flex items-start justify-between">
                      <span
                        className={`rounded px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${isCrit ? 'bg-rose-600 text-white' : 'bg-amber-600 text-white'
                          }`}
                      >
                        {haz.category}
                      </span>
                      <span
                        className={`text-[10px] font-bold ${isCrit ? 'text-rose-700' : 'text-amber-700'
                          }`}
                      >
                        {haz.severity}
                      </span>
                    </div>

                    <h4 className="mt-2 text-xs font-bold text-slate-900">
                      {haz.class ? `${haz.class.toUpperCase()} DETECTED` : haz.category}
                    </h4>
                    <p className="mt-1 text-[11px] text-slate-600 leading-relaxed">
                      {haz.detail || 'Genuine AI visual hazard pattern confirmed. Immediate verification required.'}
                    </p>

                    <div className="mt-3 flex items-center justify-between text-[10px] text-slate-500 border-t border-slate-200/60 pt-2">
                      <span>Confidence: {haz.confidence ? `${Math.round(haz.confidence * 100)}%` : 'High'}</span>
                      <button
                        type="button"
                        onClick={onNavigateToIncidents}
                        className="font-bold text-[#a94064] hover:underline flex items-center gap-1"
                      >
                        <span>View Incidents</span>
                        <ExternalLink size={10} />
                      </button>
                    </div>
                  </div>
                )
              })}
              {fireSmokeDetections
                .filter((fsd) => !activeHazards.some((h) => (h.category === 'Fire' || h.category === 'Smoke' || h.category === 'Fire / Smoke') && h.track_id === fsd.track_id))
                .map((fsd, idx) => (
                  <div
                    key={`fsd-${idx}`}
                    className="rounded-xl border border-amber-300 bg-amber-50/70 p-4 shadow-sm transition"
                  >
                    <div className="flex items-start justify-between">
                      <span className={`rounded px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white ${fsd.class === 'fire' ? 'bg-rose-600' : 'bg-amber-600'}`}>
                        {fsd.class === 'fire' ? 'Fire' : 'Smoke'}
                      </span>
                      <span className="text-[10px] font-bold text-amber-700">
                        {fsd.confirmed ? 'Confirmed' : `Tracking (${fsd.persistence || 1}/3)`}
                      </span>
                    </div>
                    <h4 className="mt-2 text-xs font-bold text-slate-900">
                      {fsd.class?.toUpperCase() || 'HAZARD'} {fsd.subtype === 'gas_stove_flame' ? '(Gas Flame)' : ''}
                    </h4>
                    <p className="mt-1 text-[11px] text-slate-600 leading-relaxed">
                      Track #{fsd.track_id || 0} detected on live stream ({Math.round((fsd.conf || 0) * 100)}% confidence).
                    </p>
                  </div>
                ))}
            </div>
          )}
        </div>

        {/* ALL 7 INTEGRATED AI DETECTION MODELS STATUS */}
        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
          <h3 className="text-sm font-bold text-slate-900 mb-3">Integrated Detection Models (Unified Pipeline)</h3>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4">
            {/* 1. Pose */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Pose Estimation</p>
                <p className="text-[10px] text-slate-400">YOLO26n-pose · Skeletons</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                {modelStatuses.pose_tracking ?? modelsReady ? 'Active' : 'Standby'}
              </span>
            </div>

            {/* 2. Fall */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Fall Detection</p>
                <p className="text-[10px] text-slate-400">Biomechanical rules</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                Active
              </span>
            </div>

            {/* 3. Violence */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Violence & Fight</p>
                <p className="text-[10px] text-slate-400">ResNet3D + Transformer</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                Active
              </span>
            </div>

            {/* 4. Fire */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Fire Detection</p>
                <p className="text-[10px] text-slate-400">Spectral ONNX Engine</p>
              </div>
              <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${modelStatuses.fire_detection ?? modelsReady ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                {modelStatuses.fire_detection ?? modelsReady ? 'Active' : 'Standby'}
              </span>
            </div>

            {/* 5. Smoke */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Smoke Detection</p>
                <p className="text-[10px] text-slate-400">Temporal persistence</p>
              </div>
              <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${modelStatuses.smoke_detection ?? modelsReady ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                {modelStatuses.smoke_detection ?? modelsReady ? 'Active' : 'Standby'}
              </span>
            </div>

            {/* 6. Dog Attack */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Dog Attack</p>
                <p className="text-[10px] text-slate-400">Proximity & burst rules</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                Active
              </span>
            </div>

            {/* 7. Object Detection */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Object Detection</p>
                <p className="text-[10px] text-slate-400">YOLO26n · Dog/Person/Zone</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                Active
              </span>
            </div>

            {/* 8. Incident Pipeline */}
            <div className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 p-3">
              <div>
                <p className="text-xs font-bold text-slate-800">Backend Ingest</p>
                <p className="text-[10px] text-slate-400">Express /api/v1/ai/detection</p>
              </div>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                Synchronized
              </span>
            </div>
          </div>
        </div>

        {/* QUICK MODEL VERIFICATION / TEST SCENARIOS */}
        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
          <h3 className="text-sm font-bold text-slate-900 mb-1">Live Pipeline Model Verification</h3>
          <p className="text-xs text-slate-500 mb-4">
            Trigger real staged scenarios through the unified Python inference pipeline to verify that each detection category records an incident and appears in the dashboard.
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(6, 'Fall Detection')}
              className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition disabled:opacity-50"
            >
              {testingScenario === 6 ? 'Testing...' : 'Test Fall (#6)'}
            </button>

            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(10, 'Dog Attack')}
              className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition disabled:opacity-50"
            >
              {testingScenario === 10 ? 'Testing...' : 'Test Dog (#10)'}
            </button>

            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(15, 'Altercation')}
              className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition disabled:opacity-50"
            >
              {testingScenario === 15 ? 'Testing...' : 'Test Fight (#15)'}
            </button>

            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(21, 'Fire Hazard')}
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-700 hover:bg-rose-100 transition disabled:opacity-50"
            >
              {testingScenario === 21 ? 'Testing...' : 'Test Fire (#21)'}
            </button>

            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(22, 'Smoke Hazard')}
              className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs font-bold text-amber-700 hover:bg-amber-100 transition disabled:opacity-50"
            >
              {testingScenario === 22 ? 'Testing...' : 'Test Smoke (#22)'}
            </button>

            <button
              type="button"
              disabled={testingScenario !== null}
              onClick={() => handleTriggerScenario(23, 'Violence Model')}
              className="rounded-xl border border-purple-200 bg-purple-50 px-3.5 py-2 text-xs font-bold text-purple-700 hover:bg-purple-100 transition disabled:opacity-50"
            >
              {testingScenario === 23 ? 'Testing...' : 'Test Violence (#23)'}
            </button>
          </div>
        </div>
      </div>
    )}

    {/* TAB 2: OFFLINE VIDEO UPLOAD ANALYSIS (Preserved functionality) */}
    {activeTab === 'upload_video' && (
      <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-sm space-y-6">
        <div>
          <h3 className="text-base font-bold text-slate-900">Recorded Video File Analysis</h3>
          <p className="text-xs text-slate-500">
            Upload a recorded MP4/AVI/MKV video clip to analyze with the ResNet3D + Transformer violence classifier.
          </p>
        </div>

        <div className="flex flex-col sm:flex-row items-center gap-4">
          <label className="cursor-pointer inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-xs font-bold text-slate-700 hover:bg-slate-50 shadow-sm transition">
            <Upload size={15} />
            <span>{uploadFile ? uploadFile.name : 'Select Video File'}</span>
            <input
              type="file"
              accept="video/*"
              onChange={handleFileSelect}
              className="hidden"
            />
          </label>

          {uploadFile && (
            <button
              type="button"
              disabled={isAnalyzingVideo}
              onClick={handleUploadAnalyze}
              className="inline-flex items-center gap-2 rounded-xl bg-[#a94064] px-4 py-2.5 text-xs font-bold text-white hover:bg-[#8f3454] shadow-sm transition disabled:opacity-50"
            >
              {isAnalyzingVideo ? (
                <>
                  <RefreshCw size={14} className="animate-spin" />
                  <span>Analyzing Video...</span>
                </>
              ) : (
                <>
                  <Play size={14} />
                  <span>Analyze Video</span>
                </>
              )}
            </button>
          )}
        </div>

        {uploadError && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
            {uploadError}
          </div>
        )}

        {uploadResult && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs space-y-2">
            <div className="flex items-center justify-between font-bold">
              <span>Result: {uploadResult.preliminary_result?.toUpperCase()}</span>
              <span className={uploadResult.qualifies_as_incident ? 'text-rose-600' : 'text-emerald-600'}>
                {uploadResult.severity_assessment}
              </span>
            </div>
            <p className="text-slate-600">{uploadResult.policy_explanation}</p>
            <div className="flex items-center gap-4 text-slate-400 text-[11px] pt-2 border-t border-slate-200">
              <span>Violence Prob: {(uploadResult.violence_prob * 100).toFixed(1)}%</span>
              <span>Uncertainty: {uploadResult.uncertainty_score}</span>
              <span>Latency: {uploadResult.processing_time_ms} ms</span>
            </div>
          </div>
        )}
      </div>
    )}
  </div>
)
}
