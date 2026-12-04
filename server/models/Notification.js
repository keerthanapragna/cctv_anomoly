import mongoose from 'mongoose'
import { SEVERITIES, HAZARD_CATEGORIES } from '../config/constants.js'

const notificationSchema = new mongoose.Schema(
  {
    notificationId: {
      type: String,
      required: [true, 'Notification ID is required'],
      unique: true,
      uppercase: true,
      trim: true,
      index: true,
    },
    incidentId: {
      type: String,
      required: [true, 'Associated Incident ID is required'],
      uppercase: true,
      trim: true,
      index: true,
    },
    incidentRef: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'Incident',
      required: false,
    },
    hazardCategory: {
      type: String,
      required: [true, 'Hazard category is required'],
      index: true,
    },
    severity: {
      type: String,
      enum: {
        values: Object.values(SEVERITIES),
        message: 'Invalid severity: {VALUE}',
      },
      required: [true, 'Severity is required'],
      index: true,
    },
    cameraId: {
      type: String,
      trim: true,
      default: '',
      index: true,
    },
    location: {
      building: { type: String, trim: true, default: 'Main Campus' },
      floor: { type: String, trim: true, default: '' },
      zone: { type: String, trim: true, default: '' },
      rawText: { type: String, trim: true, default: 'Campus Perimeter' },
    },
    confidence: {
      type: Number,
      min: 0,
      max: 1,
      default: null,
    },
    title: {
      type: String,
      required: [true, 'Notification title is required'],
      trim: true,
      maxlength: [200, 'Title cannot exceed 200 characters'],
    },
    description: {
      type: String,
      trim: true,
      default: '',
      maxlength: [2000, 'Description cannot exceed 2000 characters'],
    },
    isRead: {
      type: Boolean,
      default: false,
      index: true,
    },
    readAt: {
      type: Date,
      default: null,
    },
    detectedAt: {
      type: Date,
      default: Date.now,
      index: true,
    },
    recipientRole: {
      type: String,
      default: null,
    },
    metadata: {
      type: mongoose.Schema.Types.Mixed,
      default: {},
    },
  },
  {
    timestamps: true,
  }
)

// Index for rapid newest-first queries
notificationSchema.index({ detectedAt: -1, isRead: 1 })

export const Notification = mongoose.model('Notification', notificationSchema)
