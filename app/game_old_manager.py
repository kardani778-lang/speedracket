# app/game_manager.py
# SpeedRacket Pro - GameManager (clean & stable)

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass
class HitEvent:
    player: str          # "A" or "B"
    speed: float         # km/h
    distance: float      # m
    flight: float        # s
    score: float         # points
    kind: str            # "valid" | "near" | "low"


class GameManager:
    IDLE = "idle"
    RUNNING = "running"
    ENDED = "ended"

    def __init__(self, settings: Dict[str, Any], audio: Any = None):
        self.settings = settings or {}
        self.audio = audio

        # Match config
        self.total_sets = int(self.settings.get("total_sets", 20))

        # State
        self.state = self.IDLE
        self.paused = False
        self.pause_started_at: Optional[float] = None
        self.paused_accumulated = 0.0

        # Set
        self.set_active = False
        self.current_set = 1
        self.set_start_time: Optional[float] = None
        self.set_durations = []  # seconds per finished set
        self._last_end_reason: Optional[str] = None

        # "last values" for UI
        self.last_speed = 0.0
        self.last_distance = 0.0
        self.last_score = 0.0
        self.last_return_speed = 0.0
        self.last_hit_kind: Optional[str] = None  # "valid" | "near" | "low"

        # Valid hits window (for UI "last 5 balls")
        self.last_balls = deque(maxlen=50)  # store more, UI can take last 5
        
        # --- ALL hits (for attachment file on SAVE) ---
        # κρατάμε ΟΛΕΣ τις μπάλες (valid/near/low) σε compact μορφή
        self._all_hits = []  # list of dicts

        # Timers for auto-end reasons
        self.last_valid_hit_time: Optional[float] = None
        self.last_exchange_time: Optional[float] = None
        self.last_side: Optional[str] = None  # last hitter side, for exchange detection
        self.last_any_hit_time = time.time()
        self._seen_sides = set()  # {"A","B"} όταν έχουμε δει και τις 2 πλευρές
        
        # ----------------------------
        # Player detect mode
        # ----------------------------
        # "direction" = use radar IN/OUT when available
        # "first_hit" = classic: first hitter becomes Player A
        self.player_detect_mode = str(self.settings.get("player_detect_mode", "direction")).lower()
        self.fallback_first_hit = bool(self.settings.get("fallback_first_hit", True))

        # Fallback mapping (raw side -> Player A/B), used only when direction is missing/unusable
        self._players_locked = False
        self._raw_to_player = {"A": "A", "B": "B"}  # default (no swap)


        # Totals / per-player
        self._score = {"A": 0.0, "B": 0.0}
        self._valid_hits = {"A": 0, "B": 0}
        self._sum_speed = {"A": 0.0, "B": 0.0}
        self._sum_dist = {"A": 0.0, "B": 0.0}

        self._global_sum_speed = 0.0
        self._global_sum_dist = 0.0
        self._global_valid_hits = 0
        
        # ----------------------------
        # Per-SET stats (same metrics as match-level, but per set)
        # ----------------------------
        self._sets_summary = []   # list of finalized set summaries (one dict per set)

        # current set accumulators (reset at start_set)
        self._set_score = {"A": 0.0, "B": 0.0}
        self._set_hits = {"A": 0, "B": 0}
        self._set_sum_speed = {"A": 0.0, "B": 0.0}
        self._set_sum_dist = {"A": 0.0, "B": 0.0}
        self._set_global_sum_speed = 0.0
        self._set_global_sum_dist = 0.0
        self._set_global_hits = 0
        
        # ----------------------------
        # Match highlights (TOP 10 valid hits per player)
        # ----------------------------
        self._top_hits = {"A": [], "B": []}   # list of dicts, sorted desc by score

        
        # ----------------------------
        # Match-level distributions (VALID hits only)
        # ----------------------------
        self._speed_bins = ["0-79", "80-99", "100-119", "120-139", "140+"]
        self._dist_bins  = ["<7", "7-8", "8-9", "9-10", "10+"]

        self._match_speed_hist = {
            "A": {k: 0 for k in self._speed_bins},
            "B": {k: 0 for k in self._speed_bins},
        }
        self._match_dist_hist = {
            "A": {k: 0 for k in self._dist_bins},
            "B": {k: 0 for k in self._dist_bins},
        }


    # ----------------------------
    # Match / Set control
    # ----------------------------
    def start_match(self, play_audio: bool = True) -> bool:
        if self.state == self.RUNNING:
            return False

        self.state = self.RUNNING

        # reset pause accounting for a clean match start
        self.paused = False
        self.paused_accumulated = 0.0
        self.pause_started_at = None

        if self.current_set < 1:
            self.current_set = 1

        # MATCH START sound
        if play_audio and self.audio:
            try:
                if hasattr(self.audio, "play_match_start"):
                    self.audio.play_match_start()
                elif hasattr(self.audio, "play"):
                    self.audio.play("match_start")
            except Exception:
                pass

        # start first set without extra set-start sound
        self.start_set(play_audio=False)
        return True


    def start_set(self, play_audio: bool = True) -> bool:
        # must be in running match
        if self.state != self.RUNNING:
            return False

        # if a set is already active, don't restart
        if self.set_active:
            return False

        now = time.time()

        self.set_active = True
        self.set_start_time = now

        # pause accounting must be per-set
        self.paused = False
        self.pause_started_at = None
        self.paused_accumulated = 0.0

        # reset “no exchange / no valid” timers
        self.last_any_hit_time = now
        self.last_exchange_time = now
        self.last_valid_hit_time = now
        self.last_side = None
        self._seen_sides = set()

        # per-set accumulators reset
        self._set_score = {"A": 0.0, "B": 0.0}
        self._set_hits = {"A": 0, "B": 0}
        self._set_sum_speed = {"A": 0.0, "B": 0.0}
        self._set_sum_dist = {"A": 0.0, "B": 0.0}
        self._set_global_sum_speed = 0.0
        self._set_global_sum_dist = 0.0
        self._set_global_hits = 0

        # ✅ SET START sound (only when allowed)
        if play_audio and self.audio:
            try:
                if hasattr(self.audio, "play_set_start"):
                    self.audio.play_set_start()
                elif hasattr(self.audio, "play"):
                    self.audio.play("set_start")
            except Exception:
                pass

        return True

    
    def check_auto_timeouts(self) -> None:
        if self.state != self.RUNNING or not self.set_active or self.paused:
            return

        now = time.time()

        # --- A) BALL DROP (dual): no HIT OR no EXCHANGE ---
        no_exchange_s = float(self.settings.get("no_exchange_time_s", 0))
        if no_exchange_s > 0:
            # A1) No hit at all for X sec  -> always valid (works even without direction)
            if self.last_any_hit_time is not None and (now - self.last_any_hit_time) >= no_exchange_s:
                self.end_set(reason="ball_drop")
                return

            # A2) No exchange (A↔B) for X sec -> only if exchange is meaningful/reliable
            # Meaningful when we've actually seen both sides at least once.
            exchange_reliable = (len(getattr(self, "_seen_sides", set())) >= 2)

            if exchange_reliable and self.last_exchange_time is not None:
                if (now - self.last_exchange_time) >= no_exchange_s:
                    self.end_set(reason="ball_drop")
                    return

        # --- B) NO VALID / NO POWER HIT ---
        no_valid_s = float(self.settings.get("no_power_hit_time_s", 0))
        if no_valid_s > 0 and self.last_valid_hit_time is not None:
            if (now - self.last_valid_hit_time) >= no_valid_s:
                # ΜΗΝ παίζεις ήχο εδώ — θα το αποφασίσει το end_set με priority rules
                self.end_set(reason="no_valid")
                return


    def end_set(self, reason: str = "time") -> bool:
        if not self.set_active:
            return False
        
        if self.paused:
            return False

        # close timer
        dur = self.get_timer_seconds()
        self.set_durations.append(float(dur))
        
        # -----------------------------------------
        # Per-SET summary snapshot (finalized set)
        # -----------------------------------------
        set_index = int(len(self.set_durations))  # 1-based (we just appended duration)

        # per-set averages
        set_hits_total = int(self._set_global_hits)
        set_avg_speed = float(self._set_global_sum_speed / set_hits_total) if set_hits_total > 0 else 0.0
        set_avg_dist = float(self._set_global_sum_dist / set_hits_total) if set_hits_total > 0 else 0.0

        # per-player averages for this set
        a_hits = int(self._set_hits["A"])
        b_hits = int(self._set_hits["B"])

        a_avg_speed = float(self._set_sum_speed["A"] / a_hits) if a_hits > 0 else 0.0
        a_avg_dist  = float(self._set_sum_dist["A"] / a_hits) if a_hits > 0 else 0.0

        b_avg_speed = float(self._set_sum_speed["B"] / b_hits) if b_hits > 0 else 0.0
        b_avg_dist  = float(self._set_sum_dist["B"] / b_hits) if b_hits > 0 else 0.0

        set_summary = {
            "set_index": set_index,
            "duration_s": float(dur),
            "end_reason": str(reason),

            # game-level (for this set)
            "game": {
                "total_hits": set_hits_total,
                "avg_speed_kmh": set_avg_speed,
                "avg_distance_m": set_avg_dist,
            },

            # players (for this set)
            "players": {
                "A": {
                    "raw_score": float(self._set_score["A"]),
                    "hits": a_hits,
                    "avg_speed_kmh": a_avg_speed,
                    "avg_distance_m": a_avg_dist,
                },
                "B": {
                    "raw_score": float(self._set_score["B"]),
                    "hits": b_hits,
                    "avg_speed_kmh": b_avg_speed,
                    "avg_distance_m": b_avg_dist,
                },
            },
        }

        self._sets_summary.append(set_summary)

        self.set_active = False
        self._last_end_reason = reason
        self._last_match_end_reason = reason

        # advance set index (for next start_set after break)
        self.current_set += 1
        
        # ----------------------------
        # AUDIO (absolute priority rules)
        # ----------------------------
        reason_l = (reason or "").lower().strip()

        # are we finishing the LAST set?
        try:
            finished_sets = int(len(self.set_durations))   # just appended
            total_sets = int(self.total_sets)
            is_last_set = (finished_sets >= total_sets)
        except Exception:
            is_last_set = False

        # ✅ RULE 1: Last set end => MATCH END ONLY (no drop, no set_end)
        if self.audio and is_last_set:
            try:
                if hasattr(self.audio, "play_match_end"):
                    self.audio.play_match_end()
                elif hasattr(self.audio, "play"):
                    self.audio.play("match_end")
            except Exception:
                pass
            return True

        # ✅ RULE 2: Not last set => Drop/No valid => DROP ONLY
        is_drop_reason = (
            reason_l in ("ball_drop", "no_valid", "no_power")
            or "drop" in reason_l
            or "no_valid" in reason_l
            or "no valid" in reason_l
            or "no_power" in reason_l
            or "no power" in reason_l
        )

        if self.audio and is_drop_reason:
            try:
                if hasattr(self.audio, "play_drop"):
                    self.audio.play_drop()
                elif hasattr(self.audio, "play"):
                    self.audio.play("drop")
            except Exception:
                pass
            return True

        # ✅ RULE 3: Otherwise => normal SET END
        if self.audio:
            try:
                if hasattr(self.audio, "play_set_end"):
                    self.audio.play_set_end()
                elif hasattr(self.audio, "play"):
                    self.audio.play("set_end")
            except Exception:
                pass

        return True

    def pop_last_end_reason(self) -> Optional[str]:
        r = self._last_end_reason
        self._last_end_reason = None
        return r
    
    def get_last_end_reason(self) -> Optional[str]:
        """Read last end reason WITHOUT clearing it (peek)."""
        return self._last_end_reason
    
    def get_last_match_end_reason(self) -> Optional[str]:
        """Persistent end reason for saving (does not get cleared by UI pop)."""
        return getattr(self, "_last_match_end_reason", None)

    def end_match(self) -> bool:
        if self.state != self.RUNNING:
            return False
        self.state = self.ENDED
        self.set_active = False
        self.paused = False
        self.pause_started_at = None
        self.paused_accumulated = 0.0
        return True

    def reset_all(self) -> None:
        # STATE
        self.state = self.IDLE
        self.paused = False
        self.pause_started_at = None
        self.paused_accumulated = 0.0

        # SET / MATCH
        self.set_active = False
        self.current_set = 1
        self.set_start_time = None
        self.set_durations.clear()
        self._last_end_reason = None
        self._last_match_end_reason = None

        # STATS
        self.last_speed = 0.0
        self.last_distance = 0.0
        self.last_score = 0.0
        self.last_return_speed = 0.0
        self.last_hit_kind = None

        self.last_balls.clear()

        self.last_valid_hit_time = None
        self.last_exchange_time = None
        self.last_side = None
        self._seen_sides = set()

        self._score = {"A": 0.0, "B": 0.0}
        self._valid_hits = {"A": 0, "B": 0}
        self._sum_speed = {"A": 0.0, "B": 0.0}
        self._sum_dist = {"A": 0.0, "B": 0.0}
        self._global_sum_speed = 0.0
        self._global_sum_dist = 0.0
        self._global_valid_hits = 0
        # per-set reset
        self._sets_summary = []

        self._set_score = {"A": 0.0, "B": 0.0}
        self._set_hits = {"A": 0, "B": 0}
        self._set_sum_speed = {"A": 0.0, "B": 0.0}
        self._set_sum_dist = {"A": 0.0, "B": 0.0}
        self._set_global_sum_speed = 0.0
        self._set_global_sum_dist = 0.0
        self._set_global_hits = 0
        
        self._match_speed_hist = {
            "A": {k: 0 for k in self._speed_bins},
            "B": {k: 0 for k in self._speed_bins},
        }
        self._match_dist_hist = {
            "A": {k: 0 for k in self._dist_bins},
            "B": {k: 0 for k in self._dist_bins},
        }
        self._top_hits = {"A": [], "B": []}
        self._all_hits = []
        self._players_locked = False
        self._raw_to_player = {"A": "A", "B": "B"}
        
    # ----------------------------
    # Helpers for highlights (TOP hits)
    # ----------------------------
    def _push_top_hit(self, side: str, item: Dict[str, Any], limit: int = 10) -> None:
        lst = self._top_hits.get(side)
        if lst is None:
            self._top_hits[side] = [item]
            return

        lst.append(item)
        lst.sort(key=lambda x: float(x.get("score", 0.0)), reverse=True)
        if len(lst) > limit:
            del lst[limit:]
            
        # assign rank 1..N after sorting
        for i, it in enumerate(lst, start=1):
            it["rank"] = i
        
        

    # ----------------------------
    # Pause
    # ----------------------------
    def toggle_pause(self) -> Optional[bool]:
        """
        Returns:
          True  -> paused now
          False -> resumed now
          None  -> ignored (not running / no active set)
        """
        if self.state != self.RUNNING or not self.set_active:
            return None

        now = time.time()
        if not self.paused:
            self.paused = True
            self.pause_started_at = now
            return True

        # resume
        self.paused = False
        if self.pause_started_at is not None:
            self.paused_accumulated += (now - self.pause_started_at)
        self.pause_started_at = None

        # 🔧 IMPORTANT: prevent immediate "ball_drop/no_valid" after resume
        # (otherwise wall-clock checks will instantly fire)
        self.last_exchange_time = now
        self.last_valid_hit_time = now
        self.last_any_hit_time = now

        return False

    # ----------------------------
    # Timers
    # ----------------------------
    def get_timer_seconds(self) -> int:
        if not self.set_active or self.set_start_time is None:
            return 0

        now = time.time()

        paused_total = self.paused_accumulated
        if self.paused and self.pause_started_at is not None:
            paused_total += (now - self.pause_started_at)

        elapsed = now - self.set_start_time - paused_total
        if elapsed < 0:
            elapsed = 0.0
        return int(elapsed)
    
    def get_timer_elapsed(self) -> float:
        """Pause-safe elapsed seconds (float) from set start (for UI display)."""
        if not self.set_active or self.set_start_time is None:
            return 0.0

        now = time.time()

        paused_total = self.paused_accumulated
        if self.paused and self.pause_started_at is not None:
            paused_total += (now - self.pause_started_at)

        elapsed = now - self.set_start_time - paused_total
        if elapsed < 0:
            elapsed = 0.0
        return float(elapsed)



    def get_avg_set_duration(self) -> float:
        if not self.set_durations:
            return 0.0
        return sum(self.set_durations) / len(self.set_durations)

    def get_total_set_duration(self) -> float:
        return float(sum(self.set_durations))

    def get_set_progress(self) -> Tuple[int, int]:
        # current_set is 1-based and is the next set index when set_active is False after end_set().
        # For display, clamp.
        cur = self.current_set
        total = int(self.total_sets)
        if cur < 1:
            cur = 1
        if cur > total:
            cur = total
        return cur, total
    
    def _dir_to_player(self, direction: object) -> Optional[str]:
        """
        Map radar direction to Player side.
        Return:
          "A" if ball moving AWAY from radar (player near radar hits outward)
          "B" if ball moving TOWARDS radar (far player hits inward)
          None if cannot parse
        Accepts:
          - strings: "away"/"out"/"from", "towards"/"in"/"to"
          - numbers: negative => away, positive => towards (signed radial velocity convention)
          - bool: True=towards, False=away (if you ever use that)
        """
        if direction is None:
            return None

        # bool
        if isinstance(direction, bool):
            return "B" if direction else "A"

        # numeric (signed)
        try:
            v = float(direction)
            if v < 0:
                return "A"
            if v > 0:
                return "B"
            return None
        except Exception:
            pass

        # string tokens
        s = str(direction).strip().lower()
        if s in ("away", "out", "from", "leaving", "departing"):
            return "A"
        if s in ("towards", "in", "to", "approaching", "coming"):
            return "B"

        return None
    
    def _direction_to_player(self, direction: object):
        """
        Convert radar direction info to Player A/B.

        Rule:
          OUT = Player A
          IN  = Player B

        Accepts:
          - strings: "IN"/"OUT" (also supports synonyms)
          - numbers: negative => OUT, positive => IN (if radar gives signed radial velocity)
        Returns: "A" or "B" or None if cannot parse.
        """
        if direction is None:
            return None

        # numeric signed convention (optional)
        try:
            v = float(direction)
            if v < 0:
                return "A"  # OUT
            if v > 0:
                return "B"  # IN
            return None
        except Exception:
            pass

        s = str(direction).strip().lower()

        # main tokens + synonyms
        if s in ("out", "away", "from", "leaving", "departing", "outbound", "recede"):
            return "A"
        if s in ("in", "towards", "to", "approaching", "coming", "inbound", "approach"):
            return "B"

        return None
    
    def _push_all_hit(self, kind: str, side: str, speed: float, distance: float, flight: float, score: float, now: float) -> None:
        try:
            item = {
                "kind": str(kind),
                "player": str(side),
                "speed_kmh": float(speed),
                "distance_m": float(distance),
                "flight_s": float(flight),
                "score": float(score),
                "t_epoch": float(now),
                "set_index": int(self.current_set),
            }
            self._all_hits.append(item)

            # safety cap (ώστε να μη φουσκώνει άπειρα)
            if len(self._all_hits) > 5000:
                self._all_hits = self._all_hits[-5000:]
        except Exception:
            pass

    # ----------------------------
    # Hit processing
    # ----------------------------
    def process_hit(self, side: str, speed: float, distance: float, flight: float, direction: object = None) -> None:
        if self.state != self.RUNNING or not self.set_active:
            return
        if self.paused:
            return

        # normalize incoming raw side (fallback only)
        raw_side = "A" if str(side).upper().startswith("A") else "B"

        # 1) primary: direction-based mapping (OUT=A / IN=B)
        player_from_dir = None
        if self.player_detect_mode == "direction":
            player_from_dir = self._direction_to_player(direction)

        if player_from_dir in ("A", "B"):
            side = player_from_dir
        else:
            # 2) fallback: first hit locks Player A/B (only if enabled)
            if self.fallback_first_hit and (not self._players_locked):
                # first raw side becomes Player A
                self._raw_to_player = {raw_side: "A", ("B" if raw_side == "A" else "A"): "B"}
                self._players_locked = True

            side = self._raw_to_player.get(raw_side, raw_side)

        try:
            speed = float(speed)
        except Exception:
            return
        try:
            distance = float(distance)
        except Exception:
            distance = 0.0
        try:
            flight = float(flight)
        except Exception:
            flight = 0.0

        now = time.time()
        self.last_any_hit_time = now
        self._seen_sides.add(side)

        # -------- EXCHANGE tracking (A↔B) for BALL DROP logic
        if self.last_side is None:
            self.last_side = side
        else:
            if side != self.last_side:
                self.last_exchange_time = now
                self.last_side = side

        min_speed = float(self.settings.get("min_speed_kmh", 70.0))
        max_dist = float(self.settings.get("max_allowed_distance_m", 11.0))
        margin = float(self.settings.get("speed_display_margin_kmh", 10.0))
        near_min = min_speed - margin

        # LOW
        if speed < near_min:
            self.last_return_speed = speed
            self.last_hit_kind = "low"
            self._push_all_hit("low", side, speed, distance, flight, 0.0, now)
            return

        # NEAR
        if speed < min_speed:
            self.last_speed = speed
            self.last_distance = distance
            self.last_score = 0.0
            self.last_hit_kind = "near"
            self._push_all_hit("near", side, speed, distance, flight, 0.0, now)
            return

        # VALID
        if distance <= 0 or distance > max_dist:
            return

        score = (speed / distance) * 10.0
        self._push_all_hit("valid", side, speed, distance, flight, score, now)

        self.last_hit_kind = "valid"
        self.last_speed = speed
        self.last_distance = distance
        self.last_score = score

        self.last_valid_hit_time = now

        # store for UI
        self.last_balls.appendleft({
            "player": side,
            "score": score,
            "speed": speed,
            "distance": distance,
            "flight": flight,
            "kind": "valid"
        })

        # totals
        self._score[side] += score
        self._valid_hits[side] += 1
        self._sum_speed[side] += speed
        self._sum_dist[side] += distance

        self._global_sum_speed += speed
        self._global_sum_dist += distance
        self._global_valid_hits += 1
        # per-set totals (same metrics, but for current set)
        self._set_score[side] += score
        self._set_hits[side] += 1
        self._set_sum_speed[side] += speed
        self._set_sum_dist[side] += distance

        self._set_global_sum_speed += speed
        self._set_global_sum_dist += distance
        self._set_global_hits += 1
        
        # --- match-level distributions (VALID hits only, per player) ---
        # speed bins
        if speed < 80:
            self._match_speed_hist[side]["0-79"] += 1
        elif speed < 100:
            self._match_speed_hist[side]["80-99"] += 1
        elif speed < 120:
            self._match_speed_hist[side]["100-119"] += 1
        elif speed < 140:
            self._match_speed_hist[side]["120-139"] += 1
        else:
            self._match_speed_hist[side]["140+"] += 1

        # distance bins
        if distance < 7:
            self._match_dist_hist[side]["<7"] += 1
        elif distance < 8:
            self._match_dist_hist[side]["7-8"] += 1
        elif distance < 9:
            self._match_dist_hist[side]["8-9"] += 1
        elif distance < 10:
            self._match_dist_hist[side]["9-10"] += 1
        else:
            self._match_dist_hist[side]["10+"] += 1
            
        # --- TOP 10 (VALID hits only, per player, whole match) ---
        hit_item = {
            "score": float(score),
            "speed_kmh": float(speed),
            "distance_m": float(distance),
            "flight_s": float(flight),
            "t_epoch": float(now),
            "set_index": int(self.current_set),
        }
        self._push_top_hit(side, hit_item, limit=10)



        # optional sound stepping
        if self.audio and hasattr(self.audio, "play_hit_step"):
            try:
                levels = int(self.settings.get("sound_levels", 6))

                # θέλουμε 1..levels (ώστε να ακουστεί και το 6)
                step = int((speed - min_speed) // 10) + 1
                step = max(1, min(step, max(1, levels)))

                self.audio.play_hit_step(step)
            except Exception:
                pass

    # ----------------------------
    # Aggregations for UI (AUTO LEVELING aware)
    # ----------------------------
    def _auto_level_enabled(self) -> bool:
        return bool(self.settings.get("auto_leveling_enabled", False))

    def _get_auto_leveled_scores(self) -> Tuple[float, float]:
        """
        Returns (scoreA, scoreB) after auto-leveling adjustment.
        Uses avg_speed/avg_dist of the game => avg_hit_score = (avg_speed/avg_dist)*10
        Penalty = abs(hitsA - hitsB) * avg_hit_score
        Penalty is subtracted from the side with more hits.
        """
        a = float(self._score["A"])
        b = float(self._score["B"])

        if not self._auto_level_enabled():
            return a, b

        hitsA = int(self._valid_hits["A"])
        hitsB = int(self._valid_hits["B"])
        diff = abs(hitsA - hitsB)
        if diff <= 0:
            return a, b

        avg_speed, avg_dist = self.get_global_avg_speed_distance()
        if avg_dist <= 0:
            return a, b

        avg_hit_score = (avg_speed / avg_dist) * 10.0
        penalty = diff * avg_hit_score

        if hitsA > hitsB:
            a = max(0.0, a - penalty)
        elif hitsB > hitsA:
            b = max(0.0, b - penalty)

        return a, b

    def get_total_score(self) -> float:
        """RAW total score (χωρίς auto leveling). Το auto leveling βγαίνει ΜΟΝΟ από get_adjusted_totals()."""
        return float(self._score["A"] + self._score["B"])
    
    def get_raw_totals(self):
        raw_score = self._score["A"] + self._score["B"]
        raw_hits  = self._valid_hits["A"] + self._valid_hits["B"]
        return raw_score, raw_hits


    def get_player_score(self, side: str) -> float:
        side = "A" if str(side).upper().startswith("A") else "B"
        return float(self._score[side])

    def get_total_valid_hits(self) -> int:
        return int(self._valid_hits["A"] + self._valid_hits["B"])

    def get_player_valid_hits(self, side: str) -> int:
        side = "A" if str(side).upper().startswith("A") else "B"
        return int(self._valid_hits[side])

    def get_global_avg_speed_distance(self) -> Tuple[float, float]:
        n = self._global_valid_hits
        if n <= 0:
            return 0.0, 0.0
        return (self._global_sum_speed / n), (self._global_sum_dist / n)

    def get_player_avg_speed_distance(self, side: str) -> Tuple[float, float]:
        side = "A" if str(side).upper().startswith("A") else "B"
        n = self._valid_hits[side]
        if n <= 0:
            return 0.0, 0.0
        return (self._sum_speed[side] / n), (self._sum_dist[side] / n)
    
    # ----------------------------
    # RAW (unadjusted) accessors for SAVE MATCH
    # ----------------------------
    def get_player_score_raw(self, side: str) -> float:
        side = "A" if str(side).upper().startswith("A") else "B"
        return float(self._score.get(side, 0.0))

    def get_total_score_raw(self) -> float:
        return float(self.get_player_score_raw("A") + self.get_player_score_raw("B"))

    def get_total_penalty_value(self) -> float:
        """
        Penalty applied ONLY to TOTAL (auto leveling).
        penalty = raw_total - adjusted_total (clamped >= 0)
        """
        raw_total = self.get_total_score_raw()
        adjusted = float(self.get_total_score())
        p = raw_total - adjusted
        return float(p if p > 0 else 0.0)

    def export_match_dict(self, *, include_settings: bool = True, include_last_hits: bool = True) -> Dict[str, Any]:
        """
        Clean professional SAVE MATCH payload (schema v1).
        """
        raw_a = self.get_player_score_raw("A")
        raw_b = self.get_player_score_raw("B")
        raw_total = raw_a + raw_b

        adjusted_total = float(self.get_total_score())
        penalty = float(self.get_total_penalty_value())

        avg_speed, avg_dist = self.get_global_avg_speed_distance()
        total_hits = int(self.get_total_valid_hits())

        payload: Dict[str, Any] = {
            "schema": "speedracket.match.v1.1",
            "saved_at_epoch": int(time.time()),
            "match": {
                "state": str(self.state),
                "end_reason": self.get_last_match_end_reason(),
                "mode": str(self.settings.get("match_mode", "training")),
                "total_sets_config": int(self.total_sets),
                "sets_finished": int(len(self.set_durations)),
                "set_durations_s": [float(x) for x in self.set_durations],
                "total_set_time_s": float(self.get_total_set_duration()),
            },
            "players": {
                "A": {
                    "raw_score": float(raw_a),
                    "hits": int(self.get_player_valid_hits("A")),
                },
                "B": {
                    "raw_score": float(raw_b),
                    "hits": int(self.get_player_valid_hits("B")),
                },
            },
            "total": {
                "raw_total": float(raw_total),
                "adjusted_total": float(adjusted_total),
                "penalty": float(penalty),
                "auto_leveling_enabled": bool(self.settings.get("auto_leveling_enabled", False)),
            },
            "game_stats": {
                "avg_speed_kmh": float(avg_speed),
                "avg_distance_m": float(avg_dist),
                "total_valid_hits": int(total_hits),
            },
        }

        payload["sets_summary"] = list(self._sets_summary)
        
        # distributions per player + totals
        total_speed = {k: self._match_speed_hist["A"][k] + self._match_speed_hist["B"][k] for k in self._speed_bins}
        total_dist  = {k: self._match_dist_hist["A"][k]  + self._match_dist_hist["B"][k]  for k in self._dist_bins}

        payload["distributions"] = {
            "players": {
                "A": {
                    "speed_bins": dict(self._match_speed_hist["A"]),
                    "distance_bins": dict(self._match_dist_hist["A"]),
                },
                "B": {
                    "speed_bins": dict(self._match_speed_hist["B"]),
                    "distance_bins": dict(self._match_dist_hist["B"]),
                },
            },
            "total": {
                "speed_bins": dict(total_speed),
                "distance_bins": dict(total_dist),
            }
        }

        
        payload.setdefault("scoring", {})
        payload["scoring"]["valid_hit_thresholds"] = {
            "min_speed_kmh": float(self.settings.get("min_speed_kmh", 0.0)),
            "max_allowed_distance_m": float(self.settings.get("max_allowed_distance_m", 0.0)),
        }

        payload["highlights"] = {
            "top_hits_by_player": {
                "A": list(self._top_hits["A"]),
                "B": list(self._top_hits["B"]),
            }
        }
        
        if include_settings:
            payload["settings_snapshot"] = dict(self.settings) if isinstance(self.settings, dict) else {}

        if include_last_hits:
            payload["last_hits"] = list(self.last_balls)

        return payload
        
    def export_hits_attachment(self, *, exclude_top_hits: bool = True, valid_only: bool = True) -> Dict[str, Any]:
        """Return a compact payload of hits for saving in a separate file (attachment).

        Project rule: hits.json should contain ONLY valid hits.
        - valid_only=True        -> keep only kind == "valid"
        - exclude_top_hits=True  -> remove hits already present in match.json TOP10 lists (A+B)
        """
        hits = list(self._all_hits or [])

        # ✅ Keep only VALID hits (this is what we want in hits.json)
        if valid_only:
            try:
                hits = [h for h in hits if str(h.get("kind")) == "valid"]
            except Exception:
                pass

        # ✅ Optionally exclude TOP10 valid hits (because they are already in match.json highlights)
        if exclude_top_hits:
            try:
                top = (self._top_hits.get("A") or []) + (self._top_hits.get("B") or [])
                top_ids = set()
                for h in top:
                    top_ids.add((
                        int(h.get("set_index", 0)),
                        round(float(h.get("t_epoch", 0.0)), 3),
                        round(float(h.get("speed_kmh", 0.0)), 1),
                        round(float(h.get("distance_m", 0.0)), 2),
                        round(float(h.get("score", 0.0)), 3),
                    ))

                filtered = []
                for e in hits:
                    eid = (
                        int(e.get("set_index", 0)),
                        round(float(e.get("t_epoch", 0.0)), 3),
                        round(float(e.get("speed_kmh", 0.0)), 1),
                        round(float(e.get("distance_m", 0.0)), 2),
                        round(float(e.get("score", 0.0)), 3),
                    )
                    if eid not in top_ids:
                        filtered.append(e)

                hits = filtered
            except Exception:
                pass

        return {
            "schema": "speedracket.hits.v1",
            "count": int(len(hits)),
            "hits": hits,
        }
        
    # --- AUTO LEVEL: adjusted totals only (no player change) ---
    def get_adjusted_totals(self):
        raw_score = self._score["A"] + self._score["B"]
        raw_hits  = self._valid_hits["A"] + self._valid_hits["B"]

        if not self._auto_level_enabled():
            return raw_score, raw_hits

        hitsA = self._valid_hits["A"]
        hitsB = self._valid_hits["B"]

        if hitsA == hitsB:
            return raw_score, raw_hits

        extra = abs(hitsA - hitsB)

        if self._global_valid_hits > 0:
            avg = raw_score / self._global_valid_hits
        else:
            avg = 0.0

        adj_score = raw_score - extra * avg
        adj_hits  = raw_hits - extra

        return adj_score, adj_hits


        payload = _round_obj(payload)
        return payload


