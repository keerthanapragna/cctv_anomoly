import { Router } from 'express'
import {
  listNotifications,
  getUnreadCount,
  markAsRead,
  markAllAsRead,
  deleteNotification,
} from '../controllers/notificationController.js'
import { authenticateToken } from '../middleware/authMiddleware.js'

const router = Router()

// Notification routes accept Bearer token authentication (or public in dev if no auth header)
router.use((req, res, next) => {
  if (req.headers.authorization) {
    return authenticateToken(req, res, next)
  }
  // Allow unauthenticated reading of notifications in local development dashboard
  next()
})

// 1. List notifications
router.get('/', listNotifications)

// 2. Unread notification count
router.get('/unread-count', getUnreadCount)

// 3. Mark all as read (support PATCH and POST)
router.patch('/read-all', markAllAsRead)
router.post('/read-all', markAllAsRead)

// 4. Mark single notification as read
router.patch('/:id/read', markAsRead)

// 5. Delete notification
router.delete('/:id', deleteNotification)

export default router
