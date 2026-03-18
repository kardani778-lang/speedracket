import random
import threading
import time


class RadarEmulator(threading.Thread):
    """
    Queue event:
      ("hit", side, speed_kmh, distance_m, flight_s)
    """
    

    def __init__(self, queue_events, game, interval=(0.48, 0.55)):
        super().__init__(daemon=True)
        self.queue = queue_events
        self.game = game
        self.interval = interval
        self._stop_evt = threading.Event()

        # alternating pattern + near sprinkles
        self._alt_phase = 0          # 0->valid, 1->low, 0->valid...
        self.near_chance = 0.15      # 15% near "sprinkles"

        # debug id (if you ever see 2 different IDs STARTED -> 2 emulators running)
        self._id = hex(id(self))[-6:]

        self.next_emit = time.monotonic()  # hard lock on timing
        self.streak_min = 3
        self.streak_max = 7
        self._current_side = random.choice(["A", "B"])
        self._streak_remaining = random.randint(self.streak_min, self.streak_max)


    def stop(self):
        self._stop_evt.set()

    def _wait_until(self, t_monotonic: float):
        # interruptible wait
        while not self._stop_evt.is_set():
            now = time.monotonic()
            if now >= t_monotonic:
                return
            self._stop_evt.wait(min(0.2, t_monotonic - now))

    def run(self):
        print(f"[RadarEmu {self._id}] STARTED")
        hit_count = 0

        while not self._stop_evt.is_set():

            # emit only when match running + set active + not paused
            if getattr(self.game, "state", None) != getattr(self.game, "RUNNING", "running"):
                self._stop_evt.wait(0.2)
                continue
            if not getattr(self.game, "set_active", False):
                self._stop_evt.wait(0.2)
                continue
            if getattr(self.game, "paused", False):
                # ✅ keep timers "alive" during pause so external checks don't trigger ball_drop
                try:
                    self.game.last_any_hit_time = time.time()
                except Exception:
                    pass

                # ✅ avoid immediate catch-up after long pause
                self.next_emit = time.monotonic() + random.uniform(*self.interval)

                self._stop_evt.wait(0.2)
                continue

            # hard timing (prevents "storms")
            self._wait_until(self.next_emit)
            if self._stop_evt.is_set():
                break

            # ✅ streak alternation (3–7 hits per player)
            side = self._current_side
            self._streak_remaining -= 1
            if self._streak_remaining <= 0:
                self._current_side = "B" if self._current_side == "A" else "A"
                self._streak_remaining = random.randint(self.streak_min, self.streak_max)



            try:
                # thresholds from game settings
                min_speed = float(getattr(self.game, "settings", {}).get("min_speed_kmh", 70.0))
                margin = float(getattr(self.game, "settings", {}).get("speed_display_margin_kmh", 10.0))
                near_min = min_speed - margin

                # cadence pattern: VALID / LOW alternating
                planned = "valid" if (self._alt_phase % 2 == 0) else "low"

                # ✅ NEAR should NOT reduce LOW frequency:
                # - allow NEAR only on a planned VALID slot
                # - and when NEAR happens, we CONSUME that slot so next hit becomes LOW
                near = (planned == "valid") and (random.random() < float(self.near_chance))
                kind = "near" if near else planned

                if kind == "low":
                    hi = max(30.0, near_min - 5.0)
                    speed = random.uniform(20.0, hi)

                elif kind == "near":
                    speed = random.uniform(near_min, min_speed - 0.5)

                else:
                    speed = random.uniform(max(min_speed + 2.0, 75.0), 130.0)

                # ✅ advance phase for VALID and LOW
                # ✅ also advance phase for NEAR (so NEAR is followed by LOW next)
                self._alt_phase += 1

                # ✅ distance rules:
                # - distance only measured for VALID hits
                # - valid distance strictly 7.0–10.0 m
                if kind == "valid":
                    distance = random.uniform(7.0, 10.0)
                else:
                    distance = 0.0

                flight = max(0.10, distance / (speed / 3.6)) if distance > 0 else 0.10


                # ✅ emit exactly ONE hit per loop
                self.queue.put(("hit", side, float(speed), float(distance), float(flight), time.time()))

                hit_count += 1
                
                if hit_count % 20 == 0:
                    print(f"[RadarEmu {self._id}] emitted {hit_count} hits")

            except Exception as e:
                print(f"[RadarEmu {self._id}] error:", e)
                self._stop_evt.wait(0.2)

            # schedule next emit
            self.next_emit = time.monotonic() + random.uniform(*self.interval)
            
    # -------------------------------
    # REAL RADAR SERIAL READER (Stalker Pro II)
    # -------------------------------
    import threading
    import time

    try:
        import serial  # pyserial
    except Exception:
        serial = None


    class SerialRadarReader(threading.Thread):
        """
        Reads Stalker Pro II ASCII output (Format A/A1) and pushes events to queue:
        ("hit", side, speed_kmh, distance_m, flight_s, direction)

        We only truly need speed for LOW hits (early start), but we provide a safe distance fallback
        so VALID hits won't explode.
        """
        def __init__(self, queue_events, game, port="COM3", baud=9600, timeout=0.2):
            super().__init__(daemon=True)
            self.queue = queue_events
            self.game = game
            self.port = port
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

        def _open(self):
            if serial is None:
                raise RuntimeError("pyserial is not installed. Run: pip install pyserial")

            # Stalker docs: 8N1 (fixed) :contentReference[oaicite:5]{index=5}
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout,
            )

        def _safe_distance(self) -> float:
            # If you don't have true distance yet:
            # Use last known distance, otherwise a safe default based on max_allowed_distance.
            try:
                last_d = float(getattr(self.game, "last_distance", 0.0) or 0.0)
                if last_d > 0:
                    return last_d
            except Exception:
                pass

            try:
                max_d = float(getattr(self.game, "settings", {}).get("max_allowed_distance_m", 11.0))
                return max(1.0, 0.7 * max_d)  # e.g. 7.7 if max_d=11
            except Exception:
                return 7.0

        def run(self):
            print(f"[RadarSerial {self._id}] STARTED on {self.port} @ {self.baud}")

            try:
                self._open()
            except Exception as e:
                print(f"[RadarSerial {self._id}] OPEN ERROR:", e)
                return

            buf = bytearray()

            while not self._stop_evt.is_set():
                try:
                    b = self._ser.read(1)
                    if not b:
                        continue

                    # Stalker A/A1 ends with CR (0x0D) :contentReference[oaicite:6]{index=6}
                    if b == b"\r":
                        raw = buf.decode("ascii", errors="ignore").strip()
                        buf.clear()

                        if not raw:
                            continue

                        # raw might be " 50" or "050" or "50.3" depending on settings :contentReference[oaicite:7]{index=7}
                        raw2 = raw.replace(" ", "")
                        try:
                            speed = float(raw2)
                        except Exception:
                            continue

                        # Only push when match running + set active + not paused (same philosophy as emulator)
                        if getattr(self.game, "state", None) != getattr(self.game, "RUNNING", "running"):
                            continue
                        if not getattr(self.game, "set_active", False):
                            continue
                        if getattr(self.game, "paused", False):
                            continue

                        side = "A"          # until we have direction mapping
                        distance = self._safe_distance()
                        flight = 0.5
                        direction = None

                        self.queue.put(("hit", side, speed, distance, flight, direction))
                    else:
                        # keep only reasonable ASCII bytes
                        if 32 <= b[0] <= 126:
                            buf += b
                        else:
                            # ignore non-printable
                            pass

                except Exception as e:
                    print(f"[RadarSerial {self._id}] READ ERROR:", e)
                    time.sleep(0.2)

            print(f"[RadarSerial {self._id}] STOPPED")
