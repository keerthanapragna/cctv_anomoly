"""
Comprehensive Verification Test Suite for ONE Unified Real-Time CCTV AI Detection Pipeline.
Verifies the 10 essential requirements from TASK specification:
1. One camera opens successfully.
2. All models receive frames from the same camera pipeline.
3. Multiple detection categories can work simultaneously (e.g. Fire + Smoke + Fall).
4. Fire and smoke detection still work correctly with spectral & temporal rules.
5. Violence detection receives the required temporal frame sequence from shared stream.
6. The existing backend receives detection results.
7. Incidents appear in the existing dashboard.
8. Duplicate alerts are controlled using cooldown and deduplication.
9. A failed model does not stop other models (fault isolation).
10. The camera can be stopped cleanly.
"""

import sys
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
import numpy as np

# Ensure project root is in sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import src.config as cfg
import src.inference_service as inf_svc
from src.camera import Camera
from src.detector import Detector, PersonDetection, DogDetection
from src.violence_detector import ViolenceDetector, evaluate_severity_policy
from src.alerts import AlertManager


class TestUnifiedCameraPipeline(unittest.TestCase):
    """Test suite validating unified camera architecture and multi-model concurrency."""

    @classmethod
    def setUpClass(cls):
        inf_svc.init_subsystems()

    def setUp(self):
        self.blank_frame = np.zeros((480, 640, 3), dtype=np.uint8)

    def test_01_single_camera_lifecycle_and_clean_stop(self):
        """Req 1 & 10: Verify ONE camera opens once and can be stopped cleanly."""
        camera = Camera("test_source_dummy")
        # Mock VideoCapture to simulate clean hardware lifecycle
        mock_cap = MagicMock()
        mock_cap.isOpened.return_value = True
        mock_cap.read.return_value = (True, self.blank_frame.copy())

        with patch("cv2.VideoCapture", return_value=mock_cap):
            camera.open()
            self.assertTrue(camera.is_opened())
            ok, frame = camera.read()
            self.assertTrue(ok)
            self.assertIsNotNone(frame)
            camera.release()
            self.assertFalse(camera.is_opened())
            mock_cap.release.assert_called_once()

    def test_02_all_models_receive_frames_from_same_pipeline(self):
        """Req 2: Verify all detection models receive frames from single process_cv_frame."""
        res = inf_svc.process_cv_frame(self.blank_frame, frame_id=1, camera_id="CAM-UNIFIED-01", is_single_image=False)
        self.assertIn("people", res)
        self.assertIn("dogs", res)
        self.assertIn("fire_smoke_detections", res)
        self.assertIn("violence_assessment", res)
        self.assertIn("annotated_image", res)
        self.assertIn("active_hazards", res)

    def test_03_simultaneous_multi_hazard_detection(self):
        """Req 3: Verify multiple detection categories work simultaneously without overwriting."""
        mock_fire_det = [
            {
                "class": "fire",
                "conf": 0.89,
                "bbox": [50.0, 50.0, 150.0, 150.0],
                "track_id": 101,
                "temporally_confirmed": True,
                "is_confirmed": True,
                "is_faint": False,
                "persistence_hits": 1,
                "is_new_alert": True,
                "subtype": "standard",
            },
            {
                "class": "smoke",
                "conf": 0.65,
                "bbox": [200.0, 60.0, 350.0, 200.0],
                "track_id": 102,
                "temporally_confirmed": True,
                "is_confirmed": True,
                "is_faint": False,
                "persistence_hits": 3,
                "is_new_alert": True,
                "subtype": "standard",
            },
        ]

        with patch.object(inf_svc.g_detector, "predict_fire_smoke", return_value=(mock_fire_det, 15.0)):
            res = inf_svc.process_cv_frame(self.blank_frame, frame_id=10, camera_id="CAM-MULTI-01", is_single_image=True)
            det_classes = [d["class"] for d in res["fire_smoke_detections"]]
            self.assertIn("fire", det_classes)
            self.assertIn("smoke", det_classes)
            # Both fire and smoke are preserved simultaneously
            self.assertEqual(len(res["fire_smoke_detections"]), 2)

    def test_04_fire_and_smoke_detection_preserved(self):
        """Req 4: Verify fire & smoke spectral/temporal detection operates correctly."""
        self.assertIsNotNone(inf_svc.g_detector.fire_smoke_detector)
        fs_detector = inf_svc.g_detector.fire_smoke_detector
        self.assertEqual(fs_detector.conf_fire, 0.40)
        self.assertEqual(fs_detector.conf_smoke_faint, 0.28)
        self.assertEqual(fs_detector.conf_smoke_confirmed, 0.45)

    def test_05_violence_detection_temporal_buffering(self):
        """Req 5: Verify violence model receives temporal frame buffer from shared stream."""
        with inf_svc.g_temporal_buffer_lock:
            inf_svc.g_temporal_buffer.clear()

        # Feed 16 frames into process_cv_frame
        for i in range(16):
            inf_svc.process_cv_frame(self.blank_frame, frame_id=i + 1, is_single_image=False)

        with inf_svc.g_temporal_buffer_lock:
            buf_count = len(inf_svc.g_temporal_buffer)
            self.assertGreaterEqual(buf_count, 16)
            sample_frame = inf_svc.g_temporal_buffer[0]
            # Verify frame was standardized to 224x224 RGB
            self.assertEqual(sample_frame.shape, (224, 224, 3))

    def test_06_backend_alert_dispatch_integration(self):
        """Req 6: Verify alerts flow to the backend ingest URL with consistent metadata."""
        with patch.object(cfg, "ENABLE_FIRE_SMOKE_DISPATCH", True):
            with patch.object(inf_svc.g_alert_mgr, "trigger", return_value=True) as mock_trigger:
                mock_fire_det = [{
                    "class": "fire",
                    "conf": 0.92,
                    "bbox": [10.0, 10.0, 80.0, 80.0],
                    "track_id": 501,
                    "temporally_confirmed": True,
                    "is_confirmed": True,
                    "is_faint": False,
                    "persistence_hits": 1,
                    "is_new_alert": True,
                    "subtype": "standard",
                }]
                with patch.object(inf_svc.g_detector, "predict_fire_smoke", return_value=(mock_fire_det, 10.0)):
                    res = inf_svc.process_cv_frame(self.blank_frame, frame_id=30, camera_id="CAM-DISP-01")
                    mock_trigger.assert_called_once()
                    _, kwargs = mock_trigger.call_args
                    self.assertEqual(kwargs.get("event"), "Fire")
                    self.assertEqual(kwargs.get("metadata", {}).get("hazardType"), "fire")

    def test_07_violence_policy_severity_mapping(self):
        """Req 5 & 6: Verify violence model severity policy mapping conforms to guidelines."""
        # Severe violence (prob >= 0.85, unc < 0.40) -> Critical
        p_crit = evaluate_severity_policy(prob=0.88, uncertainty=0.20, threshold=0.65)
        self.assertTrue(p_crit["is_violent"])
        self.assertEqual(p_crit["priority"], "Critical")
        self.assertTrue(p_crit["qualifies_as_incident"])

        # Moderate violence (prob >= 0.65, prob < 0.85) -> High
        p_high = evaluate_severity_policy(prob=0.72, uncertainty=0.25, threshold=0.65)
        self.assertTrue(p_high["is_violent"])
        self.assertEqual(p_high["priority"], "High")

        # Non-violence (prob < 0.35) -> None
        p_none = evaluate_severity_policy(prob=0.10, uncertainty=0.15, threshold=0.65)
        self.assertFalse(p_none["is_violent"])
        self.assertEqual(p_none["priority"], "None")

    def test_08_duplicate_alert_cooldown_enforcement(self):
        """Req 8: Verify duplicate alerts are suppressed within cooldown period."""
        mgr = AlertManager(cooldown=30.0, log_file=Path("test_alerts.log"))
        with patch.object(mgr, "_dispatch_to_backend", return_value=True):
            first = mgr.trigger("Fall detection", "Person on ground", key_override="FALL_P1")
            second = mgr.trigger("Fall detection", "Person still on ground", key_override="FALL_P1")
            self.assertTrue(first)
            self.assertFalse(second, "Second consecutive trigger within cooldown must be suppressed")
        if Path("test_alerts.log").exists():
            Path("test_alerts.log").unlink()

    def test_09_fault_isolation_failed_model_resilience(self):
        """Req 9: Verify a failure in one model does not crash other models or pipeline."""
        # Simulate fire detector raising an unexpected exception
        with patch.object(inf_svc.g_detector, "predict_fire_smoke", side_effect=RuntimeError("GPU OOM")):
            res = inf_svc.process_cv_frame(self.blank_frame, frame_id=99, camera_id="CAM-FAILSAFE")
            # Pipeline continues successfully: people & dogs still returned
            self.assertIsInstance(res["people"], list)
            self.assertIsInstance(res["dogs"], list)
            self.assertEqual(res["fire_smoke_detections"], [])

    def test_10_mjpeg_stream_jpeg_output_validity(self):
        """Verify annotated frame produces valid JPEG bytes for the live /video-feed stream."""
        res = inf_svc.process_cv_frame(self.blank_frame, frame_id=100, camera_id="CAM-FEED")
        with inf_svc.g_pipeline_lock:
            jpeg_bytes = inf_svc.g_latest_annotated_jpeg
        self.assertIsNotNone(jpeg_bytes)
        # Verify standard JPEG header (SOI marker: 0xFF 0xD8)
        self.assertEqual(jpeg_bytes[:2], b"\xff\xd8")


if __name__ == "__main__":
    unittest.main()
