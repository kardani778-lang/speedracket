import os
import threading
import time
import os
os.environ["OPENCV_VIDEOIO_DEBUG"] = "0"
from dataclasses import dataclass
from typing import Optional, Tuple

try:
    import cv2  # type: ignore
except Exception:
    cv2 = None


@dataclass
class VideoInfo:
    enabled: bool
    recording: bool
    file: Optional[str]
    start_epoch: Optional[float]
    fps: Optional[float]
    resolution: Optional[Tuple[int, int]]
    device_index: Optional[int]


class CameraManager:
    """USB webcam preview + optional recording (threaded)."""

    def __init__(
        self,
        base_dir: str,
        device_index: int = 0,
        width: int = 640,
        height: int = 360,
        fps: int = 30,
        enabled: bool = False,
    ):
        self.base_dir = base_dir
        self.device_index = int(device_index)
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.enabled = bool(enabled)

        self._cap = None
        self._writer = None
        self._recording = False
        self._video_file = None
        self._video_start_epoch = None

        self._latest_frame = None
        self._lock = threading.Lock()

        self._thread = None
        self._stop_evt = threading.Event()
        self._overlay_cb = None
        self._overlay_lock = threading.Lock()

    def start_preview(self) -> bool:
        if not self.enabled or cv2 is None:
            return False
        if self._thread and self._thread.is_alive():
            return True

        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        return True

    def stop_preview(self):
        self._stop_evt.set()
        try:
            self.stop_recording()
        except Exception:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._release_capture()

    def set_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.enabled:
            return
        self.enabled = enabled
        if self.enabled:
            self.start_preview()
        else:
            self.stop_preview()

    def apply_config(self, device_index: int, width: int, height: int, fps: int):
        device_index = int(device_index)
        width = int(width)
        height = int(height)
        fps = int(fps)
        changed = (
            device_index != self.device_index
            or width != self.width
            or height != self.height
            or fps != self.fps
        )
        self.device_index, self.width, self.height, self.fps = device_index, width, height, fps
        if changed and self._thread and self._thread.is_alive():
            self.stop_preview()
            if self.enabled:
                self.start_preview()

    def start_recording(self, out_dir: Optional[str] = None, filename: Optional[str] = None) -> Optional[str]:
        if not self.enabled or cv2 is None:
            return None
        if self._recording:
            return self._video_file

        out_dir = out_dir or os.path.join(self.base_dir, "videos")
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception:
            out_dir = self.base_dir

        if not filename:
            stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
            filename = f"video_{stamp}.mp4"

        path = os.path.join(out_dir, filename)

        self.start_preview()
        if self._cap is None:
            return None

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(path, fourcc, float(self.fps), (int(self.width), int(self.height)))
        if not writer or not writer.isOpened():
            try:
                writer.release()
            except Exception:
                pass
            return None

        self._writer = writer
        self._recording = True
        self._video_file = path
        self._video_start_epoch = time.time()
        return path

    def stop_recording(self):
        if not self._recording:
            return
        self._recording = False
        w = self._writer
        self._writer = None
        if w is not None:
            try:
                w.release()
            except Exception:
                pass

    def get_latest_frame(self):
        with self._lock:
            if self._latest_frame is None:
                return None
            return self._latest_frame.copy()

    def get_video_info(self) -> VideoInfo:
        return VideoInfo(
            enabled=self.enabled,
            recording=self._recording,
            file=self._video_file,
            start_epoch=self._video_start_epoch,
            fps=float(self.fps) if self.fps else None,
            resolution=(int(self.width), int(self.height)),
            device_index=int(self.device_index),
        )
        
    def set_overlay_callback(self, cb):
        """cb() -> dict with keys like status,total,avg,set (strings). Thread-safe."""
        with self._overlay_lock:
            self._overlay_cb = cb

    def _release_capture(self):
        c = self._cap
        self._cap = None
        if c is not None:
            try:
                c.release()
            except Exception:
                pass

    def _open_capture(self):
        if cv2 is None:
            return None

        # Σειρά backend που δουλεύει συνήθως καλύτερα σε Windows:
        # 1) DSHOW (webcams/virtual cams)
        # 2) MSMF (μερικές κάμερες)
        # 3) CAP_ANY (άφησε OpenCV να διαλέξει)
        candidates = []
        try:
            candidates = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY]
        except Exception:
            candidates = [0]

        def backend_name(b):
            try:
                if b == cv2.CAP_DSHOW: return "DSHOW"
                if b == cv2.CAP_MSMF:  return "MSMF"
                if b == cv2.CAP_ANY:   return "ANY"
            except Exception:
                pass
            return "DEFAULT"

        for backend in candidates:
            cap = None
            try:
                cap = cv2.VideoCapture(int(self.device_index), backend)
            except Exception:
                cap = None

            if not cap or not cap.isOpened():
                try:
                    if cap is not None:
                        cap.release()
                except Exception:
                    pass
                continue

            # Ρυθμίσεις (πολύ σημαντικό για DroidCam/virtual cams)
            try:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(self.width))
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(self.height))
                cap.set(cv2.CAP_PROP_FPS, float(self.fps))

                # Force MJPG (συνήθως σταματάει πράσινα/σπασμένα frames)
                try:
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                except Exception:
                    pass

                # Ζήτα μετατροπή σε RGB/BGR όπου γίνεται
                try:
                    cap.set(cv2.CAP_PROP_CONVERT_RGB, 1)
                except Exception:
                    pass
            except Exception:
                pass

            # Warm-up: διάβασε μερικά frames πριν κρίνεις (πολλά devices δίνουν σκουπίδι στα πρώτα)
            good = None
            for _ in range(15):
                try:
                    ok, frm = cap.read()
                except Exception:
                    ok, frm = False, None

                if not ok or frm is None:
                    time.sleep(0.02)
                    continue

                frm = self._ensure_bgr(frm)
                if frm is None or frm.ndim != 3 or frm.shape[2] != 3:
                    time.sleep(0.02)
                    continue

                # Απόφυγε "πράσινο frame"
                try:
                    if not self._looks_green(frm):
                        good = frm
                        break
                except Exception:
                    good = frm
                    break

            if good is not None:
                print(f"[Camera] opened backend={backend_name(backend)} index={self.device_index} ok_frame=True")
                return cap

            # αλλιώς κλείσε και δοκίμασε επόμενο backend
            try:
                cap.release()
            except Exception:
                pass

        print(f"[Camera] FAILED to open index={self.device_index}")
        return None


    
    def _ensure_bgr(self, frame):
        if cv2 is None or frame is None:
            return frame
        try:
            # Αν είναι ήδη BGR
            if frame.ndim == 3 and frame.shape[2] == 3:
                return frame

            # YUY2: (H, W, 2)
            if frame.ndim == 3 and frame.shape[2] == 2:
                return cv2.cvtColor(frame, cv2.COLOR_YUV2BGR_YUY2)

            # NV12 / I420: (H*3/2, W) ή παρόμοιο (2D)
            if frame.ndim == 2:
                for code in (cv2.COLOR_YUV2BGR_NV12, cv2.COLOR_YUV2BGR_I420):
                    try:
                        out = cv2.cvtColor(frame, code)
                        if out is not None and out.ndim == 3:
                            return out
                    except Exception:
                        pass
        except Exception:
            pass
        
        # Τελικό fallback: αν μείνει 1 channel, κάν’ το BGR
        try:
            if frame is not None and frame.ndim == 2:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            elif frame is not None and frame.ndim == 3 and frame.shape[2] == 1:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        except Exception:
            pass

        return frame
    
    def _draw_hud_on_frame(self, frame, hud: dict):
        """Draw simple text HUD on BGR frame using OpenCV."""
        if cv2 is None or frame is None:
            return
        try:
            h, w = frame.shape[:2]
        except Exception:
            return

        # Read strings
        status_txt = str(hud.get("status", "") or "")
        total_txt  = str(hud.get("total",  "") or "")
        avg_txt    = str(hud.get("avg",    "") or "")
        set_txt    = str(hud.get("set",    "") or "")

        # Positions (match your Canvas logic roughly)
        pad = 8

        # OpenCV font
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = 0.38
        thick = 1

        def draw_box_text(x, y, txt, align_right=False):
            if not txt:
                return
            # measure
            (tw, th), baseline = cv2.getTextSize(txt, font, scale, thick)
            if align_right:
                x = max(pad, x - tw)

            # background box
            x0 = int(x - 3)
            y0 = int(y - th - 3)
            x1 = int(x + tw + 3)
            y1 = int(y + baseline + 3)

            # clamp
            x0 = max(0, x0); y0 = max(0, y0)
            x1 = min(w - 1, x1); y1 = min(h - 1, y1)

            # dark translucent-like box (solid, because mp4)
            cv2.rectangle(frame, (x0, y0), (x1, y1), (15, 15, 15), -1)
            # text (white)
            cv2.putText(frame, txt, (int(x), int(y)), font, scale, (255, 255, 255), thick, cv2.LINE_AA)

        # top-left: TOTAL numbers
        draw_box_text(pad, pad + 18, total_txt, align_right=False)

        # top-right: STATUS HIT
        draw_box_text(w - pad, pad + 18, status_txt, align_right=True)

        # bottom-left: AVG
        draw_box_text(pad, h - pad, avg_txt, align_right=False)

        # bottom-center: SET line (center)
        if set_txt:
            (tw, th), baseline = cv2.getTextSize(set_txt, font, scale, thick)
            cx = int((w - tw) / 2)
            draw_box_text(cx, h - pad, set_txt, align_right=False)
            
    def _auto_crop_black_bars(self, frame, thr=10, max_crop_ratio=0.35):
        """
        Κόβει μαύρες μπάρες γύρω-γύρω (left/right/top/bottom).
        thr: τι θεωρούμε "μαύρο"
        max_crop_ratio: για ασφάλεια, δεν κόβουμε πάνω από 35% σε κάθε πλευρά
        """
        if frame is None:
            return frame
        try:
            h, w = frame.shape[:2]
            if h < 60 or w < 60:
                return frame

            # μέση φωτεινότητα ανά στήλη/γραμμή
            col_mean = frame.mean(axis=(0, 2))  # (w,)
            row_mean = frame.mean(axis=(1, 2))  # (h,)

            max_crop_w = int(w * max_crop_ratio)
            max_crop_h = int(h * max_crop_ratio)

            # left
            left = 0
            for x in range(min(max_crop_w, w)):
                if col_mean[x] < thr:
                    left += 1
                else:
                    break

            # right
            right = w
            for x in range(w - 1, max(w - max_crop_w, 0) - 1, -1):
                if col_mean[x] < thr:
                    right -= 1
                else:
                    break

            # top
            top = 0
            for y in range(min(max_crop_h, h)):
                if row_mean[y] < thr:
                    top += 1
                else:
                    break

            # bottom
            bottom = h
            for y in range(h - 1, max(h - max_crop_h, 0) - 1, -1):
                if row_mean[y] < thr:
                    bottom -= 1
                else:
                    break

            # ασφάλεια: μην καταστρέψεις το frame
            if right - left < int(w * 0.5) or bottom - top < int(h * 0.5):
                return frame

            return frame[top:bottom, left:right, :]
        except Exception:
            return frame


    def _capture_loop(self):
        self._cap = self._open_capture()
        if self._cap is None:
            return

        while not self._stop_evt.is_set():
            ok, frame = self._cap.read()
            if not ok or frame is None:
                time.sleep(0.05)
                continue

            # Βεβαιώσου ότι είναι 3-channel BGR
            frame = self._ensure_bgr(frame)
            if frame is None or frame.ndim != 3 or frame.shape[2] != 3:
                time.sleep(0.01)
                continue
            
            frame = self._ensure_bgr(frame)


            with self._lock:
                self._latest_frame = frame

            # --- RECORDING PIPELINE (FINAL & CORRECT) ---
            if self._recording and self._writer is not None:
                try:
                    # 1) crop black border (αν υπάρχει)
                    clean = self._auto_crop_black_bars(frame)

                    # 2) force BGR 3-channel
                    if cv2 is not None and clean is not None:
                        if clean.ndim == 2:
                            clean = cv2.cvtColor(clean, cv2.COLOR_GRAY2BGR)
                        elif clean.ndim == 3 and clean.shape[2] == 1:
                            clean = cv2.cvtColor(clean, cv2.COLOR_GRAY2BGR)

                    # 3) resize ΠΡΩΤΑ στο τελικό video size
                    tw, th = int(self.width), int(self.height)
                    frame_to_write = cv2.resize(
                        clean,
                        (tw, th),
                        interpolation=cv2.INTER_AREA
                    )

                    # 4) ΤΩΡΑ ζωγραφίζουμε HUD (1:1 με VideoWriter)
                    try:
                        cb = None
                        with self._overlay_lock:
                            cb = self._overlay_cb

                        if cb is not None:
                            hud = cb() or {}
                            if isinstance(hud, dict):
                                self._draw_hud_on_frame(frame_to_write, hud)
                    except Exception:
                        pass

                    # 5) write frame
                    self._writer.write(frame_to_write)

                except Exception:
                    try:
                        self.stop_recording()
                    except Exception:
                        pass


            time.sleep(0.001)
