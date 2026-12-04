"""
Unified Violence Detection Module for CCTV Hazard Response System.
Integrates the Hybrid 3D-ResNet18 + Temporal Transformer Video Classifier
with the unified live camera pipeline and backend incident system.
"""

import os
import sys
import time
import logging
import threading
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
import numpy as np

logger = logging.getLogger("ViolenceDetector")

# Video preprocessing constants from violence_service config
NUM_FRAMES = 16
FRAME_SIZE = (224, 224)
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def evaluate_severity_policy(
    prob: float,
    uncertainty: float,
    threshold: float = 0.65,
) -> Dict[str, Any]:
    """
    Experimental Campus Safety Assessment Policy.
    Maps raw model outputs (violence probability and uncertainty) into
    operational severity tiers and response priorities.
    """
    is_violent = prob >= threshold
    near_threshold = abs(prob - threshold) <= 0.08
    high_uncertainty = uncertainty >= 0.40
    requires_human_review = high_uncertainty or near_threshold

    if not is_violent:
        if prob < min(threshold, 0.35) and not high_uncertainty:
            severity = "No apparent violence detected"
            priority = "None"
            qualifies = False
            reason = (
                f"Model violence probability ({prob:.2%}) is well below decision threshold ({threshold:.2f}) "
                f"with acceptable confidence (uncertainty {uncertainty:.2f}). No safety incident required."
            )
        else:
            severity = "Slight or suspected violence"
            priority = "Low"
            qualifies = False
            if high_uncertainty:
                reason = (
                    f"Probability ({prob:.2%}) is below threshold ({threshold:.2f}), but model uncertainty is elevated "
                    f"({uncertainty:.2f} >= 0.40). Recommended for routine safety audit."
                )
            else:
                reason = (
                    f"Minor visual agitation or activity detected (probability {prob:.2%}), below dispatch threshold ({threshold:.2f})."
                )
    else:
        # High confidence violence (prob >= 85% and uncertainty < 40%)
        if prob >= 0.85 and not high_uncertainty:
            severity = "Severe or critical suspected violence"
            priority = "Critical"
            qualifies = True
            reason = (
                f"High-confidence violence detection ({prob:.2%} >= 85%) with low model uncertainty ({uncertainty:.2f}). "
                f"Immediate emergency security response required."
            )
        else:
            severity = "Moderate suspected violence"
            priority = "High"
            qualifies = True
            if high_uncertainty:
                reason = (
                    f"Model exceeded detection threshold ({prob:.2%} >= {threshold:.2f}), but uncertainty is notable "
                    f"({uncertainty:.2f}). Designated High priority with mandatory human officer verification."
                )
            else:
                reason = (
                    f"Probable physical altercation detected ({prob:.2%} >= {threshold:.2f}) with solid confidence "
                    f"(uncertainty {uncertainty:.2f}). Rapid dispatch warranted."
                )

    return {
        "is_violent": is_violent,
        "severity": severity,
        "priority": priority,
        "requires_human_review": requires_human_review,
        "qualifies_as_incident": qualifies,
        "reason": reason,
    }


def preprocess_numpy_frames(
    frames: List[np.ndarray],
    target_size: Tuple[int, int] = FRAME_SIZE,
    num_frames: int = NUM_FRAMES,
):
    """
    Standardizes a sequence of BGR/RGB numpy frames to [num_frames, 3, H, W]
    with ImageNet normalization for HybridVideoClassifier.
    """
    import cv2
    import torch

    if not frames:
        raise ValueError("Frames list is empty")

    w, h = target_size
    processed = []

    # Sample exactly num_frames
    if len(frames) == num_frames:
        sampled_frames = frames
    else:
        indices = np.linspace(0, len(frames) - 1, num_frames).astype(int)
        sampled_frames = [frames[i] for i in indices]

    for frame in sampled_frames:
        if frame is None or frame.size == 0:
            frame = np.zeros((h, w, 3), dtype=np.uint8)
        else:
            if frame.ndim == 2:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
            elif frame.shape[2] == 4:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2RGB)
            elif frame.shape[2] == 3:
                # Frames from OpenCV are BGR; convert to RGB for ImageNet models
                frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            if (frame.shape[1], frame.shape[0]) != (w, h):
                frame = cv2.resize(frame, (w, h))

        norm = frame.astype(np.float32) / 255.0
        norm = (norm - IMAGENET_MEAN) / IMAGENET_STD
        transposed = np.transpose(norm, (2, 0, 1))  # (3, H, W)
        processed.append(transposed)

    frames_array = np.stack(processed[:num_frames], axis=0)
    return torch.from_numpy(np.ascontiguousarray(frames_array, dtype=np.float32))


class ViolenceDetector:
    """
    Thread-safe Violence Detector encapsulating the 3D-ResNet18 + Transformer
    video classifier. Designed for temporal clip analysis without blocking camera capture.
    """

    def __init__(
        self,
        model_path: Optional[str] = None,
        threshold: float = 0.65,
        device: str = "cpu",
    ):
        self.threshold = threshold
        self.device = device
        self.model = None
        self._lock = threading.Lock()
        self.is_loaded = False
        self.last_result: Optional[Dict[str, Any]] = None
        self.last_inference_time = 0.0

        # Attempt in-process PyTorch model initialization
        self._init_model(model_path)

    def _init_model(self, model_path: Optional[str] = None):
        """Loads model into memory once on designated device."""
        try:
            import torch
            root_dir = Path(__file__).resolve().parent.parent
            violence_service_dir = root_dir / "violence_service" / "resnet_transformer"

            if str(violence_service_dir) not in sys.path:
                sys.path.insert(0, str(violence_service_dir))

            # Import model architecture directly from models.model
            from models.model import HybridVideoClassifier

            resolved_path = None
            candidates = [
                model_path,
                violence_service_dir / "models" / "hybrid_model3.pth",
                root_dir / "models" / "hybrid_model3.pth",
                violence_service_dir / "hybrid_model3.pth",
            ]
            for cand in candidates:
                if cand and Path(cand).is_file():
                    resolved_path = str(Path(cand).resolve())
                    break

            if not resolved_path:
                raise FileNotFoundError(f"hybrid_model3.pth not found in candidates: {candidates}")

            logger.info("Loading Violence Detection Model from: %s", resolved_path)
            model = HybridVideoClassifier(
                num_classes=1,
                freeze_backbone=True,
                fine_tune_layer4=True,
                pretrained=False,
            ).to(self.device)

            try:
                state_dict = torch.load(resolved_path, map_location=self.device, weights_only=True)
            except TypeError:
                state_dict = torch.load(resolved_path, map_location=self.device)

            if isinstance(state_dict, dict):
                if "state_dict" in state_dict:
                    state_dict = state_dict["state_dict"]
                elif "model_state_dict" in state_dict:
                    state_dict = state_dict["model_state_dict"]

            model.load_state_dict(state_dict, strict=True)
            model.eval()

            self.model = model
            self.is_loaded = True
            logger.info("Violence Detection Model loaded successfully on device: %s", self.device)
        except Exception as err:
            logger.warning(
                "Could not load in-process violence detection model (%s). Pipeline will degrade gracefully.",
                err,
            )
            self.model = None
            self.is_loaded = False

    def predict_sequence(
        self,
        frames: List[np.ndarray],
        threshold: Optional[float] = None,
        camera_id: str = "CAM-01",
    ) -> Dict[str, Any]:
        """
        Runs violence classification inference on a sequence of frames.
        Thread-safe, non-blocking to camera capture.
        """
        th = threshold if threshold is not None else self.threshold
        start_t = time.time()

        if not frames:
            return {
                "status": "error",
                "is_violent": False,
                "violence_prob": 0.0,
                "uncertainty_score": 0.0,
                "severity_assessment": "No apparent violence detected",
                "response_priority": "None",
                "qualifies_as_incident": False,
                "policy_explanation": "Empty frame sequence provided.",
                "processing_time_ms": 0.0,
            }

        # If PyTorch model is loaded, execute in-process inference
        if self.is_loaded and self.model is not None:
            with self._lock:
                try:
                    import torch

                    tensor = preprocess_numpy_frames(frames, target_size=FRAME_SIZE, num_frames=NUM_FRAMES)
                    batched = tensor.unsqueeze(0).to(self.device)

                    with torch.no_grad():
                        logits_tensor, uncertainty_tensor = self.model(batched)
                        logits = float(logits_tensor.item())
                        prob = float(torch.sigmoid(logits_tensor).item())
                        uncertainty = float(uncertainty_tensor.item())

                    proc_ms = round((time.time() - start_t) * 1000, 1)
                    policy = evaluate_severity_policy(prob, uncertainty, th)

                    result = {
                        "status": "success",
                        "camera_id": camera_id,
                        "raw_logit": round(logits, 4),
                        "violence_prob": round(prob, 4),
                        "non_violence_prob": round(1.0 - prob, 4),
                        "uncertainty_score": round(uncertainty, 4),
                        "is_violent": policy["is_violent"],
                        "preliminary_result": "violent" if policy["is_violent"] else "non_violent",
                        "severity_assessment": policy["severity"],
                        "response_priority": policy["priority"],
                        "requires_human_review": policy["requires_human_review"],
                        "qualifies_as_incident": policy["qualifies_as_incident"],
                        "policy_explanation": policy["reason"],
                        "processing_time_ms": proc_ms,
                    }
                    self.last_result = result
                    self.last_inference_time = time.time()
                    return result
                except Exception as err:
                    logger.error("In-process violence inference failed: %s", err)

        # Fallback: Check if violence service is running on HTTP port 8001
        try:
            import base64
            import cv2
            import requests

            b64_frames = []
            sample_subset = frames
            if len(frames) > NUM_FRAMES:
                idx = np.linspace(0, len(frames) - 1, NUM_FRAMES).astype(int)
                sample_subset = [frames[i] for i in idx]

            for f in sample_subset:
                ok, buf = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                if ok:
                    b64_frames.append(base64.b64encode(buf).decode("utf-8"))

            if b64_frames:
                resp = requests.post(
                    "http://127.0.0.1:8001/analyze-frames",
                    json={"frames": b64_frames, "threshold": th, "camera_id": camera_id},
                    timeout=2.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    self.last_result = data
                    self.last_inference_time = time.time()
                    return data
        except Exception:
            pass

        # Graceful default when model is not available
        proc_ms = round((time.time() - start_t) * 1000, 1)
        fallback_res = {
            "status": "unavailable",
            "camera_id": camera_id,
            "raw_logit": 0.0,
            "violence_prob": 0.0,
            "non_violence_prob": 1.0,
            "uncertainty_score": 0.0,
            "is_violent": False,
            "preliminary_result": "non_violent",
            "severity_assessment": "No apparent violence detected",
            "response_priority": "None",
            "requires_human_review": False,
            "qualifies_as_incident": False,
            "policy_explanation": "Violence detection model unavailable (graceful degradation).",
            "processing_time_ms": proc_ms,
        }
        self.last_result = fallback_res
        return fallback_res
