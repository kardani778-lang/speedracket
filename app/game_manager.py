import time
from collections import deque


class PlayerStats:
    def __init__(self, name):
        self.name = name
        self.total_points = 0.0
        self.total_hits = 0          # όλα τα hits
        self.valid_hits = 0          # hits πάνω από το όριο (score > 0)
        self.hit_details = []        # λίστα με dicts: score, speed, distance, flight, kind

    def add_hit(self, score, speed, distance, flight, kind="normal"):
        self.total_hits += 1
        if score > 0:
            self.valid_hits += 1
            self.total_points += score
        self.hit_details.append({
            "score": score,
            "speed": speed,
            "distance": distance,
            "flight": flight,
            "kind": kind
        })


class MatchStats:
    def __init__(self):
        self.players = {}
        self.total_hits = 0
        self.total_points = 0.0
        self.spike_scores = []

    def register_player(self, name):
        if name not in self.players:
            self.players[name] = PlayerStats(name)

    def record_hit(self, player, score, speed, distance, flight, kind="normal"):
        self.register_player(player)
        self.players[player].add_hit(score, speed, distance, flight, kind)
        self.total_hits += 1
        if score > 0:
            self.total_points += score
        if kind == "spike":
            self.spike_scores.append(score)

    def get_spike_stats(self):
        if not self.spike_scores:
            return 0, 0.0
        return len(self.spike_scores), sum(self.spike_scores) / len(self.spike_scores)


class GameManager:
    def __init__(self, settings, audio):
        self.settings = settings
        self.audio = audio
        self.match = MatchStats()

        self.current_set = 1
        self.total_sets = self.settings.get("total_sets", 10)

        self.set_active = False
        self.set_start_time = None
        self.last_valid_hit_time = None

        self.set_durations = []   # διάρκεια κάθε σετ σε δευτερόλεπτα

        # για UI (τελευταίες μπάλες)
        self.last_balls = deque(maxlen=40)
        self.last_speed = 0.0
        self.last_distance = 0.0
        self.last_score = 0.0

        self.paused = False

        # για να ενημερωθεί το UI όταν τελειώνει ένα σετ
        self.last_end_reason = None

    # ---------------- Βασικό Game Flow ----------------

    def start_match(self):
        # reset για νέο ματς
        self.match = MatchStats()
        self.current_set = 1
        self.set_durations = []
        self.set_active = False
        self.last_end_reason = None
        self.start_set()

    def start_set(self):
        if self.set_active:
            return
        self.set_active = True
        self.set_start_time = time.time()
        self.last_valid_hit_time = time.time()
        self.audio.play_set_start()

    def end_set(self, reason="unknown"):
        if not self.set_active:
            return
        now = time.time()
        if self.set_start_time:
            duration = now - self.set_start_time
            self.set_durations.append(duration)
        self.set_active = False
        self.set_start_time = None
        self.audio.play_end_set()
        self.current_set += 1
        self.last_end_reason = reason

    def pop_last_end_reason(self):
        """Το UI το καλεί για να δει αν τελείωσε κάποιο σετ."""
        r = self.last_end_reason
        self.last_end_reason = None
        return r

    # ------------- Επεξεργασία χτυπήματος --------------

    def process_hit(self, side, speed, distance, flight):
        if self.paused:
            return

        player_name = "Player A" if side == "A" else "Player B"
        score = 0.0

        min_speed = self.settings.get("min_speed_kmh", 70.0)
        max_dist = self.settings.get("max_allowed_distance_m", 11.0)

        if speed >= min_speed and distance <= max_dist and distance > 0:
            score = (speed / distance) * 10.0
            kind = "spike" if speed > 100 else "normal"
        else:
            kind = "invalid"

        # στατιστικά
        self.match.record_hit(player_name, score, speed, distance, flight, kind)

        # για UI
        self.last_speed = speed
        self.last_distance = distance
        self.last_score = score

        self.last_balls.appendleft({
            "player": side,   # "A" ή "B"
            "score": score,
            "speed": speed,
            "distance": distance
        })

        if score > 0:
            step = int((speed - min_speed) // 10)
            step = max(0, min(step, self.settings.get("sound_levels", 6) - 1))
            self.audio.play_hit_step(step)
            self.last_valid_hit_time = time.time()

        # αυτόματο τέλος σετ από συνολικό χρόνο
        if self.set_active and self.set_start_time:
            elapsed = time.time() - self.set_start_time
            if elapsed >= self.settings.get("set_duration_s", 90):
                self.end_set("timeout")

        # τέλος σετ από no-exchange (ball drop)
        if self.set_active and self.last_valid_hit_time:
            dt = time.time() - self.last_valid_hit_time
            if dt >= self.settings.get("no_exchange_time_s", 1.5):
                self.end_set("no_exchange")

    # ---------------- Βοηθητικά για UI ----------------

    def get_total_score(self):
        return self.match.total_points

    def get_total_valid_hits(self):
        return sum(p.valid_hits for p in self.match.players.values())

    def get_player_score(self, side):
        name = "Player A" if side == "A" else "Player B"
        p = self.match.players.get(name)
        return p.total_points if p else 0.0

    def get_player_valid_hits(self, side):
        name = "Player A" if side == "A" else "Player B"
        p = self.match.players.get(name)
        return p.valid_hits if p else 0

    def get_timer_seconds(self):
        if self.set_active and self.set_start_time:
            return int(time.time() - self.set_start_time)
        return 0

    def toggle_pause(self):
        self.paused = not self.paused
        return self.paused

    # -------- Μέσοι όροι παιχνιδιού & παικτών ---------

    def get_global_avg_speed_distance(self):
        total_speed = 0.0
        total_dist = 0.0
        count = 0
        for p in self.match.players.values():
            for h in p.hit_details:
                if h["score"] > 0:
                    total_speed += h["speed"]
                    total_dist += h["distance"]
                    count += 1
        if count == 0:
            return 0.0, 0.0
        return total_speed / count, total_dist / count

    def get_player_avg_speed_distance(self, side):
        name = "Player A" if side == "A" else "Player B"
        p = self.match.players.get(name)
        if not p:
            return 0.0, 0.0
        total_speed = 0.0
        total_dist = 0.0
        count = 0
        for h in p.hit_details:
            if h["score"] > 0:
                total_speed += h["speed"]
                total_dist += h["distance"]
                count += 1
        if count == 0:
            return 0.0, 0.0
        return total_speed / count, total_dist / count

    # ---------------- Στατιστικά Set ------------------

    def get_set_progress(self):
        return self.current_set, self.total_sets

    def get_avg_set_duration(self):
        if not self.set_durations:
            return 0.0
        return sum(self.set_durations) / len(self.set_durations)

    def get_total_set_duration(self):
        if not self.set_durations:
            return 0.0
        return sum(self.set_durations)

    def apply_auto_leveling(self):
        # δεν το πειράζω τώρα, όπως είχαμε πει
        a = self.match.players.get("Player A", PlayerStats("A"))
        b = self.match.players.get("Player B", PlayerStats("B"))
        a_spikes = sum(1 for h in a.hit_details if h["kind"] == "spike")
        b_spikes = sum(1 for h in b.hit_details if h["kind"] == "spike")
        extra = abs(a_spikes - b_spikes)
        if extra == 0:
            return 0.0
        total_spikes, avg = self.match.get_spike_stats()
        if total_spikes == 0:
            return 0.0
        penalty = extra * avg
        self.match.total_points = max(0.0, self.match.total_points - penalty)
        return penalty
