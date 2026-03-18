import pygame
import os

class SoundEngine:
    def __init__(self):
        pygame.mixer.init()

        base = os.path.join("assets", "sounds")
        self.sounds = {}

        def load(name):
            path = os.path.join(base, name)
            if os.path.exists(path):
                self.sounds[name] = pygame.mixer.Sound(path)
            else:
                print(f"[Warning] Missing sound: {path}")

        # UI sounds
        load("ui_start.wav")

        # Match events
        load("start_set.wav")
        load("end_set.wav")
        load("drop.wav")
        load("timeout.wav")
        load("match_end.wav")

        # Heavy hit sounds
        for lvl in [70, 80, 90, 100, 110, 120]:
            load(f"heavy_hit_{lvl}.wav")

    def play(self, name):
        if name in self.sounds:
            try:
                self.sounds[name].play()
            except:
                print(f"[Error] Sound {name} failed to play.")
        else:
            print(f"[Warning] Sound '{name}' not loaded.")
