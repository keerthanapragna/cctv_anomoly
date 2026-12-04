import {
  getNotifications,
  getUnreadNotificationCount,
  markNotificationAsRead,
  markAllNotificationsAsRead,
} from '../services/notificationService.js'
import { Notification } from '../models/Notification.js'
import { successResponse, errorResponse } from '../utils/apiResponse.js'

/**
 * 1. GET /api/v1/notifications
 * List persistent in-app notifications with newest first, unread count, and optional filters.
 */
export async function listNotifications(req, res, next) {
  try {
    const { isRead, limit, page } = req.query
    const result = await getNotifications({
      isRead,
      limit,
      page,
      user: req.user,
    })

    return successResponse(res, {
      message: 'Notifications retrieved successfully.',
      data: result,
    })
  } catch (err) {
    next(err)
  }
}

/**
 * 2. GET /api/v1/notifications/unread-count
 * Query current unread notification count.
 */
export async function getUnreadCount(req, res, next) {
  try {
    const unreadCount = await getUnreadNotificationCount()
    return successResponse(res, {
      data: { unreadCount },
    })
  } catch (err) {
    next(err)
  }
}

/**
 * 3. PATCH /api/v1/notifications/:id/read
 * Mark a single notification as read by notificationId, _id, or incidentId.
 */
export async function markAsRead(req, res, next) {
  try {
    const { id } = req.params
    if (!id) {
      return errorResponse(res, {
        statusCode: 400,
        message: 'Notification ID parameter is required.',
      })
    }

    const result = await markNotificationAsRead(id)
    if (!result) {
      return errorResponse(res, {
        statusCode: 404,
        message: `Notification not found for identifier '${id}'.`,
      })
    }

    return successResponse(res, {
      message: 'Notification marked as read.',
      data: result,
    })
  } catch (err) {
    next(err)
  }
}

/**
 * 4. PATCH /api/v1/notifications/read-all (also POST)
 * Mark all unread notifications as read.
 */
export async function markAllAsRead(req, res, next) {
  try {
    const result = await markAllNotificationsAsRead()
    return successResponse(res, {
      message: `Marked ${result.markedCount} notifications as read.`,
      data: result,
    })
  } catch (err) {
    next(err)
  }
}

/**
 * 5. DELETE /api/v1/notifications/:id
 * Delete a specific notification by ID.
 */
export async function deleteNotification(req, res, next) {
  try {
    const { id } = req.params
    const deleted = await Notification.findOneAndDelete({
      $or: [
        { _id: id.match(/^[0-9a-fA-F]{24}$/) ? id : null },
        { notificationId: id.toUpperCase() },
        { incidentId: id.toUpperCase() },
      ].filter(Boolean),
    })

    if (!deleted) {
      return errorResponse(res, {
        statusCode: 404,
        message: `Notification '${id}' not found.`,
      })
    }

    const unreadCount = await getUnreadNotificationCount()
    return successResponse(res, {
      message: 'Notification removed.',
      data: { deletedId: deleted.notificationId, unreadCount },
    })
  } catch (err) {
    next(err)
  }
}
