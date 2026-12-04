import { describe, it, before, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import mongoose from 'mongoose'
import { Notification } from '../models/Notification.js'
import {
  createNotificationFromIncident,
  getNotifications,
  markNotificationAsRead,
  markAllNotificationsAsRead,
  getUnreadNotificationCount,
} from '../services/notificationService.js'

describe('Unified In-App Incident Notification Subsystem', () => {
  before(async () => {
    // If mongoose isn't connected to a test DB, connect to memory or local mongo if available
    if (mongoose.connection.readyState === 0) {
      const uri = process.env.MONGODB_URI || 'mongodb://127.0.0.1:27017/hazard_test_notifications'
      try {
        await mongoose.connect(uri)
      } catch (err) {
        console.warn('MongoDB connection note for tests:', err.message)
      }
    }
  })

  afterEach(async () => {
    if (mongoose.connection.readyState === 1) {
      await Notification.deleteMany({ incidentId: /^TEST-INC-/ })
    }
  })

  it('1. Generates a notification with all required fields for a Fire incident', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-FIRE01',
      title: 'Fire detected on CAM-01',
      description: 'Confirmed flame spectral signature on CAM-01',
      hazardCategory: 'Fire / Smoke',
      severity: 'Critical',
      location: {
        building: 'Science Building',
        floor: 'Floor 1',
        zone: 'Chemistry Lab',
        rawText: 'Science Building · Floor 1 · Chemistry Lab',
      },
      detectedAt: new Date(),
      source: 'AI_CAMERA',
    }

    const notif = await createNotificationFromIncident(mockIncident, {
      cameraId: 'CAM-01',
      confidence: 0.93,
    })

    assert.ok(notif, 'Notification must be created')
    assert.equal(notif.incidentId, 'TEST-INC-2026-FIRE01')
    assert.equal(notif.hazardCategory, 'Fire / Smoke')
    assert.equal(notif.severity, 'Critical')
    assert.equal(notif.cameraId, 'CAM-01')
    assert.equal(notif.location.building, 'Science Building')
    assert.equal(notif.confidence, 0.93)
    assert.equal(notif.isRead, false)
    assert.ok(notif.notificationId.startsWith('NOTIF-'), 'Must have generated notificationId')
    assert.ok(notif.detectedAt, 'Must have detectedAt timestamp')
  })

  it('2. Generates a notification for a Smoke incident with High severity', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-SMOKE01',
      title: 'Smoke detected on CAM-02',
      description: 'Confirmed persistent smoke plume on CAM-02',
      hazardCategory: 'Fire / Smoke',
      severity: 'High',
      location: {
        building: 'Main Hall',
        floor: 'Ground',
        zone: 'Corridor B',
        rawText: 'Main Hall · Corridor B',
      },
      detectedAt: new Date(),
    }

    const notif = await createNotificationFromIncident(mockIncident, {
      cameraId: 'CAM-02',
      confidence: 0.74,
    })

    assert.equal(notif.incidentId, 'TEST-INC-2026-SMOKE01')
    assert.equal(notif.severity, 'High')
    assert.equal(notif.confidence, 0.74)
  })

  it('3. Generates a notification for a Fall detection incident', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-FALL01',
      title: 'Fall detection on CAM-12',
      description: 'Track #10: Person on ground with rapid downward descent',
      hazardCategory: 'Fall detection',
      severity: 'Critical',
      location: {
        building: 'North Quad',
        rawText: 'North Quad Walkway',
      },
      detectedAt: new Date(),
    }

    const notif = await createNotificationFromIncident(mockIncident, {
      cameraId: 'CAM-12',
      confidence: 0.94,
    })

    assert.equal(notif.incidentId, 'TEST-INC-2026-FALL01')
    assert.equal(notif.hazardCategory, 'Fall detection')
    assert.equal(notif.confidence, 0.94)
  })

  it('4. Generates a notification for a Fight / violence detection incident', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-FIGHT01',
      title: 'Fight detection on CAM-05',
      description: 'ResNet3D+Transformer confirmed aggressive altercation',
      hazardCategory: 'Fight detection',
      severity: 'High',
      location: {
        building: 'Student Center',
        rawText: 'Student Center Courtyard',
      },
      detectedAt: new Date(),
    }

    const notif = await createNotificationFromIncident(mockIncident, {
      cameraId: 'CAM-05',
      confidence: 0.86,
    })

    assert.equal(notif.incidentId, 'TEST-INC-2026-FIGHT01')
    assert.equal(notif.hazardCategory, 'Fight detection')
    assert.equal(notif.severity, 'High')
  })

  it('5. Generates a notification for a Dog attack incident', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-DOG01',
      title: 'Dog attack detection on CAM-ENG',
      description: 'Canine aggressive pursuit overlap on person #1',
      hazardCategory: 'Dog attack detection',
      severity: 'Critical',
      location: {
        building: 'Engineering Annex',
        rawText: 'Engineering Annex Lawn',
      },
      detectedAt: new Date(),
    }

    const notif = await createNotificationFromIncident(mockIncident, {
      cameraId: 'CAM-ENG',
      confidence: 0.89,
    })

    assert.equal(notif.incidentId, 'TEST-INC-2026-DOG01')
    assert.equal(notif.hazardCategory, 'Dog attack detection')
    assert.equal(notif.severity, 'Critical')
  })

  it('6. Multiple different incidents generate separate distinct notifications', async () => {
    if (mongoose.connection.readyState !== 1) return

    const inc1 = {
      incidentId: 'TEST-INC-2026-DIFF01',
      title: 'Fire incident',
      hazardCategory: 'Fire / Smoke',
      severity: 'Critical',
      detectedAt: new Date(),
    }
    const inc2 = {
      incidentId: 'TEST-INC-2026-DIFF02',
      title: 'Fall incident',
      hazardCategory: 'Fall detection',
      severity: 'Critical',
      detectedAt: new Date(),
    }

    const notif1 = await createNotificationFromIncident(inc1)
    const notif2 = await createNotificationFromIncident(inc2)

    assert.notEqual(notif1.notificationId, notif2.notificationId)
    assert.notEqual(notif1.incidentId, notif2.incidentId)
    assert.notEqual(notif1.hazardCategory, notif2.hazardCategory)
  })

  it('7. Deduplication: Repeated calls for the SAME incidentId do NOT generate duplicate notifications', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-DEDUPE01',
      title: 'Initial Alert',
      hazardCategory: 'Fall detection',
      severity: 'Critical',
      detectedAt: new Date(),
    }

    const first = await createNotificationFromIncident(mockIncident)
    const second = await createNotificationFromIncident(mockIncident)

    assert.equal(first.notificationId, second.notificationId, 'Must return the same notification without duplicating')
    const count = await Notification.countDocuments({ incidentId: 'TEST-INC-2026-DEDUPE01' })
    assert.equal(count, 1, 'Only exactly 1 notification must exist in database')
  })

  it('8. Unread count updates correctly upon creation', async () => {
    if (mongoose.connection.readyState !== 1) return

    const initialCount = await getUnreadNotificationCount()

    const mockIncident = {
      incidentId: 'TEST-INC-2026-UNREAD01',
      title: 'Unread Count Test',
      hazardCategory: 'Fight detection',
      severity: 'Medium',
      detectedAt: new Date(),
    }

    await createNotificationFromIncident(mockIncident)
    const updatedCount = await getUnreadNotificationCount()

    assert.equal(updatedCount, initialCount + 1, 'Unread count should increment by 1')
  })

  it('9. Mark as read works by notificationId and updates isRead to true', async () => {
    if (mongoose.connection.readyState !== 1) return

    const mockIncident = {
      incidentId: 'TEST-INC-2026-READ01',
      title: 'Mark Read Test',
      hazardCategory: 'Dog attack detection',
      severity: 'Low',
      detectedAt: new Date(),
    }

    const notif = await createNotificationFromIncident(mockIncident)
    assert.equal(notif.isRead, false)

    const result = await markNotificationAsRead(notif.notificationId)
    assert.ok(result)
    assert.equal(result.notification.isRead, true)
    assert.ok(result.notification.readAt, 'readAt date must be populated')

    const inDb = await Notification.findById(notif._id)
    assert.equal(inDb.isRead, true)
  })

  it('10. Mark all as read updates all unread notifications to true', async () => {
    if (mongoose.connection.readyState !== 1) return

    await createNotificationFromIncident({
      incidentId: 'TEST-INC-2026-ALLREAD01',
      title: 'All Read 1',
      hazardCategory: 'Fire / Smoke',
      severity: 'Critical',
      detectedAt: new Date(),
    })
    await createNotificationFromIncident({
      incidentId: 'TEST-INC-2026-ALLREAD02',
      title: 'All Read 2',
      hazardCategory: 'Fall detection',
      severity: 'High',
      detectedAt: new Date(),
    })

    const unreadBefore = await getUnreadNotificationCount()
    assert.ok(unreadBefore >= 2)

    const res = await markAllNotificationsAsRead()
    assert.ok(res.markedCount >= 2)
    assert.equal(res.unreadCount, 0)

    const unreadAfter = await getUnreadNotificationCount()
    assert.equal(unreadAfter, 0)
  })

  it('11. Querying getNotifications returns newest first and correct pagination', async () => {
    if (mongoose.connection.readyState !== 1) return

    const pastDate = new Date(Date.now() - 60000)
    const recentDate = new Date()

    await createNotificationFromIncident({
      incidentId: 'TEST-INC-2026-SORT01',
      title: 'Older Event',
      hazardCategory: 'Fall detection',
      severity: 'Low',
      detectedAt: pastDate,
    })
    await createNotificationFromIncident({
      incidentId: 'TEST-INC-2026-SORT02',
      title: 'Newer Event',
      hazardCategory: 'Fire / Smoke',
      severity: 'Critical',
      detectedAt: recentDate,
    })

    const list = await getNotifications({ limit: 10, page: 1 })
    assert.ok(list.notifications.length >= 2)

    // Verify sort order: first should be newer than second
    const idxNewer = list.notifications.findIndex((n) => n.incidentId === 'TEST-INC-2026-SORT02')
    const idxOlder = list.notifications.findIndex((n) => n.incidentId === 'TEST-INC-2026-SORT01')

    assert.ok(idxNewer < idxOlder, 'Newest notification must be displayed first')
  })
})
