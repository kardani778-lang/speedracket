# hw_timer_display.py
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional, Dict, Any


# -----------------------------
# Drivers
# -----------------------------
class FakeDisplay:
    """Console-only display for testing (no hardware)."""
    def __init__(self):
        self.last_line = None

    def send_line(self, line: str) -> None:
        if line != self.last_line:
            print("[HW DISPLAY]", line.strip())
            self.last_line = line


class SerialDisplay:
    """USB-Serial display (ESP32). Requires pyserial."""
    def __init__(self, port: str, baud: int = 115200, timeout: float = 0.2):
        try:
            import serial  # type: ignore
        except Exception as e:
            raise RuntimeError("Missing dependency: pyserial. Install with: pip install pyserial") from e

        self._serial_mod = serial
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self.ser = None
        self._connect()

    def _connect(self) -> None:
        self.ser = self._serial_mod.Serial(self.port, self.baud, timeout=self.timeout)
        # Give ESP32 a moment after opening port (common reset behavior)
        time.sleep(0.4)
        try:
            self.ser.reset_input_buffer()
            self.ser.reset_output_buffer()
        except Exception:
            pass

    def send_line(self, line: str) -> None:
        if not self.ser:
            self._connect()
        try:
            self.ser.write(line.encode("utf-8"))
        except Exception:
            # Try one reconnect
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
            self._connect()
            self.ser.write(line.encode("utf-8"))


# -----------------------------
# High-level manager
# -----------------------------
@dataclass
class HWTimerDisplay:
    driver: Any
    min_interval_s: float = 0.10  # throttle
    _last_sent: str = ""
    _last_t: float = 0.0

    def update(self, mode: str, set_no: int, total_sets: int, set_mmss: str, brk_mmss: str, paused: bool) -> None:
        """
        Protocol (single line, newline-terminated):
        MODE=SET|BREAK|PAUSE|IDLE;SET=3/20;SET_T=01:12;BRK_T=00:15;PAUSED=0
        """
        paused_flag = 1 if paused else 0
        line = f"MODE={mode};SET={set_no}/{total_sets};SET_T={set_mmss};BRK_T={brk_mmss};PAUSED={paused_flag}\n"

        now = time.time()
        if (now - self._last_t) < self.min_interval_s:
            return
        if line == self._last_sent:
            return

        self.driver.send_line(line)
        self._last_sent = line
        self._last_t = now


def create_display_from_settings(settings: Dict[str, Any]) -> HWTimerDisplay:
    """
    Settings keys (optional):
      - hw_display_enabled: bool
      - hw_display_mode: "fake" | "serial"
      - hw_display_port: e.g. "COM5"
      - hw_display_baud: e.g. 115200
    """
    enabled = bool(settings.get("hw_display_enabled", True))
    if not enabled:
        return HWTimerDisplay(FakeDisplay())  # harmless no-op output

    mode = str(settings.get("hw_display_mode", "fake")).lower().strip()

    if mode == "serial":
        port = str(settings.get("hw_display_port", "COM5")).strip()
        baud = int(settings.get("hw_display_baud", 115200))
        return HWTimerDisplay(SerialDisplay(port, baud=baud))

    # default: fake
    return HWTimerDisplay(FakeDisplay())
