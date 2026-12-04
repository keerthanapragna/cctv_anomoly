import { Notification } from '../models/Notification.js'
import { broadcastSse } from '../controllers/aiController.js'

/**
 * Creates and stores a persistent notification for a confirmed incident.
 * Guarantees deduplication: only ONE notification is ever created per incidentId.
 */
export async function createNotificationFromIncident(incident, options = {}) {
  if (!incident || !incident.incidentId) {
    throw new Error('Valid incident record is required to create a notification.')
  }

  // 1. Deduplication Check: Prevent duplicate notifications for the same incident record
  const existing = await Notification.findOne({ incidentId: incident.incidentId })
  if (existing) {
    return existing
  }

  // 2. Generate sequential unique Notification ID
  const year = new Date().getFullYear()
  const count = await Notification.countDocuments()
  const notificationId = `NOTIF-${year}-${String(count + 1).padStart(4, '0')}`

  // 3. Extract metadata
  const cameraId =
    options.cameraId ||
    incident.evidenceMetadata?.sensorId ||
    incident.sensor ||
    'CAM-01'

  const locationObj = incident.location || {
    building: 'Main Campus',
    floor: '',
    zone: cameraId,
    rawText: `${cameraId} Zone`,
  }

  const confidence =
    options.confidence !== undefined && options.confidence !== null
      ? parseFloat(Number(options.confidence).toFixed(2))
      : null

  const title = incident.title || `${incident.hazardCategory} detected on ${cameraId}`
  const description =
    incident.description ||
    `Automated detection of ${incident.hazardCategory} on ${cameraId}. Severity: ${incident.severity}.`

  const detectedAt = incident.detectedAt ? new Date(incident.detectedAt) : new Date()

  // 4. Create persistent record in MongoDB
  const notification = await Notification.create({
    notificationId,
    incidentId: incident.incidentId,
    incidentRef: incident._id || null,
    hazardCategory: incident.hazardCategory,
    severity: incident.severity || 'Medium',
    cameraId,
    location: {
      building: locationObj.building || 'Main Campus',
      floor: locationObj.floor || '',
      zone: locationObj.zone || cameraId,
      rawText: locationObj.rawText || `${cameraId} Zone`,
    },
    confidence,
    title,
    description,
    isRead: false,
    readAt: null,
    detectedAt,
    recipientRole: options.recipientRole || null,
    metadata: {
      source: incident.source || 'AI_CAMERA',
      ...(options.metadata || {}),
    },
  })

  // 5. Broadcast real-time push to all connected dashboard SSE clients
  try {
    broadcastSse('notification', {
      notificationId: notification.notificationId,
      incidentId: notification.incidentId,
      hazardCategory: notification.hazardCategory,
      severity: notification.severity,
      cameraId: notification.cameraId,
      location: notification.location,
      confidence: notification.confidence,
      title: notification.title,
      description: notification.description,
      isRead: notification.isRead,
      detectedAt: notification.detectedAt.toISOString(),
      createdAt: notification.createdAt.toISOString(),
    })
  } catch (err) {
    // Non-blocking if broadcast fails
    console.warn('Real-time SSE notification broadcast notice:', err.message)
  }

  return notification
}

/**
 * Retrieve notifications with pagination and read/unread filtering.
 */
export async function getNotifications({ isRead, limit = 50, page = 1, user } = {}) {
  const query = {}

  if (isRead !== undefined && isRead !== null) {
    query.isRead = String(isRead) === 'true'
  }

  const parsedLimit = Math.min(Math.max(parseInt(limit, 10) || 50, 1), 100)
  const parsedPage = Math.max(parseInt(page, 10) || 1, 1)
  const skip = (parsedPage - 1) * parsedLimit

  const [notifications, total, unreadCount] = await Promise.all([
    Notification.find(query)
      .sort({ detectedAt: -1, createdAt: -1 })
      .skip(skip)
      .limit(parsedLimit)
      .lean(),
    Notification.countDocuments(query),
    Notification.countDocuments({ isRead: false }),
  ])

  return {
    notifications,
    unreadCount,
    pagination: {
      total,
      page: parsedPage,
      limit: parsedLimit,
      totalPages: Math.ceil(total / parsedLimit),
    },
  }
}

/**
 * Mark a single notification as read by ID (supports _id, notificationId, or incidentId).
 */
export async function markNotificationAsRead(identifier) {
  let notification = null

  if (/^[0-9a-fA-F]{24}$/.test(identifier)) {
    notification = await Notification.findById(identifier)
  }

  if (!notification) {
    notification = await Notification.findOne({
      $or: [
        { notificationId: identifier.toUpperCase() },
        { incidentId: identifier.toUpperCase() },
      ],
    })
  }

  if (!notification) {
    return null
  }

  if (!notification.isRead) {
    notification.isRead = true
    notification.readAt = new Date()
    await notification.save()
  }

  const unreadCount = await Notification.countDocuments({ isRead: false })
  return { notification, unreadCount }
}

/**
 * Mark all unread notifications as read.
 */
export async function markAllNotificationsAsRead() {
  const result = await Notification.updateMany(
    { isRead: false },
    { $set: { isRead: true, readAt: new Date() } }
  )

  return {
    markedCount: result.modifiedCount || 0,
    unreadCount: 0,
  }
}

/**
 * Query current unread notification count.
 */
export async function getUnreadNotificationCount() {
  return await Notification.countDocuments({ isRead: false })
}
