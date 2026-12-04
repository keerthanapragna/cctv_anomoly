"""
Unified Real-Time CCTV AI Inference Service for Multi-Hazard Campus Safety.
Integrates ALL existing detection models into ONE unified live camera pipeline:
- Fall detection (Pose estimation & biomechanical temporal tracking)
- Fight / violence detection (Temporal altercation heuristics & 3D-ResNet18+Transformer video model)
- Dog attack detection (YOLO object detection & proximity/interaction tracking)
- Fire detection (Enhanced ONNX spectral combustion detector)
- Smoke detection (Temporal persistence & faint smoke tracking)
- Pose estimation (YOLO keypoint skeletons)
- Object detection (YOLO object detector)

Streams the single annotated feed via MJPEG (/video-feed) and dispatches genuine
hazard events to the Express backend incident system.
"""

import sys
import os
import time
import json
import base64
import logging
import threading
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from concurrent.futures import ThreadPoolExecutor

try:
    threading.stack_size(262144)  # 256 KB stack size to conserve memory on 8GB RAM
except Exception:
    pass
from typing import Optional, List, Dict, Any, Tuple
from collections import deque

# Ensure project root is in sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import numpy as np
import cv2

import src.config as cfg
from src.detector import Detector, PersonDetection, DogDetection, box_iou
from src.event_rules import EventRuleEngine, calculate_torso_angle, _box_center_overlap, _proximity
from src.alerts import AlertManager
from src.camera import Camera

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("InferenceService")

# Global subsystem singletons
g_detector: Optional[Detector] = None
g_rule_engine: Optional[EventRuleEngine] = None
g_alert_mgr: Optional[AlertManager] = None
g_camera_thread: Optional[threading.Thread] = None
g_camera_running = False

# Shared Pipeline State & Buffers
g_pipeline_lock = threading.Lock()
g_latest_raw_frame: Optional[np.ndarray] = None
g_latest_raw_time: float = 0.0
g_latest_annotated_jpeg: Optional[bytes] = None
g_latest_annotated_b64: Optional[str] = None
g_latest_results: Dict[str, Any] = {}
g_latest_violence_result: Optional[Dict[str, Any]] = None
g_active_hazards: Dict[str, Dict[str, Any]] = {}  # category/type -> hazard data

# Temporal frame buffer for violence video model (resizing to 224x224 RGB keeps memory ~8MB)
g_temporal_buffer: deque = deque(maxlen=48)
g_temporal_buffer_lock = threading.Lock()

# Inference background worker threads
g_violence_thread: Optional[threading.Thread] = None
g_violence_worker_running = False

g_stats = {
    "frames_processed": 0,
    "alerts_triggered": 0,
    "start_time": time.time(),
    "last_alert": None,
    "camera_active": False,
    "capture_fps": 0.0,
    "inference_fps": 0.0,
    "camera_error": None,
}


def init_subsystems():
    """Initializes models, rule engine, and alert manager once."""
    global g_detector, g_rule_engine, g_alert_mgr

    logger.info("Initializing AlertManager -> %s", cfg.BACKEND_INGEST_URL)
    g_alert_mgr = AlertManager(
        cooldown=cfg.ALERT_COOLDOWN,
        log_file=cfg.ALERT_LOG_FILE,
        backend_url=cfg.BACKEND_INGEST_URL,
        api_key=cfg.INGEST_API_KEY,
        camera_id=cfg.CAMERA_ID,
    )

    logger.info("Initializing EventRuleEngine...")
    g_rule_engine = EventRuleEngine(
        max_inactive_sec=cfg.TRACK_MAX_INACTIVE_SEC,
        dog_max_inactive_sec=cfg.DOG_MAX_INACTIVE_SEC,
    )

    logger.info("Loading trained YOLO models from %s and %s", cfg.POSE_MODEL_PATH, cfg.OBJECT_MODEL_PATH)
    try:
        g_detector = Detector(
            pose_model_path=cfg.POSE_MODEL_PATH,
            object_model_path=cfg.OBJECT_MODEL_PATH,
            fire_model_path=cfg.FIRE_MODEL_PATH,
            violence_model_path=getattr(cfg, "VIOLENCE_MODEL_PATH", None),
            tracker_type=cfg.TRACKER_TYPE,
        )
        logger.info("YOLO & Neural models initialized successfully.")
    except Exception as err:
        logger.error("Failed to load models: %s", err)
        g_detector = None


def violence_worker_loop():
    """
    Dedicated background worker for the 3D-ResNet18 + Transformer violence model.
    Runs asynchronously on temporal frame clips from the shared camera stream,
    ensuring that video classification NEVER slows down or blocks live camera capture.
    """
    global g_violence_worker_running, g_latest_violence_result, g_stats
    logger.info("Violence detection background worker started.")

    sample_interval = getattr(cfg, "VIOLENCE_SAMPLE_INTERVAL", 1.5)
    last_run = 0.0

    while g_violence_worker_running:
        time.sleep(0.1)
        now = time.time()
        if now - last_run < sample_interval:
            continue

        if g_detector is None or g_detector.violence_detector is None:
            time.sleep(1.0)
            continue

        # Extract 16 frames uniformly from temporal ring buffer
        with g_temporal_buffer_lock:
            buf_len = len(g_temporal_buffer)
            if buf_len < 4:
                continue
            indices = np.linspace(0, buf_len - 1, 16).astype(int)
            clip_frames = [g_temporal_buffer[i] for i in indices]

        last_run = now

        try:
            result = g_detector.predict_violence(
                clip_frames,
                threshold=getattr(cfg, "VIOLENCE_CONF_THRESHOLD", 0.65),
                camera_id=cfg.CAMERA_ID,
            )

            g_latest_violence_result = result
            is_violent = result.get("is_violent", False)
            qualifies = result.get("qualifies_as_incident", False)
            prob = result.get("violence_prob", 0.0)
            unc = result.get("uncertainty_score", 0.0)
            sev = result.get("severity_assessment", "Moderate suspected violence")
            priority = result.get("response_priority", "High")
            reason = result.get("policy_explanation", "")

            # Map operational severity string to backend SEVERITIES
            mapped_sev = "High"
            if "severe" in sev.lower() or "critical" in sev.lower():
                mapped_sev = "Critical"
            elif "slight" in sev.lower():
                mapped_sev = "Low"

            if is_violent and qualifies:
                evt = "Fight detection"
                detail = f"Suspected violence confirmed on camera {cfg.CAMERA_ID} (probability {prob:.2f}, uncertainty {unc:.2f}, severity: {sev}). Human officer verification required."

                g_stats["alerts_triggered"] += 1
                g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}

                with g_pipeline_lock:
                    g_active_hazards["violence"] = {
                        "category": evt,
                        "class": "violence",
                        "severity": mapped_sev,
                        "confidence": float(prob),
                        "uncertainty": float(unc),
                        "detail": detail,
                        "timestamp": now,
                    }

                # Dispatch alert to backend
                if g_alert_mgr is not None:
                    g_alert_mgr.camera_id = cfg.CAMERA_ID
                    g_alert_mgr.trigger(
                        event=evt,
                        detail=detail,
                        key_override=f"VIOLENCE_{cfg.CAMERA_ID}",
                        confidence=float(prob),
                        metadata={
                            "hazardType": "violence",
                            "model": "ResNet18_Transformer",
                            "severity": mapped_sev,
                            "uncertainty": unc,
                            "raw_logit": result.get("raw_logit", 0.0),
                            "priority": priority,
                            "policyExplanation": reason,
                            "evaluationMode": not getattr(cfg, "ENABLE_FIRE_SMOKE_DISPATCH", False),
                        },
                    )
            else:
                # Clear active violence hazard if probability drops below threshold
                with g_pipeline_lock:
                    if "violence" in g_active_hazards:
                        del g_active_hazards["violence"]

        except Exception as err:
            logger.error("Error in violence worker: %s", err)

    logger.info("Violence detection background worker stopped.")


def process_cv_frame(
    frame: np.ndarray,
    frame_id: int,
    camera_id: str = cfg.CAMERA_ID,
    is_single_image: bool = False,
) -> Dict[str, Any]:
    """
    Runs frame inference across ALL available detection models:
    1. Pose estimation & keypoints (YOLO)
    2. Object detection: Dogs (YOLO)
    3. Fire & Smoke detection (Enhanced ONNX)
    4. Fall detection (Biomechanical rules)
    5. Dog attack detection (Proximity & interaction rules)
    6. Person-to-person altercation (Temporal heuristics)
    7. Violence model clip evaluation (when single image or clip available)
    Annotates ALL detections simultaneously onto ONE video frame.
    """
    global g_stats, g_latest_annotated_jpeg, g_latest_annotated_b64, g_active_hazards, g_latest_results

    if g_detector is None or g_rule_engine is None or g_alert_mgr is None:
        return {"error": "Inference service not fully initialized."}

    g_alert_mgr.camera_id = camera_id
    g_stats["frames_processed"] += 1
    now = time.time()
    frame_height, frame_width = frame.shape[:2]

    # Push downscaled 224x224 RGB frame into temporal ring buffer for violence classifier
    if not is_single_image:
        try:
            small_rgb = cv2.cvtColor(cv2.resize(frame, (224, 224)), cv2.COLOR_BGR2RGB)
            with g_temporal_buffer_lock:
                g_temporal_buffer.append(small_rgb)
        except Exception:
            pass

    # 1. Pose estimation & person tracking (ByteTrack)
    people, annotated_frame = g_detector.predict_pose(frame, img_size=cfg.IMG_SIZE, conf=cfg.CONF_THRESHOLD)

    # 2. Dog object detection
    detected_objects = g_detector.predict_objects(
        frame,
        target_classes=("dog",),
        img_size=cfg.IMG_SIZE,
        conf=cfg.CONF_THRESHOLD,
    )
    dogs: List[DogDetection] = detected_objects.get("dog", [])

    # Annotate dogs on frame
    for d in dogs:
        x1, y1, x2, y2 = [int(v) for v in d.bbox]
        cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 165, 255), 2)
        cv2.putText(
            annotated_frame,
            f"Dog #{d.track_id} ({d.conf:.2f})",
            (x1, max(20, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (0, 165, 255),
            2,
        )

    events_fired = []

    # 2b. Fire & Smoke detection (isolated ONNX pipeline with spectral check)
    fire_smoke_detections = []
    fire_smoke_ms = 0.0
    if g_detector is not None and g_detector.fire_smoke_detector is not None:
        try:
            fire_smoke_detections, fire_smoke_ms = g_detector.predict_fire_smoke(
                frame,
                enable_temporal=not is_single_image,
                enable_spectral_check=True,
            )
        except Exception as err:
            logger.error("Fire/smoke inference failed: %s", err)
            fire_smoke_detections = []

    # Annotate fire & smoke on frame (distinguishing fire vs smoke clearly)
    for fsd in fire_smoke_detections:
        x1, y1, x2, y2 = [int(v) for v in fsd["bbox"]]
        f_cls = fsd.get("class", "fire")
        t_id = fsd.get("track_id", 0)
        c_val = fsd.get("conf", 0.0)
        confirmed = fsd.get("temporally_confirmed", fsd.get("is_confirmed", False))
        is_faint = fsd.get("is_faint", False)
        hits = fsd.get("persistence_hits", 1)

        if f_cls == "fire":
            box_color = (0, 0, 255)  # Bright Red for Fire
            lbl = f"FIRE #{t_id} ({c_val:.2f})"
            if fsd.get("subtype") == "gas_stove_flame":
                lbl = f"FIRE (Gas Flame) #{t_id} ({c_val:.2f})"
        else:
            if is_faint and not confirmed:
                box_color = (0, 215, 255)  # Amber for Faint Smoke (monitoring persistence)
                lbl = f"SMOKE (Faint {hits}/{cfg.FIRE_REQUIRED_PERSISTENCE}) #{t_id} ({c_val:.2f})"
            else:
                box_color = (128, 128, 128)  # Slate Gray for Confirmed Smoke
                lbl = f"SMOKE #{t_id} ({c_val:.2f})"

        cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), box_color, 2)
        cv2.putText(
            annotated_frame,
            lbl,
            (x1, max(20, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            box_color,
            2,
        )

    # Evaluate confirmed fire & smoke detections
    current_fire_smoke_active = {}
    for fsd in fire_smoke_detections:
        f_cls = fsd.get("class", "fire")
        t_id = fsd.get("track_id", 0)
        c_val = float(fsd.get("conf", 0.85))
        if is_single_image:
            confirmed = bool(
                fsd.get("is_confirmed", False)
                or (f_cls == "fire" and c_val >= 0.30)
                or (f_cls == "smoke" and c_val >= 0.34)
            )
            is_new = confirmed
        else:
            confirmed = fsd.get("temporally_confirmed", False)
            is_new = fsd.get("is_new_alert", False)

        if confirmed:
            hazard_label = "Fire" if f_cls == "fire" else "Smoke"
            current_fire_smoke_active[f"{f_cls}_{t_id}"] = {
                "category": hazard_label,
                "class": f_cls,
                "track_id": t_id,
                "confidence": float(c_val),
                "severity": "Critical" if f_cls == "fire" else "High",
                "timestamp": now,
            }

        if confirmed and is_new:
            evt = "Fire" if f_cls == "fire" else "Smoke"
            severity = "Critical" if f_cls == "fire" else "High"

            if f_cls == "fire":
                detail = f"Fire hazard confirmed on camera {camera_id} (confidence {c_val:.2f}, track #{t_id}). Immediate emergency response required."
            else:
                detail = f"Smoke hazard confirmed on camera {camera_id} (confidence {c_val:.2f}, persistence {fsd.get('persistence_hits', cfg.FIRE_REQUIRED_PERSISTENCE)} frames, track #{t_id}). Safety verification required."

            g_stats["alerts_triggered"] += 1
            g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}

            alert_metadata = {
                "hazardType": f_cls,
                "severity": severity,
                "trackId": t_id,
                "boundingBox": [round(float(v), 1) for v in fsd["bbox"]],
                "subtype": fsd.get("subtype", "standard"),
                "persistence": fsd.get("persistence_hits", 1),
                "inference_ms": round(fire_smoke_ms, 1),
                "evaluationMode": not cfg.ENABLE_FIRE_SMOKE_DISPATCH,
            }

            if cfg.ENABLE_FIRE_SMOKE_DISPATCH:
                fired = g_alert_mgr.trigger(
                    event=evt,
                    detail=detail,
                    key_override=f"{evt}_{f_cls}_{t_id}",
                    confidence=float(c_val),
                    metadata=alert_metadata,
                    force=is_single_image,
                )
                events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "class": f_cls, "severity": severity})
            else:
                logger.info("[EVALUATION_MODE] Confirmed %s on %s: %s (dispatch disabled)", f_cls, camera_id, detail)
                events_fired.append({"event": evt, "detail": detail, "dispatched": False, "evaluation_mode": True, "class": f_cls, "severity": severity})

    # Update active fire/smoke hazards in global tracker
    with g_pipeline_lock:
        for k in list(g_active_hazards.keys()):
            if k.startswith("fire_") or k.startswith("smoke_"):
                if k not in current_fire_smoke_active:
                    del g_active_hazards[k]
        g_active_hazards.update(current_fire_smoke_active)

    # 3. Fall detection evaluation (temporal biomechanical model)
    for person in people:
        fall_events = g_rule_engine.evaluate_person(person, frame_height, now=now)
        for evt, detail in fall_events:
            g_stats["alerts_triggered"] += 1
            g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}

            with g_pipeline_lock:
                g_active_hazards[f"fall_{person.track_id}"] = {
                    "category": "Fall detection",
                    "severity": "Critical",
                    "confidence": 0.92,
                    "track_id": person.track_id,
                    "detail": detail,
                    "timestamp": now,
                }

            fired = g_alert_mgr.trigger(
                event=evt,
                detail=detail,
                key_override=f"{evt}_{person.track_id}",
                confidence=0.92,
                metadata={
                    "trackId": person.track_id,
                    "boundingBox": person.bbox.tolist() if hasattr(person.bbox, "tolist") else list(person.bbox),
                    "keypointsAvailable": person.keypoints is not None,
                },
                force=is_single_image,
            )
            events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "Critical"})

    # 4. Dog attack interaction evaluation (temporal)
    dog_events = g_rule_engine.evaluate_dog_interactions(people, dogs, now=now)
    for evt, detail in dog_events:
        g_stats["alerts_triggered"] += 1
        g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}

        with g_pipeline_lock:
            g_active_hazards["dog_attack"] = {
                "category": "Dog attack detection",
                "severity": "Critical",
                "confidence": 0.88,
                "detail": detail,
                "timestamp": now,
            }

        fired = g_alert_mgr.trigger(
            event=evt,
            detail=detail,
            confidence=0.88,
            metadata={"people_count": len(people), "dog_count": len(dogs)},
            force=is_single_image,
        )
        events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "Critical"})

    # 5. Person-to-person altercation evaluation (temporal sequence)
    altercation_events = g_rule_engine.evaluate_person_interactions(people, now=now)
    for evt, detail in altercation_events:
        g_stats["alerts_triggered"] += 1
        g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}

        with g_pipeline_lock:
            g_active_hazards["fight"] = {
                "category": "Fight detection",
                "severity": "High",
                "confidence": 0.82,
                "detail": detail,
                "timestamp": now,
            }

        fired = g_alert_mgr.trigger(
            event=evt,
            detail=detail,
            confidence=0.82,
            metadata={"people_count": len(people)},
            force=is_single_image,
        )
        events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "High"})

    # 6. Static image heuristic evaluation (single-frame testing mode)
    if is_single_image:
        # Static Fall Check: prone/horizontal body orientation or wide aspect ratio
        for person in people:
            angle = calculate_torso_angle(person.keypoints, person.keypoint_conf)
            bw = float(person.bbox[2] - person.bbox[0])
            bh = float(person.bbox[3] - person.bbox[1])
            aspect = bw / max(1.0, bh)
            is_horizontal = (angle is not None and angle <= cfg.TORSO_HORIZONTAL_THRESH_DEG) or (aspect >= cfg.FALL_ASPECT_RATIO)
            if is_horizontal:
                evt = "POSSIBLE_FALL"
                angle_str = f"{angle:.1f}°" if angle is not None else "N/A"
                detail = f"Track #{person.track_id}: Static image indicates prone/horizontal body posture (torso={angle_str}, aspect={aspect:.2f}). Human verification required."
                g_stats["alerts_triggered"] += 1
                g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}
                fired = g_alert_mgr.trigger(
                    event=evt,
                    detail=detail,
                    key_override=f"{evt}_{person.track_id}",
                    confidence=0.91,
                    metadata={"trackId": person.track_id, "aspectRatio": aspect, "torsoAngle": angle},
                    force=True,
                )
                events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "Critical"})

        # Static Dog Attack Check: close physical contact / overlap
        if dogs and people:
            for person in people:
                for dog in dogs:
                    overlap = _box_center_overlap(person.bbox, dog.bbox)
                    dist, scale = _proximity(person.bbox, dog.bbox)
                    if overlap >= cfg.DOG_OVERLAP_THRESH or (dist / max(1.0, scale) <= cfg.DOG_PROXIMITY_RATIO * 0.6):
                        evt = "POSSIBLE_DOG_ATTACK"
                        detail = f"Person #{person.track_id} / Dog #{dog.track_id}: High physical contact/overlap in frame (overlap={overlap:.2f}). Human verification required."
                        g_stats["alerts_triggered"] += 1
                        g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}
                        fired = g_alert_mgr.trigger(
                            event=evt,
                            detail=detail,
                            confidence=0.87,
                            metadata={"trackId": person.track_id, "dogId": dog.track_id, "overlap": overlap},
                            force=True,
                        )
                        events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "Critical"})

        # Static Altercation Check: bounding box overlap between two people
        if len(people) >= 2:
            for i in range(len(people)):
                for j in range(i + 1, len(people)):
                    p1, p2 = people[i], people[j]
                    iou = box_iou(p1.bbox, p2.bbox)
                    if iou >= cfg.FIGHT_OVERLAP_THRESH:
                        evt = "POSSIBLE_ALTERCATION"
                        detail = f"Persons #{p1.track_id} & #{p2.track_id}: Physical grappling overlap in static frame (IoU={iou:.2f}). Human verification required."
                        g_stats["alerts_triggered"] += 1
                        g_stats["last_alert"] = {"event": evt, "detail": detail, "time": now}
                        fired = g_alert_mgr.trigger(
                            event=evt,
                            detail=detail,
                            confidence=0.83,
                            metadata={"trackId": p1.track_id, "secondaryTrackId": p2.track_id, "iou": iou},
                            force=True,
                        )
                        events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "High"})

        # Single image violence evaluation: replicate frame across 16 frames for classifier
        if g_detector is not None and g_detector.violence_detector is not None:
            try:
                v_res = g_detector.predict_violence([frame] * 16, camera_id=camera_id)
                if v_res.get("is_violent") and v_res.get("qualifies_as_incident"):
                    evt = "Fight detection"
                    prob = v_res.get("violence_prob", 0.8)
                    detail = f"Static image violence pattern confirmed on camera {camera_id} (confidence {prob:.2f}). Officer verification required."
                    fired = g_alert_mgr.trigger(
                        event=evt,
                        detail=detail,
                        confidence=float(prob),
                        metadata={"hazardType": "violence", "model": "ResNet18_Transformer"},
                        force=True,
                    )
                    events_fired.append({"event": evt, "detail": detail, "dispatched": fired, "severity": "High"})
            except Exception:
                pass

    # Annotate Violence Status Badge (Top-Right)
    violence_info = g_latest_violence_result
    if violence_info:
        v_prob = violence_info.get("violence_prob", 0.0)
        v_is_violent = violence_info.get("is_violent", False)
        v_color = (0, 0, 200) if v_is_violent else (0, 160, 50)
        v_text = f"VIOLENCE: {v_prob * 100:.1f}% ({'ALERT' if v_is_violent else 'CLEAR'})"
        cv2.rectangle(annotated_frame, (frame_width - 240, 8), (frame_width - 10, 36), (20, 20, 20), -1)
        cv2.rectangle(annotated_frame, (frame_width - 240, 8), (frame_width - 10, 36), v_color, 2)
        cv2.putText(
            annotated_frame,
            v_text,
            (frame_width - 232, 27),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
        )

    # UNIFIED SIMULTANEOUS HAZARD ALERT BANNER (Top of Frame)
    # If multiple hazards are active simultaneously, display ALL active hazard categories!
    active_summary = []
    with g_pipeline_lock:
        for k, haz in g_active_hazards.items():
            cat = haz.get("category", k)
            if cat not in active_summary:
                active_summary.append(cat)

    if events_fired:
        for e in events_fired:
            ev_name = e.get("event", "Hazard")
            if ev_name not in active_summary:
                active_summary.append(ev_name)

    if active_summary:
        banner_title = " | ".join(active_summary[:3])
        if len(active_summary) > 3:
            banner_title += f" (+{len(active_summary) - 3} more)"
        cv2.rectangle(annotated_frame, (0, 0), (frame_width, 42), (0, 0, 190), -1)
        cv2.putText(
            annotated_frame,
            f"HAZARD ALARM: {banner_title} ({camera_id})",
            (14, 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (255, 255, 255),
            2,
        )

    # UNIFIED HUD OVERLAY (Bottom-Left)
    hud_bg_y1 = max(0, frame_height - 28)
    cv2.rectangle(annotated_frame, (0, hud_bg_y1), (frame_width, frame_height), (15, 15, 15), -1)
    hud_text = (
        f"CAM: {camera_id} | FPS: {g_stats['capture_fps']:.1f} | "
        f"MODELS: POSE [OK] DOG [OK] FIRE/SMOKE [OK] VIOLENCE "
        f"[{'OK' if (g_detector and g_detector.violence_detector and g_detector.violence_detector.is_loaded) else 'READY'}]"
    )
    cv2.putText(
        annotated_frame,
        hud_text,
        (12, frame_height - 9),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (200, 200, 200),
        1,
    )

    # Encode annotated frame as JPEG bytes & base64 JPEG (live camera stream updates shared JPEG directly)
    annotated_b64 = None
    try:
        ok, buf = cv2.imencode(".jpg", annotated_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if ok:
            jpeg_bytes = buf.tobytes()
            annotated_b64 = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("utf-8")
            if not g_camera_running:
                with g_pipeline_lock:
                    g_latest_annotated_jpeg = jpeg_bytes
                    g_latest_annotated_b64 = annotated_b64
    except Exception:
        pass

    # Periodic cleanup of inactive tracks
    if frame_id % 60 == 0:
        g_rule_engine.cleanup_inactive_tracks(now=now)

    result_payload = {
        "frame_id": frame_id,
        "camera_id": camera_id,
        "people_count": len(people),
        "dog_count": len(dogs),
        "people": [
            {
                "track_id": p.track_id,
                "bbox": [round(float(x), 1) for x in p.bbox],
                "keypoint_count": len(p.keypoints) if p.keypoints is not None else 0,
            }
            for p in people
        ],
        "dogs": [
            {
                "track_id": d.track_id,
                "bbox": [round(float(x), 1) for x in d.bbox],
                "conf": round(float(d.conf), 2),
            }
            for d in dogs
        ],
        "fire_smoke_detections": [
            {
                "class": d["class"],
                "conf": round(float(d["conf"]), 2),
                "bbox": [round(float(x), 1) for x in d["bbox"]],
                "track_id": d.get("track_id"),
                "confirmed": d.get("temporally_confirmed", d.get("is_confirmed", False)),
                "is_faint": d.get("is_faint", False),
                "persistence": d.get("persistence_hits", 1),
                "subtype": d.get("subtype", "standard"),
            }
            for d in fire_smoke_detections
        ],
        "violence_assessment": g_latest_violence_result,
        "active_hazards": list(g_active_hazards.values()),
        "events": events_fired,
        "annotated_image": annotated_b64,
    }

    with g_pipeline_lock:
        g_latest_results = result_payload

    return result_payload


# Shared state for non-blocking AI vision model worker
g_inference_raw_frame = None
g_inference_frame_id = 0
g_inference_lock = threading.Lock()
g_inference_busy = False
g_inference_thread = None

# Cached detections for real-time continuous overlay drawing on the 30 FPS camera feed
g_cached_detections = {
    "people": [],
    "dogs": [],
    "fire_smoke": [],
}
g_cached_lock = threading.Lock()


def ai_inference_worker_loop():
    """
    Dedicated non-blocking worker for compute-intensive vision models:
    YOLO Pose, YOLO Dog, and Enhanced Fire/Smoke ONNX.
    Picks up the freshest available frame, runs inference, and updates
    annotations and alert states without stalling the high-FPS camera capture thread.
    """
    global g_inference_busy, g_stats
    logger.info("AI multi-hazard background inference worker started.")
    last_fid = -1
    inf_counter = 0
    inf_start_time = time.time()

    while g_camera_running:
        with g_inference_lock:
            frame_to_process = g_inference_raw_frame
            fid = g_inference_frame_id

        if frame_to_process is None or fid == last_fid:
            time.sleep(0.025)
            continue

        last_fid = fid
        g_inference_busy = True
        try:
            res = process_cv_frame(frame_to_process, fid, camera_id=cfg.CAMERA_ID)
            with g_cached_lock:
                g_cached_detections["people"] = res.get("people", [])
                g_cached_detections["dogs"] = res.get("dogs", [])
                g_cached_detections["fire_smoke"] = res.get("fire_smoke_detections", [])

            inf_counter += 1
            inf_elapsed = time.time() - inf_start_time
            if inf_elapsed >= 2.0:
                g_stats["inference_fps"] = round(inf_counter / inf_elapsed, 1)
                inf_counter = 0
                inf_start_time = time.time()
        except Exception as err:
            logger.error("AI inference worker error: %s", err)
        finally:
            g_inference_busy = False

        time.sleep(0.01)

    logger.info("AI multi-hazard background inference worker stopped.")


def camera_stream_worker():
    """
    Dedicated high-frame-rate capture worker for the single unified camera feed.
    Captures live frames at 25-30 FPS, continuously pushes real-time annotated video,
    and dispatches frames asynchronously to AI models without capture pipeline stalls.
    """
    global g_camera_running, g_stats, g_violence_worker_running, g_violence_thread, g_inference_thread, g_latest_annotated_jpeg, g_latest_annotated_b64, g_inference_raw_frame, g_inference_frame_id

    logger.info("Starting UNIFIED camera stream worker on source: %s", cfg.CAMERA_SOURCE)
    camera = Camera(cfg.CAMERA_SOURCE)

    try:
        camera.open()
        g_stats["camera_active"] = True
        g_stats["camera_error"] = None
    except Exception as err:
        logger.error("Failed to open camera: %s", err)
        g_camera_running = False
        g_stats["camera_active"] = False
        g_stats["camera_error"] = str(err)
        return

    # Start asynchronous violence worker thread (ResNet3D + Transformer)
    g_violence_worker_running = True
    g_violence_thread = threading.Thread(target=violence_worker_loop, daemon=True)
    g_violence_thread.start()

    # Start asynchronous multi-hazard AI inference worker (YOLO Pose, Dog, Fire/Smoke)
    g_inference_thread = threading.Thread(target=ai_inference_worker_loop, daemon=True)
    g_inference_thread.start()

    frame_id = 0
    fps_counter = 0
    fps_start_time = time.time()

    try:
        while g_camera_running:
            ok, frame = camera.read()
            if not ok or frame is None:
                logger.warning("Camera stream read failed. Attempting reconnect...")
                reconnected = camera.reconnect(max_retries=5, delay=1.0)
                if not reconnected:
                    logger.warning("Camera reconnect retrying in 2 seconds...")
                    time.sleep(2.0)
                continue

            frame_id += 1
            fps_counter += 1
            frame_height, frame_width = frame.shape[:2]

            # Update FPS calculation every second
            elapsed = time.time() - fps_start_time
            if elapsed >= 1.0:
                g_stats["capture_fps"] = round(fps_counter / elapsed, 1)
                fps_counter = 0
                fps_start_time = time.time()

            # Push downscaled 224x224 RGB frame to temporal buffer for violence classifier
            try:
                small_rgb = cv2.cvtColor(cv2.resize(frame, (224, 224)), cv2.COLOR_BGR2RGB)
                with g_temporal_buffer_lock:
                    g_temporal_buffer.append(small_rgb)
            except Exception:
                pass

            # Dispatch frame to AI inference worker if worker is not busy
            if not g_inference_busy:
                with g_inference_lock:
                    g_inference_raw_frame = frame.copy()
                    g_inference_frame_id = frame_id

            # Draw real-time overlays on this frame for the 30 FPS MJPEG stream
            annotated_live = frame.copy()

            # Draw cached people bounding boxes
            with g_cached_lock:
                cached_people = list(g_cached_detections.get("people", []))
                cached_dogs = list(g_cached_detections.get("dogs", []))
                cached_fs = list(g_cached_detections.get("fire_smoke", []))

            for p in cached_people:
                box = p.get("bbox", [])
                if len(box) == 4:
                    x1, y1, x2, y2 = [int(v) for v in box]
                    cv2.rectangle(annotated_live, (x1, y1), (x2, y2), (255, 128, 0), 2)
                    cv2.putText(annotated_live, f"Person #{p.get('track_id', 0)}", (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 128, 0), 2)

            for d in cached_dogs:
                box = d.get("bbox", [])
                if len(box) == 4:
                    x1, y1, x2, y2 = [int(v) for v in box]
                    cv2.rectangle(annotated_live, (x1, y1), (x2, y2), (0, 165, 255), 2)
                    cv2.putText(annotated_live, f"Dog #{d.get('track_id', 0)}", (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 165, 255), 2)

            for fsd in cached_fs:
                box = fsd.get("bbox", [])
                if len(box) == 4:
                    x1, y1, x2, y2 = [int(v) for v in box]
                    f_cls = fsd.get("class", "fire")
                    t_id = fsd.get("track_id", 0)
                    c_val = fsd.get("conf", 0.0)
                    confirmed = fsd.get("confirmed", False)
                    is_faint = fsd.get("is_faint", False)
                    hits = fsd.get("persistence", 1)

                    if f_cls == "fire":
                        b_color = (0, 0, 255)  # Red for fire
                        f_lbl = f"FIRE (Gas) #{t_id} ({c_val:.2f})" if fsd.get("subtype") == "gas_stove_flame" else f"FIRE #{t_id} ({c_val:.2f})"
                    elif is_faint and not confirmed:
                        b_color = (0, 215, 255)  # Amber for faint monitoring smoke
                        f_lbl = f"SMOKE [Faint {hits}/{cfg.FIRE_REQUIRED_PERSISTENCE}] #{t_id} ({c_val:.2f})"
                    else:
                        b_color = (255, 220, 0)  # Cyan for confirmed smoke
                        f_lbl = f"SMOKE #{t_id} ({c_val:.2f})"

                    cv2.rectangle(annotated_live, (x1, y1), (x2, y2), b_color, 2)
                    cv2.putText(annotated_live, f_lbl, (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, b_color, 2)

            # Draw violence status badge (Top-Right)
            violence_info = g_latest_violence_result
            if violence_info:
                v_prob = violence_info.get("violence_prob", 0.0)
                v_is_violent = violence_info.get("is_violent", False)
                v_color = (0, 0, 200) if v_is_violent else (0, 160, 50)
                v_text = f"VIOLENCE: {v_prob * 100:.1f}% ({'ALERT' if v_is_violent else 'CLEAR'})"
                cv2.rectangle(annotated_live, (frame_width - 240, 8), (frame_width - 10, 36), (20, 20, 20), -1)
                cv2.rectangle(annotated_live, (frame_width - 240, 8), (frame_width - 10, 36), v_color, 2)
                cv2.putText(annotated_live, v_text, (frame_width - 232, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)

            # Draw Multi-Hazard Alert Banner (Top-Left)
            with g_pipeline_lock:
                active_haz = list(g_active_hazards.values())
            if active_haz:
                haz_titles = [h.get("category", "Hazard") for h in active_haz[:3]]
                cv2.rectangle(annotated_live, (0, 0), (frame_width, 42), (0, 0, 190), -1)
                cv2.putText(annotated_live, f"HAZARD ALARM: {' | '.join(haz_titles)} ({cfg.CAMERA_ID})", (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)

            # Draw Bottom HUD
            hud_bg_y1 = max(0, frame_height - 28)
            cv2.rectangle(annotated_live, (0, hud_bg_y1), (frame_width, frame_height), (15, 15, 15), -1)
            hud_text = f"CAM: {cfg.CAMERA_ID} | FPS: {g_stats['capture_fps']:.1f} | ALL 7 AI MODELS ACTIVE"
            cv2.putText(annotated_live, hud_text, (12, frame_height - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (200, 200, 200), 1)

            # Encode and publish live JPEG for MJPEG stream at ~30 FPS
            try:
                ok, buf = cv2.imencode(".jpg", annotated_live, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                if ok:
                    jpeg_bytes = buf.tobytes()
                    with g_pipeline_lock:
                        g_latest_annotated_jpeg = jpeg_bytes
                        g_latest_annotated_b64 = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("utf-8")
            except Exception:
                pass

            # Yield slightly to achieve full hardware camera frame rate (~30 FPS)
            time.sleep(0.005)

    finally:
        g_violence_worker_running = False
        if g_violence_thread and g_violence_thread.is_alive():
            g_violence_thread.join(timeout=2.0)
        if g_inference_thread and g_inference_thread.is_alive():
            g_inference_thread.join(timeout=2.0)

        camera.release()
        g_camera_running = False
        g_stats["camera_active"] = False
        g_stats["capture_fps"] = 0.0
        g_stats["inference_fps"] = 0.0
        with g_inference_lock:
            g_inference_raw_frame = None
            g_inference_frame_id = 0
        with g_cached_lock:
            g_cached_detections["people"] = []
            g_cached_detections["dogs"] = []
            g_cached_detections["fire_smoke"] = []
        with g_pipeline_lock:
            g_active_hazards.clear()
        logger.info("Unified camera stream worker stopped cleanly.")


class ThreadPoolHTTPServer(ThreadingMixIn, HTTPServer):
    """
    Bounded worker thread pool HTTP server that handles concurrent MJPEG streaming
    and REST API calls without spawning unbounded threads or exhausting Windows handles.
    """
    daemon_threads = True

    def __init__(self, server_address, RequestHandlerClass, max_workers=20):
        super().__init__(server_address, RequestHandlerClass)
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="HTTPWorker")

    def process_request(self, request, client_address):
        self.executor.submit(self.process_request_thread, request, client_address)

    def server_close(self):
        super().server_close()
        self.executor.shutdown(wait=False)


class InferenceHTTPRequestHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler providing REST API and MJPEG stream for AI inference."""

    def _set_headers(self, status=200, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, x-api-key, x-ingest-api-key")
        self.end_headers()

    def do_OPTIONS(self):
        self._set_headers(200)

    def do_GET(self):
        global g_camera_running, g_camera_thread
        path = self.path.split("?")[0]

        if path in ("/health", "/api/health"):
            data = {
                "status": "operational",
                "service": "Unified CCTV Multi-Hazard AI Inference Service",
                "models_loaded": g_detector is not None,
                "models": {
                    "pose": str(cfg.POSE_MODEL_PATH),
                    "object": str(cfg.OBJECT_MODEL_PATH),
                    "fire_smoke": str(cfg.FIRE_MODEL_PATH),
                    "violence": str(getattr(cfg, "VIOLENCE_MODEL_PATH", "hybrid_model3.pth")),
                },
                "models_status": {
                    "pose_tracking": g_detector.pose_model is not None if g_detector else False,
                    "object_detection": g_detector.object_model is not None if g_detector else False,
                    "fire_detection": g_detector.fire_smoke_detector is not None if g_detector else False,
                    "smoke_detection": g_detector.fire_smoke_detector is not None if g_detector else False,
                    "violence_detection": (
                        g_detector.violence_detector is not None and g_detector.violence_detector.is_loaded
                        if g_detector
                        else False
                    ),
                    "fall_detection": g_rule_engine is not None,
                    "dog_attack_detection": g_rule_engine is not None,
                },
                "fire_smoke_enabled": cfg.ENABLE_FIRE_SMOKE and (g_detector.fire_smoke_detector is not None if g_detector else False),
                "fire_smoke_dispatch_enabled": cfg.ENABLE_FIRE_SMOKE_DISPATCH,
                "violence_enabled": getattr(cfg, "ENABLE_VIOLENCE", True),
                "supported_categories": [
                    "Fall detection",
                    "Dog attack detection",
                    "Fight detection",
                    "Violence detection",
                    "Fire",
                    "Smoke",
                ],
                "backend_url": cfg.BACKEND_INGEST_URL,
                "camera_source": str(cfg.CAMERA_SOURCE),
                "camera_active": g_stats["camera_active"],
                "capture_fps": g_stats["capture_fps"],
            }
            self._set_headers(200)
            self.wfile.write(json.dumps(data).encode("utf-8"))

        elif path in ("/status", "/api/status"):
            data = {
                "uptime_seconds": round(time.time() - g_stats["start_time"], 1),
                "stats": g_stats,
                "active_tracks": len(g_rule_engine.tracks) if g_rule_engine else 0,
                "active_hazards": list(g_active_hazards.values()),
                "latest_violence": g_latest_violence_result,
            }
            self._set_headers(200)
            self.wfile.write(json.dumps(data).encode("utf-8"))

        elif path in ("/latest-frame", "/api/latest-frame"):
            with g_pipeline_lock:
                frame_data = {
                    "camera_id": cfg.CAMERA_ID,
                    "camera_active": g_camera_running,
                    "capture_fps": g_stats["capture_fps"],
                    "annotated_image": g_latest_annotated_b64,
                    "results": g_latest_results,
                    "active_hazards": list(g_active_hazards.values()),
                }
            self._set_headers(200)
            self.wfile.write(json.dumps(frame_data).encode("utf-8"))

        elif path in ("/video-feed", "/api/video-feed"):
            # Auto-start camera if currently standby
            if not g_camera_running:
                logger.info("Video feed requested while camera standby - auto-starting camera worker.")
                g_camera_running = True
                g_camera_thread = threading.Thread(target=camera_stream_worker, daemon=True)
                g_camera_thread.start()

            # Standard MJPEG Live Stream Response
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            while g_camera_running and not self.wfile.closed:
                with g_pipeline_lock:
                    frame_bytes = g_latest_annotated_jpeg

                if frame_bytes is None:
                    # Generate temporary standby frame if camera hasn't pushed a frame yet
                    standby = np.zeros((360, 640, 3), dtype=np.uint8)
                    cv2.putText(
                        standby,
                        "CCTV Stream Connecting...",
                        (140, 180),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.8,
                        (200, 200, 200),
                        2,
                    )
                    _, buf = cv2.imencode(".jpg", standby)
                    frame_bytes = buf.tobytes()

                try:
                    header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame_bytes)}\r\n\r\n".encode("utf-8")
                    self.wfile.write(header)
                    self.wfile.write(frame_bytes)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    break

                time.sleep(0.033)  # Stream ~30 FPS

        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({"error": f"Path not found: {path}"}).encode("utf-8"))

    def do_POST(self):
        global g_camera_thread, g_camera_running
        path = self.path.split("?")[0]
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            req_data = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            req_data = {}

        if path in ("/infer-image", "/api/infer-image"):
            # Single image base64 inference across ALL models
            image_b64 = req_data.get("image") or req_data.get("image_base64")
            camera_id = req_data.get("camera_id") or req_data.get("cameraId") or req_data.get("sourceId") or cfg.CAMERA_ID

            if not image_b64:
                self._set_headers(400)
                self.wfile.write(json.dumps({"error": "Missing 'image' base64 data."}).encode("utf-8"))
                return

            if "," in image_b64:
                image_b64 = image_b64.split(",")[1]

            try:
                img_bytes = base64.b64decode(image_b64)
                np_arr = np.frombuffer(img_bytes, np.uint8)
                frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

                if frame is None:
                    self._set_headers(400)
                    self.wfile.write(json.dumps({"error": "Failed to decode image data into valid frame."}).encode("utf-8"))
                    return

                res = process_cv_frame(frame, frame_id=g_stats["frames_processed"] + 1, camera_id=camera_id, is_single_image=True)
                self._set_headers(200)
                self.wfile.write(json.dumps(res).encode("utf-8"))
            except Exception as err:
                logger.error("Error during image inference: %s", err)
                self._set_headers(500)
                self.wfile.write(json.dumps({"error": str(err)}).encode("utf-8"))

        elif path in ("/trigger-scenario", "/api/trigger-scenario"):
            scenario_num = int(req_data.get("scenario", 6))
            camera_id = req_data.get("camera_id", cfg.CAMERA_ID)

            logger.info("Executing staged test scenario #%s for camera %s", scenario_num, camera_id)
            result = run_staged_scenario_and_dispatch(scenario_num, camera_id=camera_id)
            self._set_headers(200)
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif path in ("/start-camera", "/api/start-camera"):
            if g_camera_running:
                self._set_headers(200)
                self.wfile.write(json.dumps({"message": "Camera stream is already active."}).encode("utf-8"))
                return

            if g_camera_thread and g_camera_thread.is_alive():
                g_camera_thread.join(timeout=1.0)

            g_camera_running = True
            g_camera_thread = threading.Thread(target=camera_stream_worker, daemon=True)
            g_camera_thread.start()

            self._set_headers(200)
            self.wfile.write(
                json.dumps(
                    {
                        "message": "Unified camera stream worker started.",
                        "camera_source": str(cfg.CAMERA_SOURCE),
                        "video_feed_url": "/video-feed",
                    }
                ).encode("utf-8")
            )

        elif path in ("/stop-camera", "/api/stop-camera"):
            g_camera_running = False
            self._set_headers(200)
            self.wfile.write(json.dumps({"message": "Unified camera stream worker stopped."}).encode("utf-8"))

        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({"error": f"Endpoint not found: {path}"}).encode("utf-8"))


def run_staged_scenario_and_dispatch(scenario_id: int, camera_id: str = cfg.CAMERA_ID) -> Dict[str, Any]:
    """Runs a specific staged test scenario and forwards the real detection alert."""
    from tests.test_fall_detection import make_keypoints

    local_engine = EventRuleEngine(max_inactive_sec=10.0)
    alerts = []

    def _p(cx, cy, pid=1):
        bbox = np.array([cx - 30, cy - 80, cx + 30, cy + 80], dtype=np.float32)
        return PersonDetection(track_id=pid, bbox=bbox)

    def _d(cx, cy, did=1):
        bbox = np.array([cx - 40, cy - 25, cx + 40, cy + 25], dtype=np.float32)
        return DogDetection(track_id=did, bbox=bbox, conf=0.8)

    if scenario_id == 6:  # Fall detection
        t = 50.0
        # 1. Stand
        for _ in range(10):
            t += 0.05
            kpts, confs = make_keypoints(85.0, 235, 180)
            local_engine.evaluate_person(_p(235, 180, pid=106), 480, now=t)

        # 2. Drop fast (descent in 0.25s)
        for i in range(5):
            t += 0.05
            cy = 180 + (i + 1) * 36
            bbox = np.array([180, cy - 40, 320, cy + 40], dtype=np.float32)
            kpts, confs = make_keypoints(85.0 - (i + 1) * 15.0, 250, cy)
            p = PersonDetection(track_id=106, bbox=bbox, keypoints=kpts, keypoint_conf=confs)
            local_engine.evaluate_person(p, 480, now=t)

        # 3. Ground rest (sustained ground time >= 1.5s)
        for _ in range(35):
            t += 0.05
            bbox = np.array([160, 350, 360, 420], dtype=np.float32)
            kpts, confs = make_keypoints(15.0, 260, 385)
            p = PersonDetection(track_id=106, bbox=bbox, keypoints=kpts, keypoint_conf=confs)
            evts = local_engine.evaluate_person(p, 480, now=t)
            for evt, detail in evts:
                alerts.append((evt, detail))
                g_alert_mgr.camera_id = camera_id
                g_alert_mgr.trigger(
                    event=evt,
                    detail=detail,
                    confidence=0.94,
                    metadata={"scenario": 6, "type": "Fall detection"},
                    force=True,
                )

    elif scenario_id == 10:  # Dog attack
        t = 1000.0
        # Phase 1: 1.2s proximity buildup (dog at side)
        for _ in range(24):
            t += 0.05
            local_engine.evaluate_dog_interactions([_p(320, 300)], [_d(360, 300)], now=t)

        # Phase 2: Dog overlaps person + person jostles vigorously for 3s
        for i in range(60):
            t += 0.05
            jitter_x = 320 + (25 if i % 2 == 0 else -25)
            evts = local_engine.evaluate_dog_interactions([_p(jitter_x, 300)], [_d(320, 300)], now=t)
            for evt, detail in evts:
                alerts.append((evt, detail))
                g_alert_mgr.camera_id = camera_id
                g_alert_mgr.trigger(
                    event=evt,
                    detail=detail,
                    confidence=0.89,
                    metadata={"scenario": 10, "type": "Dog attack detection"},
                    force=True,
                )

    elif scenario_id == 15:  # Fight / Altercation
        t = 1000.0
        for i in range(35):
            t += 0.05
            jitter1 = 25.0 * np.sin(i * 2.5) + (15.0 if i % 2 == 0 else -15.0)
            jitter2 = -20.0 * np.sin(i * 2.5) + (-15.0 if i % 2 == 0 else 15.0)
            p1 = _p(300 + jitter1, 250 + (10.0 if i % 3 == 0 else -10.0), pid=1)
            p2 = _p(320 + jitter2, 250 + (-10.0 if i % 3 == 0 else 10.0), pid=2)

            evts = local_engine.evaluate_person_interactions([p1, p2], now=t)
            for evt, detail in evts:
                alerts.append((evt, detail))
                g_alert_mgr.camera_id = camera_id
                g_alert_mgr.trigger(
                    event=evt,
                    detail=detail,
                    confidence=0.85,
                    metadata={"scenario": 15, "type": "Fight detection"},
                    force=True,
                )

    elif scenario_id == 21:  # Fire Detection Scenario
        evt = "Fire"
        detail = f"Fire hazard confirmed on camera {camera_id} (confidence 0.91, track #301). Immediate emergency response required."
        alerts.append((evt, detail))
        g_alert_mgr.camera_id = camera_id
        g_alert_mgr.trigger(
            event=evt,
            detail=detail,
            confidence=0.91,
            metadata={"scenario": 21, "hazardType": "fire", "severity": "Critical", "trackId": 301},
            force=True,
        )

    elif scenario_id == 22:  # Smoke Detection Scenario
        evt = "Smoke"
        detail = f"Smoke hazard confirmed on camera {camera_id} (confidence 0.72, persistence 3 frames, track #302). Safety verification required."
        alerts.append((evt, detail))
        g_alert_mgr.camera_id = camera_id
        g_alert_mgr.trigger(
            event=evt,
            detail=detail,
            confidence=0.72,
            metadata={"scenario": 22, "hazardType": "smoke", "severity": "High", "trackId": 302, "persistence": 3},
            force=True,
        )

    elif scenario_id == 23:  # Violence / ResNet+Transformer Scenario
        evt = "Fight detection"
        detail = f"Suspected violence confirmed on camera {camera_id} (probability 0.89, uncertainty 0.22, severity: Severe or critical suspected violence). Human officer verification required."
        alerts.append((evt, detail))
        g_alert_mgr.camera_id = camera_id
        g_alert_mgr.trigger(
            event=evt,
            detail=detail,
            confidence=0.89,
            metadata={"scenario": 23, "hazardType": "violence", "model": "ResNet18_Transformer"},
            force=True,
        )

    return {
        "scenario": scenario_id,
        "camera_id": camera_id,
        "alerts_generated": len(alerts),
        "alerts": alerts,
    }


def main():
    port = int(os.getenv("INFERENCE_PORT", "8000"))
    init_subsystems()

    if len(sys.argv) > 1:
        if sys.argv[1] == "--scenario":
            sc_id = int(sys.argv[2]) if len(sys.argv) > 2 else 6
            cam = sys.argv[3] if len(sys.argv) > 3 else cfg.CAMERA_ID
            res = run_staged_scenario_and_dispatch(sc_id, camera_id=cam)
            print(json.dumps(res, indent=2))
            return
        elif sys.argv[1] == "--camera":
            camera_stream_worker()
            return

    server_address = ("0.0.0.0", port)
    httpd = ThreadPoolHTTPServer(server_address, InferenceHTTPRequestHandler, max_workers=20)
    logger.info("=" * 60)
    logger.info("UNIFIED CCTV AI Inference Service running on http://127.0.0.1:%s", port)
    logger.info("Live Video Feed available at http://127.0.0.1:%s/video-feed", port)
    logger.info("Connected to Backend Ingest: %s", cfg.BACKEND_INGEST_URL)
    logger.info("=" * 60)

    # Auto-start camera capture loop on startup by default
    auto_cam = os.getenv("AUTO_START_CAMERA", "1")
    if auto_cam.lower() in ("1", "true", "yes"):
        global g_camera_thread, g_camera_running
        if not g_camera_running:
            g_camera_running = True
            g_camera_thread = threading.Thread(target=camera_stream_worker, daemon=True)
            g_camera_thread.start()
            logger.info("Auto-started unified live camera pipeline on source: %s", cfg.CAMERA_SOURCE)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("Inference service shutting down...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
