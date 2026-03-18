import os
import pygame


class AudioEngine:
    def __init__(self, sounds_path="assets/sounds", volume=0.95, enabled=True):
        self.sounds_path = sounds_path
        self.volume = float(volume)
        self.enabled = bool(enabled)

        self.sounds = {}

        try:
            pygame.mixer.pre_init(44100, -16, 2, 512)
            pygame.init()
        except Exception as e:
            print("Audio init error:", e)
            self.enabled = False

        self._load()

    def _p(self, filename: str) -> str:
        return os.path.join(self.sounds_path, filename)

    def _load_sound(self, key: str, filename: str):
        path = self._p(filename)
        if os.path.exists(path):
            try:
                snd = pygame.mixer.Sound(path)
                snd.set_volume(self.volume)
                self.sounds[key] = snd
                return
            except Exception as e:
                print(f"Audio load error ({filename}):", e)
        self.sounds[key] = None

    def _load(self):
        # --- UI / MATCH / SET ---
        # Τα filenames είναι ΑΚΡΙΒΩΣ όπως τα ανέβασες
        self._load_sound("match_start", "Match-Start.wav")
        self._load_sound("match_end",   "Match-End.wav")

        # set_start = break end / start set (ΝΕΟΣ ήχος)
        self._load_sound("set_start", "Break-End.wav")

        # set_end = end set / start break (ΠΑΛΙΟΣ ήχος)
        self._load_sound("set_end",   "Set-End.wav")

        # Ball drop / no valid hit (timeout reasons)
        self._load_sound("drop", "Ball-drop , No-Valid-Hit.wav")

        # --- HIT STEPS (1..6) ---
        self._load_sound("hit_1", "Πρώτο-Χτύπημα.wav")
        self._load_sound("hit_2", "Δεύτερο-Χτύπημα.wav")
        self._load_sound("hit_3", "Τρίτο-Χτύπημα.wav")
        self._load_sound("hit_4", "Τέταρτο-Χτύπημα.wav")
        self._load_sound("hit_5", "Πέμπτο-Χτύπημα.wav")
        self._load_sound("hit_6", "Έκτο-Χτύπημα.wav")

    def play(self, key: str):
        if not self.enabled:
            return
        snd = self.sounds.get(key)
        if snd:
            try:
                snd.play()
            except Exception as e:
                print("Audio play error:", e)

    # ---- Convenience API used by GameManager ----
    def play_set_start(self):
        self.play("set_start")

    def play_set_end(self):
        self.play("set_end")

    def play_match_start(self):
        self.play("match_start")

    def play_match_end(self):
        self.play("match_end")

    def play_drop(self):
        # ball_drop / no_valid
        self.play("drop")

    def play_hit_step(self, step: int):
        try:
            s = int(step)
        except Exception:
            s = 1
        s = max(1, min(6, s))
        self.play(f"hit_{s}")

    # ---- Generic event mapping for main.py ----
    def play_event(self, name: str):
        name = (name or "").lower().strip()
        mapping = {
            "match_start": "match_start",
            "match_end": "match_end",
            "set_start": "set_start",
            "set_end": "set_end",
            "drop": "drop",
            "ball_drop": "drop",
            "no_valid": "drop",
        }
        key = mapping.get(name)
        if key:
            self.play(key)
