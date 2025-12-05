import wave, struct, math, os

os.makedirs("assets/sounds", exist_ok=True)

def make_wav(path, freq=200, duration=0.15, volume=0.8, sr=44100):
    n = int(sr * duration)
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        for i in range(n):
            val = int(volume * 32767 * math.sin(2 * math.pi * freq * (i/sr)))
            w.writeframes(struct.pack('<h', val))

event_sounds = {
    "start_set.wav": 440,
    "drop.wav": 220,
    "end_set.wav": 330,
    "timeout.wav": 260,
    "match_end.wav": 180,
    "ui_start.wav": 480
}

for name,freq in event_sounds.items():
    make_wav(f"assets/sounds/{name}", freq=freq)

levels = [70,80,90,100,110,120]
freqs = [120,150,180,220,260,300]

for lvl,f in zip(levels,freqs):
    make_wav(f"assets/sounds/heavy_hit_{lvl}.wav", freq=f)

print("Sounds created.")