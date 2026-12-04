import logging
import threading
import time
import cv2

logger = logging.getLogger(__name__)


class Camera:
    """
    Manages robust single-camera video capture from webcams, RTSP streams, or video files.
    Thread-safe, handles reconnections gracefully, and ensures clean resource release.
    """

    def __init__(self, source):
        self.source = source
        self.cap = None
        self._lock = threading.Lock()
        self.is_connected = False
        self.reconnect_attempts = 0

    def open(self):
        """Initializes the video capture device with thread safety."""
        with self._lock:
            if self.cap is not None:
                try:
                    self.cap.release()
                except Exception:
                    pass
                self.cap = None

            logger.info("Opening camera source: %s", self.source)
            src = self.source
            if isinstance(src, str) and src.isdigit():
                src = int(src)

            if isinstance(src, int):
                self.cap = cv2.VideoCapture(src)
                if not self.cap.isOpened() and hasattr(cv2, "CAP_DSHOW"):
                    logger.info("Default backend failed, trying DirectShow for source %s", src)
                    self.cap = cv2.VideoCapture(src, cv2.CAP_DSHOW)
            else:
                self.cap = cv2.VideoCapture(src)

            # Optimize webcam buffer size to reduce latency if supported
            try:
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass

            if not self.cap.isOpened():
                self.is_connected = False
                raise RuntimeError(
                    f"Cannot open camera source: {self.source}. "
                    "Check connection or permissions."
                )

            self.is_connected = True
            self.reconnect_attempts = 0
            logger.info("Camera source %s opened successfully.", self.source)
            return self

    def is_opened(self) -> bool:
        """Checks if the video capture is currently open."""
        with self._lock:
            return self.cap is not None and self.cap.isOpened()

    def read(self):
        """
        Reads the next frame from the camera safely.
        Returns:
            tuple: (ok: bool, frame: np.ndarray or None)
        """
        with self._lock:
            if self.cap is None or not self.cap.isOpened():
                self.is_connected = False
                return False, None
            try:
                ok, frame = self.cap.read()
                self.is_connected = ok
                return ok, frame
            except Exception as err:
                logger.warning("Camera read exception: %s", err)
                self.is_connected = False
                return False, None

    def reconnect(self, max_retries: int = 5, delay: float = 1.0) -> bool:
        """Attempts to reconnect to dropped camera source with backoff."""
        logger.info("Attempting to reconnect camera source %s...", self.source)
        for attempt in range(1, max_retries + 1):
            time.sleep(delay)
            try:
                self.open()
                logger.info("Camera reconnected successfully on attempt %d", attempt)
                return True
            except Exception as err:
                logger.warning("Camera reconnect attempt %d/%d failed: %s", attempt, max_retries, err)
        return False

    def get_dimensions(self):
        """Returns (width, height) of the video feed."""
        with self._lock:
            if self.cap is None or not self.cap.isOpened():
                return (0, 0)
            try:
                width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                return (width, height)
            except Exception:
                return (0, 0)

    def release(self):
        """Releases the video capture device cleanly without deadlock."""
        with self._lock:
            if self.cap is not None:
                try:
                    self.cap.release()
                except Exception as err:
                    logger.warning("Error releasing camera: %s", err)
                finally:
                    self.cap = None
                    self.is_connected = False
                    logger.info("Camera source %s released cleanly.", self.source)

    def __enter__(self):
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()
