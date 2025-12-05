import os
import pygame

class AudioEngine:
    def __init__(self, sounds_path="assets/sounds", volume=0.95):
        self.sounds_path = sounds_path
        pygame.mixer.pre_init(44100, -16, 2, 512)
        pygame.init()
        self.volume = volume
        self.sounds = {}
        self._load()

    def _load(self):
        mapping = {
            "set_start": "start_set.wav",
            "drop": "drop.wav",
            "end_set": "end_set.wav",
            "timeout": "timeout.wav",
            "match_end": "match_end.wav",
            "ui_start": "ui_start.wav"
        }
        for k, v in mapping.items():
            p = os.path.join(self.sounds_path, v)
            if os.path.exists(p):
                self.sounds[k] = pygame.mixer.Sound(p)
                self.sounds[k].set_volume(self.volume)
            else:
                self.sounds[k] = None
        for lvl in [70,80,90,100,110,120]:
            name = f"hit_{lvl}"
            p = os.path.join(self.sounds_path, f"heavy_hit_{lvl}.wav")
            if os.path.exists(p):
                self.sounds[name] = pygame.mixer.Sound(p)
                self.sounds[name].set_volume(self.volume)
            else:
                self.sounds[name] = None

    def play(self, key):
        snd = self.sounds.get(key)
        if snd:
            try:
                snd.play()
            except Exception as e:
                print("Audio play error:", e)

    def play_set_start(self):
        self.play("set_start")
    def play_drop(self):
        self.play("drop")
    def play_end_set(self):
        self.play("end_set")
    def play_timeout(self):
        self.play("timeout")
    def play_match_end(self):
        self.play("match_end")
    def play_hit_step(self, step):
        lvl = 70 + int(step)*10
        self.play(f"hit_{lvl}")