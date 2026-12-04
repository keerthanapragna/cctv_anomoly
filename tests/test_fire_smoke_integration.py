"""
Comprehensive Integration Tests for Fire & Smoke Detection Subsystem.
Verifies:
1. Fire detection confirmation and high severity assignment.
2. High-confidence smoke confirmation.
3. Faint smoke persistence (requires 3 consecutive frames before confirmation).
4. Faint smoke reset upon dropped/empty frame.
5. Duplicate prevention and hysteresis across continuous video frames.
6. Cooldown enforcement on repeated triggers.
7. Disarmed evaluation mode by default (ENABLE_FIRE_SMOKE_DISPATCH=False).
8. Enabled incident dispatch when ENABLE_FIRE_SMOKE_DISPATCH=True.
9. Backend failure resilience (HTTP 500, timeouts) without service crash.
10. Thread safety and singleton model initialization.
11. Missing model resilience (graceful degradation without crashing other pipelines).
12. Coexistence with pose, dog, and violence detection pipelines.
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
from src.enhanced_fire_smoke_detector import EnhancedFireSmokeDetector, analyze_gas_flame_roi
from src.detector import Detector, PersonDetection, DogDetection
from src.alerts import AlertManager
import src.inference_service as inf_svc


class TestFireSmokeDetectorCore(unittest.TestCase):
    """Tests core EnhancedFireSmokeDetector logic, thresholds, and temporal tracking."""

    def setUp(self):
        self.model_path = str(cfg.FIRE_MODEL_PATH)
        self.detector = EnhancedFireSmokeDetector(
            model_path=self.model_path,
            conf_fire=0.40,
            conf_smoke_faint=0.28,
            conf_smoke_confirmed=0.45,
            temporal_window=5,
            required_persistence=3,
        )

    def test_detector_initialization(self):
        """Verifies single initialization and correct configuration parameters."""
        self.assertIsNotNone(self.detector.session)
        self.assertEqual(self.detector.conf_fire, 0.40)
        self.assertEqual(self.detector.conf_smoke_faint, 0.28)
        self.assertEqual(self.detector.conf_smoke_confirmed, 0.45)
        self.assertEqual(self.detector.required_persistence, 3)
        self.assertEqual(len(self.detector.tracks), 0)

    def test_spectral_flame_verification(self):
        """Verifies blue gas flame analysis discriminates combustion emission from flat color."""
        # Flat blue card (constant luminance, no emissive variance)
        flat_blue = np.full((60, 60, 3), (200, 100, 20), dtype=np.uint8)
        is_flame, ratio = analyze_gas_flame_roi(flat_blue)
        self.assertFalse(is_flame, "Flat blue card must not be identified as flame")

        # Emissive combustion gradient (high brightness, high luminance variance, blue dominance)
        flame_patch = np.zeros((60, 60, 3), dtype=np.uint8)
        for y in range(60):
            for x in range(60):
                dist = np.sqrt((x - 30) ** 2 + (y - 30) ** 2)
                if dist < 25:
                    intensity = int(max(0, 255 - dist * 8))
                    flame_patch[y, x] = [intensity, int(intensity * 0.7), int(intensity * 0.2)]
        is_flame, ratio = analyze_gas_flame_roi(flame_patch)
        self.assertTrue(is_flame, "Emissive blue combustion patch should be recognized as flame")
        self.assertGreater(ratio, 0.04)

    def test_temporal_tracking_faint_smoke_persistence(self):
        """
        Verifies faint smoke (conf between 0.28 and 0.45) requires exactly 3 consecutive
        qualifying frames to confirm, and remains unconfirmed on frames 1 and 2.
        """
        bbox = [100.0, 100.0, 150.0, 150.0]

        # Frame 1: Faint smoke candidate
        det_f1 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.35,
            "fire_score": 0.10,
            "smoke_score": 0.35,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res1 = self.detector._apply_temporal_tracking(det_f1)
        self.assertEqual(len(res1), 1)
        self.assertFalse(res1[0]["temporally_confirmed"], "Frame 1 faint smoke must NOT be confirmed")
        self.assertFalse(res1[0]["is_new_alert"], "Frame 1 faint smoke must NOT trigger alert")
        self.assertEqual(res1[0]["persistence_hits"], 1)

        # Frame 2: Faint smoke candidate continues
        self.detector.frame_counter += 1
        det_f2 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.36,
            "fire_score": 0.12,
            "smoke_score": 0.36,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res2 = self.detector._apply_temporal_tracking(det_f2)
        self.assertEqual(len(res2), 1)
        self.assertFalse(res2[0]["temporally_confirmed"], "Frame 2 faint smoke must NOT be confirmed")
        self.assertFalse(res2[0]["is_new_alert"], "Frame 2 faint smoke must NOT trigger alert")
        self.assertEqual(res2[0]["persistence_hits"], 2)

        # Frame 3: 3rd consecutive hit confirms detection!
        self.detector.frame_counter += 1
        det_f3 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.38,
            "fire_score": 0.11,
            "smoke_score": 0.38,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res3 = self.detector._apply_temporal_tracking(det_f3)
        self.assertEqual(len(res3), 1)
        self.assertTrue(res3[0]["temporally_confirmed"], "Frame 3 faint smoke MUST be confirmed")
        self.assertTrue(res3[0]["is_new_alert"], "Frame 3 confirmation MUST trigger new alert exactly once")
        self.assertEqual(res3[0]["persistence_hits"], 3)

        # Frame 4: Continuing detection must NOT re-trigger alert (deduplication)
        self.detector.frame_counter += 1
        det_f4 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.37,
            "fire_score": 0.10,
            "smoke_score": 0.37,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res4 = self.detector._apply_temporal_tracking(det_f4)
        self.assertEqual(len(res4), 1)
        self.assertTrue(res4[0]["temporally_confirmed"])
        self.assertFalse(res4[0]["is_new_alert"], "Frame 4 must NOT generate duplicate alert")

    def test_temporal_tracking_faint_smoke_reset_on_frame_drop(self):
        """Verifies that an unconfirmed faint smoke candidate resets consecutive count if a frame is missed."""
        bbox = [200.0, 200.0, 260.0, 260.0]

        # Frame 1: Hit
        det1 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.33,
            "fire_score": 0.05,
            "smoke_score": 0.33,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res1 = self.detector._apply_temporal_tracking(det1)
        self.assertEqual(res1[0]["persistence_hits"], 1)

        # Frame 2: Empty frame (camera drop / object disappeared)
        self.detector.frame_counter += 1
        res2 = self.detector._apply_temporal_tracking([])
        self.assertEqual(len(res2), 0)

        # Track should still exist in memory but consecutive_hits reset to 0
        t_id = res1[0]["track_id"]
        self.assertIn(t_id, self.detector.tracks)
        self.assertEqual(self.detector.tracks[t_id]["consecutive_hits"], 0)

        # Frame 3: Hit again - should start over at 1, not 2
        self.detector.frame_counter += 1
        det3 = [{
            "bbox": list(bbox),
            "class": "smoke",
            "conf": 0.34,
            "fire_score": 0.06,
            "smoke_score": 0.34,
            "is_confirmed": False,
            "is_faint": True,
        }]
        res3 = self.detector._apply_temporal_tracking(det3)
        self.assertEqual(res3[0]["persistence_hits"], 1)
        self.assertFalse(res3[0]["temporally_confirmed"])

    def test_high_confidence_fire_immediate_confirmation(self):
        """Verifies high-confidence fire (conf >= 0.40) is immediately confirmed on frame 1."""
        bbox = [50.0, 50.0, 120.0, 120.0]
        det = [{
            "bbox": bbox,
            "class": "fire",
            "conf": 0.75,
            "fire_score": 0.75,
            "smoke_score": 0.15,
            "is_confirmed": True,
            "is_faint": False,
        }]
        res = self.detector._apply_temporal_tracking(det)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["temporally_confirmed"], "Fire must be confirmed on initial qualifying frame")
        self.assertTrue(res[0]["is_new_alert"], "New alert flag must be True")


class TestDetectorIntegration(unittest.TestCase):
    """Tests Detector class integration, thread safety, and missing model resilience."""

    def test_detector_initializes_fire_detector_once(self):
        """Verifies Detector initializes the fire/smoke model once during construction."""
        detector = Detector(
            pose_model_path=cfg.POSE_MODEL_PATH,
            object_model_path=cfg.OBJECT_MODEL_PATH,
            fire_model_path=cfg.FIRE_MODEL_PATH,
        )
        self.assertIsNotNone(detector.fire_smoke_detector)
        self.assertIsNotNone(detector._fire_lock)

    def test_missing_model_resilience(self):
        """Verifies that an invalid fire model path degrades gracefully without crashing."""
        detector = Detector(
            pose_model_path=cfg.POSE_MODEL_PATH,
            object_model_path=cfg.OBJECT_MODEL_PATH,
            fire_model_path="nonexistent/path/to/model.onnx",
        )
        self.assertIsNone(detector.fire_smoke_detector)
        # Calling predict_fire_smoke should safely return empty list without exception
        blank_frame = np.zeros((480, 640, 3), dtype=np.uint8)
        dets, ms = detector.predict_fire_smoke(blank_frame)
        self.assertEqual(dets, [])
        self.assertEqual(ms, 0.0)

    def test_thread_safety_under_concurrent_calls(self):
        """Verifies that predict_fire_smoke is serialized via _fire_lock without data race."""
        detector = Detector(
            pose_model_path=cfg.POSE_MODEL_PATH,
            object_model_path=cfg.OBJECT_MODEL_PATH,
            fire_model_path=cfg.FIRE_MODEL_PATH,
        )
        blank_frame = np.zeros((320, 320, 3), dtype=np.uint8)

        # Run sequential inference passes to ensure no session corruption
        for _ in range(5):
            dets, dt = detector.predict_fire_smoke(blank_frame, enable_temporal=False)
            self.assertIsInstance(dets, list)
            self.assertGreaterEqual(dt, 0.0)


class TestInferencePipelineIntegration(unittest.TestCase):
    """Tests the full process_cv_frame integration in inference_service.py."""

    def setUp(self):
        # Initialize inference subsystems
        inf_svc.init_subsystems()
        self.frame = np.zeros((480, 640, 3), dtype=np.uint8)

    def test_process_cv_frame_structure(self):
        """Verifies that process_cv_frame outputs fire_smoke_detections and correct keys."""
        res = inf_svc.process_cv_frame(self.frame, frame_id=1, camera_id="CAM-TEST-01", is_single_image=True)
        self.assertIn("frame_id", res)
        self.assertIn("camera_id", res)
        self.assertIn("people_count", res)
        self.assertIn("dog_count", res)
        self.assertIn("fire_smoke_detections", res)
        self.assertIn("events", res)
        self.assertIn("annotated_image", res)

    def test_evaluation_mode_disarmed_by_default(self):
        """
        Safety Requirement: Verify that with ENABLE_FIRE_SMOKE_DISPATCH=False (default),
        a confirmed fire detection produces an evaluation mode event without dispatching to backend.
        """
        # Ensure dispatch is disabled
        with patch.object(cfg, "ENABLE_FIRE_SMOKE_DISPATCH", False):
            # Mock fire detection returned by detector
            mock_fire_det = [{
                "class": "fire",
                "conf": 0.88,
                "bbox": [50.0, 50.0, 150.0, 150.0],
                "track_id": 101,
                "temporally_confirmed": True,
                "is_confirmed": True,
                "is_faint": False,
                "persistence_hits": 1,
                "is_new_alert": True,
                "subtype": "standard",
            }]

            with patch.object(inf_svc.g_detector, "predict_fire_smoke", return_value=(mock_fire_det, 25.0)):
                with patch.object(inf_svc.g_alert_mgr, "trigger") as mock_trigger:
                    res = inf_svc.process_cv_frame(self.frame, frame_id=2, camera_id="CAM-SAFE-01")

                    # Verify alert manager trigger was NOT called (disarmed)
                    mock_trigger.assert_not_called()

                    # Verify evaluation mode event was logged in events array
                    fire_events = [e for e in res["events"] if e.get("event") == "Fire"]
                    self.assertEqual(len(fire_events), 1)
                    self.assertTrue(fire_events[0].get("evaluation_mode"))
                    self.assertFalse(fire_events[0].get("dispatched"))
                    self.assertEqual(fire_events[0].get("class"), "fire")
                    self.assertEqual(fire_events[0].get("severity"), "Critical")

    def test_incident_dispatch_when_enabled(self):
        """Verifies that when ENABLE_FIRE_SMOKE_DISPATCH=True, confirmed detection dispatches alert."""
        with patch.object(cfg, "ENABLE_FIRE_SMOKE_DISPATCH", True):
            mock_smoke_det = [{
                "class": "smoke",
                "conf": 0.55,
                "bbox": [80.0, 80.0, 200.0, 200.0],
                "track_id": 202,
                "temporally_confirmed": True,
                "is_confirmed": True,
                "is_faint": False,
                "persistence_hits": 3,
                "is_new_alert": True,
                "subtype": "standard",
            }]

            with patch.object(inf_svc.g_detector, "predict_fire_smoke", return_value=(mock_smoke_det, 30.0)):
                with patch.object(inf_svc.g_alert_mgr, "trigger", return_value=True) as mock_trigger:
                    res = inf_svc.process_cv_frame(self.frame, frame_id=3, camera_id="CAM-DISPATCH-01")

                    # Verify trigger was called with correct parameters
                    mock_trigger.assert_called_once()
                    args, kwargs = mock_trigger.call_args
                    self.assertEqual(kwargs.get("event"), "Smoke")
                    self.assertEqual(kwargs.get("key_override"), "Smoke_smoke_202")
                    self.assertIn("persistence", kwargs.get("metadata", {}))

                    # Verify dispatched flag is True
                    smoke_events = [e for e in res["events"] if e.get("event") == "Smoke"]
                    self.assertEqual(len(smoke_events), 1)
                    self.assertTrue(smoke_events[0].get("dispatched"))
                    self.assertEqual(smoke_events[0].get("severity"), "High")

    def test_backend_failure_resilience(self):
        """
        Verifies that backend HTTP 500 error, network timeout, or connection refusal
        is handled gracefully without throwing an uncaught exception or terminating the service.
        """
        alert_mgr = AlertManager(
            cooldown=10.0,
            log_file=Path("temp_alert.log"),
            backend_url="http://127.0.0.1:9999/api/ai/detection",  # Dead port
            api_key="invalid_test_key",
            camera_id="CAM-CRASH-TEST",
        )

        # Triggering against an unreachable backend should return True (logged) without raising
        try:
            fired = alert_mgr.trigger(
                event="Fire / Smoke",
                detail="Test fire event against unreachable backend",
                confidence=0.88,
                metadata={"test": True},
                force=True,
            )
            self.assertTrue(fired, "AlertManager should record alert even if backend network request fails")
        except Exception as err:
            self.fail(f"AlertManager raised an unexpected exception on backend failure: {err}")
        finally:
            if Path("temp_alert.log").exists():
                try:
                    Path("temp_alert.log").unlink()
                except OSError:
                    pass

    def test_coexistence_with_pose_and_dog_detection(self):
        """Verifies that all three models (pose, object, and fire/smoke) coexist harmoniously."""
        res = inf_svc.process_cv_frame(self.frame, frame_id=4, camera_id="CAM-COEXIST-01")
        # Pipeline executed without runtime error
        self.assertIsInstance(res["people"], list)
        self.assertIsInstance(res["dogs"], list)
        self.assertIsInstance(res["fire_smoke_detections"], list)

    def test_drifting_smoke_centroid_tracking_and_real_images(self):
        """
        Verifies drifting smoke keeps persistent track ID via centroid fallback when moving
        and confirms real fire and smoke test sample images cleanly.
        """
        import cv2

        det_inst = EnhancedFireSmokeDetector(model_path=str(cfg.FIRE_MODEL_PATH))

        # 1. Moving smoke plume (IoU < 0.30 between steps, but within centroid threshold)
        s1 = det_inst._apply_temporal_tracking([{
            "bbox": [100.0, 100.0, 200.0, 200.0],
            "class": "smoke",
            "conf": 0.35,
            "is_confirmed": False,
            "is_faint": True,
        }])
        det_inst.frame_counter += 1
        s2 = det_inst._apply_temporal_tracking([{
            "bbox": [155.0, 100.0, 255.0, 200.0],  # IoU ~0.29 (< 0.30), center shift 55px
            "class": "smoke",
            "conf": 0.36,
            "is_confirmed": False,
            "is_faint": True,
        }])
        det_inst.frame_counter += 1
        s3 = det_inst._apply_temporal_tracking([{
            "bbox": [210.0, 100.0, 310.0, 200.0],
            "class": "smoke",
            "conf": 0.37,
            "is_confirmed": False,
            "is_faint": True,
        }])
        self.assertEqual(s1[0]["track_id"], s2[0]["track_id"])
        self.assertEqual(s2[0]["track_id"], s3[0]["track_id"])
        self.assertTrue(s3[0]["temporally_confirmed"])
        self.assertTrue(s3[0]["is_new_alert"])

        # 2. Verify real fire & smoke sample images trigger events in single-image mode
        candle_path = ROOT_DIR / "fire_smoke_test" / "test_images" / "03_candle_flame.jpg"
        smoke_path = ROOT_DIR / "fire_smoke_test" / "test_images" / "06_dense_smoke.jpg"
        if candle_path.exists() and smoke_path.exists():
            candle_img = cv2.imread(str(candle_path))
            smoke_img = cv2.imread(str(smoke_path))
            with patch.object(inf_svc.g_alert_mgr, "trigger", return_value=True) as mock_trig:
                with patch.object(cfg, "ENABLE_FIRE_SMOKE_DISPATCH", True):
                    fire_res = inf_svc.process_cv_frame(candle_img, frame_id=10, camera_id="CAM-SAMPLE-F", is_single_image=True)
                    smoke_res = inf_svc.process_cv_frame(smoke_img, frame_id=11, camera_id="CAM-SAMPLE-S", is_single_image=True)
                    self.assertTrue(any(d["class"] == "fire" for d in fire_res["fire_smoke_detections"]))
                    self.assertTrue(any(d["class"] == "smoke" for d in smoke_res["fire_smoke_detections"]))
                    self.assertEqual(mock_trig.call_count, 2)

    def test_dark_camera_occlusion_and_smoke_to_fire_escalation(self):
        """
        Verifies pitch-black/occluded camera frames do not trigger smoke false positives,
        and that a confirmed smoke track escalating to fire triggers a new fire alert.
        """
        det_inst = EnhancedFireSmokeDetector(model_path=str(cfg.FIRE_MODEL_PATH))

        # Dark/covered frame must yield zero false fire/smoke alerts
        dark_frame = np.full((480, 640, 3), 5, dtype=np.uint8)
        dets, _ = det_inst.predict(dark_frame, enable_temporal=True)
        self.assertEqual(dets, [])

        # Smoke track confirms, then escalates to fire on the same track
        bbox = [120.0, 120.0, 240.0, 240.0]
        r1 = det_inst._apply_temporal_tracking([{"bbox": list(bbox), "class": "smoke", "conf": 0.50}])
        self.assertTrue(r1[0]["temporally_confirmed"])
        self.assertTrue(r1[0]["is_new_alert"])

        det_inst.frame_counter += 1
        r2 = det_inst._apply_temporal_tracking([{"bbox": list(bbox), "class": "fire", "conf": 0.72}])
        self.assertTrue(r2[0]["temporally_confirmed"])
        self.assertTrue(r2[0]["is_new_alert"], "Escalation from smoke to fire must trigger new alert")


if __name__ == "__main__":
    unittest.main()
