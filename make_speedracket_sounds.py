import os
import math
import wave
from array import array

SR = 44100  # sample rate
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "sounds")

def clamp(x, lo=-1.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x

def write_wav_mono16(path, samples, sr=SR):
    # samples: float [-1..1]
    data = array("h")
    for s in samples:
        s = clamp(s)
        data.append(int(s * 32767))

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sr)
        wf.writeframes(data.tobytes())

def env_adsr(t, attack=0.004, decay=0.06, sustain=0.0, release=0.06, total=0.20):
    # Simple envelope piecewise (A-D-S-R)
    # sustain here is sustain level (0..1); keep small for tech blips
    if t < 0:
        return 0.0
    if t < attack:
        return t / attack
    t -= attack
    if t < decay:
        # decay from 1.0 to sustain
        return 1.0 - (1.0 - sustain) * (t / decay)
    t -= decay
    sustain_time = max(0.0, total - (attack + decay + release))
    if t < sustain_time:
        return sustain
    t -= sustain_time
    if t < release:
        # release from sustain to 0
        return sustain * (1.0 - t / release)
    return 0.0

def sine(f, t):
    return math.sin(2.0 * math.pi * f * t)

def triangle(f, t):
    # triangle wave in [-1..1]
    x = (t * f) % 1.0
    return 4.0 * x - 1.0 if x < 0.5 else 3.0 - 4.0 * x

def chirp(f0, f1, t, dur):
    # linear chirp phase integration
    # f(t) = f0 + (f1-f0)*t/dur
    k = (f1 - f0) / max(dur, 1e-9)
    # phase = 2π ∫ (f0 + kτ) dτ = 2π (f0 t + 0.5 k t^2)
    phase = 2.0 * math.pi * (f0 * t + 0.5 * k * t * t)
    return math.sin(phase)

def make_tone(duration, gen_fn, amp=0.6, adsr=(0.004, 0.06, 0.0, 0.06)):
    a, d, s, r = adsr
    n = int(duration * SR)
    out = [0.0] * n
    for i in range(n):
        t = i / SR
        e = env_adsr(t, attack=a, decay=d, sustain=s, release=r, total=duration)
        out[i] = amp * e * gen_fn(t)
    return out

def mix(*tracks):
    n = max(len(x) for x in tracks)
    out = [0.0] * n
    for tr in tracks:
        for i, s in enumerate(tr):
            out[i] += s
    # soft normalize
    peak = max(1e-9, max(abs(s) for s in out))
    if peak > 1.0:
        out = [s / peak for s in out]
    return out

def silence(duration):
    return [0.0] * int(duration * SR)

def seq(parts):
    out = []
    for p in parts:
        out.extend(p)
    return out

def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    # 1) UI click: very short “tick” + micro chirp
    click = make_tone(
        0.06,
        lambda t: (0.70 * triangle(1800, t) + 0.30 * sine(2400, t)),
        amp=0.7,
        adsr=(0.002, 0.015, 0.0, 0.02),
    )
    click2 = make_tone(
        0.04,
        lambda t: chirp(2600, 1400, t, 0.04),
        amp=0.35,
        adsr=(0.001, 0.010, 0.0, 0.02),
    )
    sr_ui_click = mix(click, click2)

    # 2) UI start: “double ping” up
    p1 = make_tone(
        0.10,
        lambda t: chirp(700, 1100, t, 0.10),
        amp=0.55,
        adsr=(0.003, 0.035, 0.05, 0.05),
    )
    p2 = make_tone(
        0.12,
        lambda t: chirp(900, 1500, t, 0.12),
        amp=0.55,
        adsr=(0.003, 0.040, 0.05, 0.06),
    )
    sr_ui_start = seq([p1, silence(0.03), p2])

    # 3) Set start: slightly longer “radar sweep”
    sr_set_start = make_tone(
        0.22,
        lambda t: chirp(600, 1800, t, 0.22),
        amp=0.60,
        adsr=(0.004, 0.070, 0.06, 0.10),
    )

    # 4) End set: descending sweep
    sr_end_set = make_tone(
        0.20,
        lambda t: chirp(1600, 700, t, 0.20),
        amp=0.60,
        adsr=(0.004, 0.070, 0.06, 0.10),
    )

    # 5) Match end: “triple confirm” (lower + heavier)
    m1 = make_tone(
        0.14,
        lambda t: chirp(900, 600, t, 0.14),
        amp=0.65,
        adsr=(0.004, 0.060, 0.08, 0.07),
    )
    m2 = make_tone(
        0.16,
        lambda t: chirp(800, 520, t, 0.16),
        amp=0.65,
        adsr=(0.004, 0.070, 0.08, 0.08),
    )
    m3 = make_tone(
        0.18,
        lambda t: chirp(720, 420, t, 0.18),
        amp=0.70,
        adsr=(0.004, 0.080, 0.08, 0.10),
    )
    sr_match_end = seq([m1, silence(0.03), m2, silence(0.03), m3])

    # 6) Valid hit: short “tic” + tiny high ping (very fast)
    hit_core = make_tone(
        0.07,
        lambda t: (0.65 * triangle(1400, t) + 0.35 * sine(2200, t)),
        amp=0.75,
        adsr=(0.0015, 0.020, 0.0, 0.03),
    )
    hit_ping = make_tone(
        0.05,
        lambda t: chirp(2400, 3200, t, 0.05),
        amp=0.35,
        adsr=(0.001, 0.015, 0.0, 0.02),
    )
    sr_hit_valid = mix(hit_core, hit_ping)

    files = {
        "sr_ui_click.wav": sr_ui_click,
        "sr_ui_start.wav": sr_ui_start,
        "sr_set_start.wav": sr_set_start,
        "sr_end_set.wav": sr_end_set,
        "sr_match_end.wav": sr_match_end,
        "sr_hit_valid.wav": sr_hit_valid,
    }

    for fn, samples in files.items():
        path = os.path.join(OUT_DIR, fn)
        write_wav_mono16(path, samples)
        print("Wrote:", path)

    print("\nDone. Sounds created in:", OUT_DIR)

if __name__ == "__main__":
    main()
