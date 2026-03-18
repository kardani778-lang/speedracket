import threading
import time
import re

import serial  # pyserial


_NUM_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)")


class SerialRadarReader(threading.Thread):
    """
    Stalker Pro II Sensor - basic ASCII reader (Format A/A1).
    Pushes queue events:
      ("hit", side, speed_kmh, distance_m, flight_s, hit_ts)

    Σημείωση:
    - Στο πρώτο στάδιο παίρνουμε μόνο SPEED.
    - Για distance/flight βάζουμε ασφαλές fallback ώστε να μην σπάει το app.
    """

    def __init__(self, queue_events, game, port="COM3", baud=2400, timeout=0.2):
        super().__init__(daemon=True)
        self.queue = queue_events
        self.game = game
        self.port = str(port)
        self.baud = int(baud)
        self.timeout = float(timeout)
        self._stop_evt = threading.Event()
        self._ser = None

        self._id = hex(id(self))[-6:]

    def stop(self):
        self._stop_evt.set()
        try:
            if self._ser:
                self._ser.close()
        except Exception:
            pass

    def _safe_distance(self) -> float:
        # Αν δεν έχουμε πραγματικό distance ακόμα, βάλε κάτι σταθερό/ασφαλές
        try:
            max_d = float(getattr(self.game, "settings", {}).get("max_allowed_distance_m", 11.0))
            return max(1.0, 0.7 * max_d)
        except Exception:
            return 7.0

    def _parse_speed_kmh(self, raw_line: str) -> float | None:
        """
        Δέχεται π.χ.:
          "98,65"
          "98.65"
          "SPEED: 98,65 km/h"
        και επιστρέφει float km/h.
        """
        s = (raw_line or "").strip()
        if not s:
            return None

        m = _NUM_RE.search(s)
        if not m:
            return None

        num = m.group(1).replace(",", ".")
        try:
            return float(num)
        except Exception:
            return None

    def run(self):
        print(f"[RadarSerial {self._id}] STARTED on {self.port} @ {self.baud}")

        try:
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout,
            )
        except Exception as e:
            print(f"[RadarSerial {self._id}] OPEN ERROR:", e)
            return

        buf = bytearray()

        while not self._stop_evt.is_set():
            try:
                b = self._ser.read(1)
                if not b:
                    continue

                # Τέλος γραμμής: CR ή LF (μερικά setups στέλνουν \r, άλλα \n ή και \r\n)
                if b in (b"\r", b"\n"):
                    if not buf:
                        continue

                    raw = buf.decode("ascii", errors="ignore").strip()
                    buf.clear()

                    speed = self._parse_speed_kmh(raw)
                    if speed is None:
                        continue
                    
                    if speed < 4.0:
                        continue

                    # OPTIONAL: φιλτράρουμε να μην περνάει όταν είναι paused
                    if getattr(self.game, "paused", False):
                        continue

                    side = "A"  # προσωρινά, μέχρι να βάλουμε direction logic
                    distance = self._safe_distance()
                    flight = 0.5
                    ts = time.time()

                    # 6ο πεδίο timestamp (ταιριάζει με το poll_events σου)
                    self.queue.put(("hit", side, speed, distance, flight, ts))
                    continue

                # Κρατάμε bytes που “βγάζουν νόημα” για ASCII (περιλαμβάνει και κόμμα/τελεία/άνω κάτω τελεία)
                if 32 <= b[0] <= 126:
                    buf += b

            except Exception as e:
                print(f"[RadarSerial {self._id}] READ ERROR:", e)
                time.sleep(0.2)

        print(f"[RadarSerial {self._id}] STOPPED")
