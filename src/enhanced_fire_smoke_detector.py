"""
Enhanced Fire & Smoke Detector Module
Provides:
1. Independent, asymmetric confidence thresholds for fire and smoke.
2. Blue gas flame & spectral color analysis to resolve stove flame vs. smoke confusion.
3. Temporal confirmation & hysteresis tracking across consecutive video frames.
4. Faint smoke retention with low-confidence early-warning tracking.
5. Persistent track IDs and alert deduplication across intermittent frame drops.
"""

import time
import cv2
import numpy as np
import onnxruntime as ort
from typing import List, Dict, Any, Optional, Tuple


def letterbox(im: np.ndarray, new_shape: Tuple[int, int] = (320, 320), color: Tuple[int, int, int] = (114, 114, 114)):
    """Resizes and pads image to target shape maintaining aspect ratio."""
    shape = im.shape[:2]
    r = min(new_shape[0] / shape[0], new_shape[1] / shape[1])
    new_unpad = int(round(shape[1] * r)), int(round(shape[0] * r))
    dw, dh = new_shape[1] - new_unpad[0], new_shape[0] - new_unpad[1]
    dw /= 2
    dh /= 2
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    im_resized = cv2.resize(im, new_unpad, interpolation=cv2.INTER_LINEAR)
    im_padded = cv2.copyMakeBorder(im_resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return im_padded, r, (dw, dh)


def box_iou(b1, b2):
    """Calculates IoU between two [x1, y1, x2, y2] boxes."""
    xA = max(b1[0], b2[0])
    yA = max(b1[1], b2[1])
    xB = min(b1[2], b2[2])
    yB = min(b1[3], b2[3])
    inter = max(0.0, xB - xA) * max(0.0, yB - yA)
    areaA = (b1[2] - b1[0]) * (b1[3] - b1[1])
    areaB = (b2[2] - b2[0]) * (b2[3] - b2[1])
    union = areaA + areaB - inter
    return inter / max(1e-5, union)


def analyze_gas_flame_roi(roi_bgr: np.ndarray) -> Tuple[bool, float]:
    """
    Analyzes whether a candidate ROI contains blue gas flame characteristics:
    - Localized to bounding box region.
    - High contrast & dynamic range characteristic of emissive combustion (not flat reflection).
    - Peak brightness >= 200 (combustion emission) and luminance std >= 30.
    - High concentration of blue/cyan chemiluminescent combustion in HSV space (Hue 90-135).
    - Blue channel dominance (B > R * 1.20) in high-luminance pixels.
    Returns: (is_gas_flame, blue_ratio)
    """
    if roi_bgr is None or roi_bgr.size == 0:
        return False, 0.0

    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2]

    # Emissive combustion check: flame must have high peak intensity and luminance variance
    if np.max(v) < 200 or np.std(v) < 30.0:
        return False, 0.0

    # Blue flame mask in OpenCV HSV
    lower_blue = np.array([90, 40, 80])
    upper_blue = np.array([135, 255, 255])
    mask = cv2.inRange(hsv, lower_blue, upper_blue)

    blue_pixels = int(np.count_nonzero(mask))
    total_pixels = max(1, roi_bgr.shape[0] * roi_bgr.shape[1])
    ratio = blue_pixels / total_pixels

    # Blue dominance in bright flame pixels
    b, g, r = cv2.split(roi_bgr)
    bright_mask = (v > 100)
    if np.count_nonzero(bright_mask) > 10:
        b_mean = float(np.mean(b[bright_mask]))
        r_mean = float(np.mean(r[bright_mask]))
        blue_dominance = (b_mean > r_mean * 1.20)
    else:
        blue_dominance = False

    is_gas_flame = (ratio > 0.04 and blue_dominance)
    return is_gas_flame, ratio


class EnhancedFireSmokeDetector:
    def __init__(
        self,
        model_path: str = "best.onnx",
        conf_fire: float = 0.40,
        conf_smoke_faint: float = 0.28,
        conf_smoke_confirmed: float = 0.45,
        iou_thresh: float = 0.45,
        temporal_window: int = 5,
        required_persistence: int = 3,
    ):
        self.session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.conf_fire = conf_fire
        self.conf_smoke_faint = conf_smoke_faint
        self.conf_smoke_confirmed = conf_smoke_confirmed
        self.iou_thresh = iou_thresh
        self.temporal_window = temporal_window
        self.required_persistence = required_persistence

        # Persistent track management
        self.next_track_id = 1
        self.tracks: Dict[int, Dict[str, Any]] = {}  # track_id -> track dict
        self.frame_counter = 0

    def predict(
        self,
        frame: np.ndarray,
        enable_temporal: bool = True,
        enable_spectral_check: bool = True,
    ) -> Tuple[List[Dict[str, Any]], float]:
        """
        Runs inference and applies advanced filtering.
        Returns:
            detections (list of dicts): Confirmed and tracked detections.
            inference_ms (float): Pure inference time in milliseconds.
        """
        self.frame_counter += 1
        orig_h, orig_w = frame.shape[:2]

        # 1. Preprocessing
        img_lb, ratio, (dw, dh) = letterbox(frame, (320, 320))
        blob = cv2.cvtColor(img_lb, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.transpose(blob, (2, 0, 1))[None, ...]

        # 2. Model Forward
        t0 = time.perf_counter()
        raw_out = self.session.run(None, {self.input_name: blob})[0][0]  # Shape: (6, 2100)
        dt_ms = (time.perf_counter() - t0) * 1000.0

        boxes = raw_out[:4, :]      # (4, 2100) cx, cy, w, h
        fire_scores = raw_out[4, :] # (2100,)
        smoke_scores = raw_out[5, :]# (2100,)

        # 3. Post-processing & Candidate Extraction
        candidates = []
        num_anchors = raw_out.shape[1]
        conf_fire_cand = min(self.conf_fire, 0.25)
        conf_smoke_cand = min(self.conf_smoke_faint, 0.24)

        for i in range(num_anchors):
            f_score = float(fire_scores[i])
            s_score = float(smoke_scores[i])

            # Candidate filter: allow candidates down to conf_fire_cand or conf_smoke_cand
            if f_score < conf_fire_cand and s_score < conf_smoke_cand:
                continue

            cx, cy, w, h = boxes[:, i]
            # Convert from letterbox 320x320 back to original frame
            x1 = (cx - w / 2 - dw) / ratio
            y1 = (cy - h / 2 - dh) / ratio
            x2 = (cx + w / 2 - dw) / ratio
            y2 = (cy + h / 2 - dh) / ratio

            # Clamp
            x1 = max(0.0, min(float(orig_w), float(x1)))
            y1 = max(0.0, min(float(orig_h), float(y1)))
            x2 = max(0.0, min(float(orig_w), float(x2)))
            y2 = max(0.0, min(float(orig_h), float(y2)))

            if (x2 - x1) < 5 or (y2 - y1) < 5:
                continue

            # Class decision: evaluate fire and smoke independently
            assigned_class = "fire" if f_score >= s_score else "smoke"
            conf = max(f_score, s_score)

            candidates.append({
                "bbox": [x1, y1, x2, y2],
                "class": assigned_class,
                "conf": conf,
                "fire_score": f_score,
                "smoke_score": s_score,
            })

        # 4. Class-Aware Non-Maximum Suppression (NMS)
        # Allows co-located fire flames and smoke plumes to coexist without suppressing each other.
        candidates.sort(key=lambda d: d["conf"], reverse=True)
        nms_detections = []
        for cand in candidates:
            keep = True
            for accepted in nms_detections:
                if cand["class"] == accepted["class"] and box_iou(cand["bbox"], accepted["bbox"]) > self.iou_thresh:
                    keep = False
                    break
            if keep:
                nms_detections.append(cand)

        # 5. Localized Spectral, Occlusion & Gas Flame Analysis
        final_detections = []
        frame_area = max(1.0, float(orig_w * orig_h))
        for det in nms_detections:
            x1, y1, x2, y2 = [int(v) for v in det["bbox"]]
            roi = frame[y1:y2, x1:x2]

            # If model predicted "smoke", check if it's actually a localized blue gas flame
            if enable_spectral_check and det["class"] == "smoke":
                is_gas_flame, blue_ratio = analyze_gas_flame_roi(roi)
                if is_gas_flame:
                    det["class"] = "fire"
                    det["subtype"] = "gas_stove_flame"
                    det["correction"] = "blue_flame_spectral_correction"
                    det["blue_ratio"] = round(blue_ratio, 3)

            # Filter occluded / pitch-black camera smoke false positives
            if det["class"] == "smoke" and roi is not None and roi.size > 0:
                roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                roi_mean = float(np.mean(roi_gray))
                roi_std = float(np.std(roi_gray))
                roi_max = int(np.max(roi_gray))
                roi_area_ratio = ((x2 - x1) * (y2 - y1)) / frame_area
                if roi_mean < 20.0 and roi_max < 60:
                    continue
                if roi_area_ratio > 0.88 and det["conf"] < self.conf_smoke_confirmed and roi_std < 18.0:
                    continue

            # Assign static detection status
            if det["class"] == "fire":
                det["is_confirmed"] = (det["conf"] >= self.conf_fire or (det.get("subtype") == "gas_stove_flame" and det["conf"] >= 0.25))
                det["is_faint"] = (det["conf"] < self.conf_fire)
            elif det["class"] == "smoke":
                det["is_confirmed"] = (det["conf"] >= self.conf_smoke_confirmed)
                det["is_faint"] = (det["conf"] < self.conf_smoke_confirmed)

            final_detections.append(det)

        # 6. Temporal Confirmation (Multi-frame tracking & deduplication)
        if enable_temporal:
            final_detections = self._apply_temporal_tracking(final_detections)

        return final_detections, dt_ms

    def _apply_temporal_tracking(self, detections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Maintains persistent track IDs, enforces consecutive frame confirmation for faint smoke,
        and prevents duplicate alerts during camera frame drops or intermittent predictions.
        """
        matched_track_ids = set()
        active_dets = []

        # 1. Match current detections to existing active tracks via IoU (with centroid fallback for drifting smoke/flames)
        for det in detections:
            bbox = det["bbox"]
            det_cx = (bbox[0] + bbox[2]) * 0.5
            det_cy = (bbox[1] + bbox[3]) * 0.5
            det_scale = max(40.0, bbox[2] - bbox[0], bbox[3] - bbox[1])
            best_score = -1.0
            best_t_id = None

            for t_id, trk in self.tracks.items():
                if t_id in matched_track_ids:
                    continue
                iou = box_iou(bbox, trk["bbox"])
                if iou > 0.30:
                    if iou > best_score:
                        best_score = iou
                        best_t_id = t_id
                elif det["class"] == trk["class"]:
                    tbox = trk["bbox"]
                    trk_cx = (tbox[0] + tbox[2]) * 0.5
                    trk_cy = (tbox[1] + tbox[3]) * 0.5
                    trk_scale = max(40.0, tbox[2] - tbox[0], tbox[3] - tbox[1])
                    dist = float(np.hypot(det_cx - trk_cx, det_cy - trk_cy))
                    max_dist = max(det_scale, trk_scale) * 0.85
                    if dist <= max_dist:
                        prox_score = 0.25 * (1.0 - dist / max_dist)
                        if prox_score > best_score:
                            best_score = prox_score
                            best_t_id = t_id

            if best_t_id is not None:
                # Update existing track
                trk = self.tracks[best_t_id]
                trk["bbox"] = bbox
                trk["conf"] = det["conf"]
                trk["class"] = det["class"]
                trk["last_frame"] = self.frame_counter
                trk["missed_frames"] = 0
                trk["consecutive_hits"] += 1
                trk["total_hits"] += 1
                matched_track_ids.add(best_t_id)
                t_id = best_t_id
            else:
                # Initialize new track
                t_id = self.next_track_id
                self.next_track_id += 1
                trk = {
                    "track_id": t_id,
                    "bbox": bbox,
                    "class": det["class"],
                    "conf": det["conf"],
                    "first_frame": self.frame_counter,
                    "last_frame": self.frame_counter,
                    "missed_frames": 0,
                    "consecutive_hits": 1,
                    "total_hits": 1,
                    "alert_dispatched": False,
                    "alerted_classes": set(),
                }
                self.tracks[t_id] = trk
                matched_track_ids.add(t_id)

            # Determine confirmation status
            is_fire = (det["class"] == "fire" and det["conf"] >= self.conf_fire)
            is_fire_persistent = (
                det["class"] == "fire"
                and det["conf"] >= 0.25
                and trk["consecutive_hits"] >= self.required_persistence
            )
            is_gas_flame = (
                det["class"] == "fire"
                and det.get("subtype") == "gas_stove_flame"
                and det["conf"] >= 0.25
            )
            is_high_smoke = (det["class"] == "smoke" and det["conf"] >= self.conf_smoke_confirmed)
            # Faint smoke strictly requires consecutive_hits >= required_persistence (3 frames)
            is_faint_confirmed = (det["class"] == "smoke" and trk["consecutive_hits"] >= self.required_persistence)

            confirmed = is_fire or is_fire_persistent or is_gas_flame or is_high_smoke or is_faint_confirmed

            # Alert deduplication: is_new_alert is True EXACTLY ONCE per class when track becomes confirmed
            is_new_alert = False
            alerted_classes = trk.setdefault("alerted_classes", set())
            if confirmed and det["class"] not in alerted_classes:
                trk["alert_dispatched"] = True
                alerted_classes.add(det["class"])
                is_new_alert = True

            det["track_id"] = t_id
            det["temporally_confirmed"] = confirmed
            det["persistence_hits"] = trk["consecutive_hits"]
            det["total_hits"] = trk["total_hits"]
            det["is_new_alert"] = is_new_alert
            det["alert_dispatched"] = trk["alert_dispatched"]

            active_dets.append(det)

        # 2. Update unmatched tracks (handle missing / dropped frames)
        for t_id, trk in list(self.tracks.items()):
            if t_id not in matched_track_ids:
                trk["missed_frames"] += 1
                # If an unconfirmed candidate misses a frame, reset consecutive hits!
                if not trk["alert_dispatched"]:
                    trk["consecutive_hits"] = 0

                # Prune tracks that have been absent for longer than temporal_window frames
                if trk["missed_frames"] > self.temporal_window:
                    del self.tracks[t_id]

        return active_dets
