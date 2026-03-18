import time
import re
import serial
from serial.tools import list_ports


# ---------- CONFIG ----------
BAUDS = [2400, 4800, 9600, 19200, 38400, 57600, 115200]
SNIFF_SECONDS_PER_COMBO = 2.0     # χρόνος “δοκιμής” για κάθε (COM, baud)
LIVE_PRINT_MAX_LINES = 200        # πόσες γραμμές να τυπώσει στο live (Ctrl+C για stop)
MIN_BYTES_TO_CONSIDER = 8         # αν διαβάσει λιγότερα bytes συνολικά, το θεωρούμε “νεκρό”
# ---------------------------

_NUM_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)")


def available_ports():
    ports = list(list_ports.comports())
    return ports


def read_lines_from_serial(ser, seconds: float):
    """
    Διαβάζει raw bytes για X seconds, σπάει “γραμμές” σε CR/LF, επιστρέφει:
      lines: list[str]
      total_bytes: int
      printable_ratio: 0..1
    """
    t0 = time.time()
    buf = bytearray()
    lines = []
    total_bytes = 0
    printable = 0

    while time.time() - t0 < seconds:
        chunk = ser.read(256)
        if not chunk:
            continue

        total_bytes += len(chunk)
        for b in chunk:
            # printable ASCII coverage
            if 32 <= b <= 126 or b in (9, 10, 13):
                printable += 1

            # line splitting
            if b in (10, 13):  # \n or \r
                if buf:
                    s = buf.decode("utf-8", errors="ignore").strip()
                    buf.clear()
                    if s:
                        lines.append(s)
            else:
                # keep only reasonable ASCII to avoid garbage accumulation
                if 32 <= b <= 126:
                    buf.append(b)

    ratio = (printable / total_bytes) if total_bytes > 0 else 0.0
    return lines, total_bytes, ratio


def score_lines(lines):
    """
    Βαθμολογεί πόσο “μοιάζουν” οι γραμμές με speed output τύπου:
      98,65  /  98.65  /  SPEED: 98,65 km/h
    """
    if not lines:
        return 0, 0, 0

    num_hits = 0
    comma_nums = 0
    short_numeric_lines = 0

    for s in lines:
        m = _NUM_RE.search(s)
        if not m:
            continue
        num_hits += 1
        token = m.group(1)
        if "," in token:
            comma_nums += 1

        # “καθαρή” γραμμή τύπου 98,65 χωρίς πολλά γράμματα
        cleaned = s.strip()
        if len(cleaned) <= 12 and all(ch.isdigit() or ch in ".,- " for ch in cleaned):
            short_numeric_lines += 1

    # Βάρος:
    # - να έχει αριθμούς
    # - να έχει “καθαρές” numeric γραμμές
    # - bonus για comma decimals (ευρωπαϊκό)
    score = (num_hits * 3) + (short_numeric_lines * 5) + (comma_nums * 2)
    return score, num_hits, short_numeric_lines


def try_combo(port: str, baud: int, seconds: float):
    try:
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.2,
        )
    except Exception as e:
        return None, f"OPEN ERROR: {e}"

    try:
        lines, total_bytes, printable_ratio = read_lines_from_serial(ser, seconds)
    finally:
        try:
            ser.close()
        except Exception:
            pass

    if total_bytes < MIN_BYTES_TO_CONSIDER:
        # too little data -> likely not our device or it's silent
        return {
            "port": port,
            "baud": baud,
            "total_bytes": total_bytes,
            "printable_ratio": printable_ratio,
            "lines": lines,
            "score": 0,
            "num_hits": 0,
            "short_numeric_lines": 0,
        }, None

    score, num_hits, short_numeric_lines = score_lines(lines)

    return {
        "port": port,
        "baud": baud,
        "total_bytes": total_bytes,
        "printable_ratio": printable_ratio,
        "lines": lines,
        "score": score,
        "num_hits": num_hits,
        "short_numeric_lines": short_numeric_lines,
    }, None


def pick_best(results):
    # sort by: score desc, printable_ratio desc, total_bytes desc
    results = [r for r in results if r is not None]
    results.sort(key=lambda r: (r["score"], r["printable_ratio"], r["total_bytes"]), reverse=True)
    return results[0] if results else None


def live_print(port: str, baud: int, max_lines: int):
    print("\n" + "=" * 60)
    print(f"LIVE MODE: {port} @ {baud}")
    print("Press Ctrl+C to stop.")
    print("=" * 60)

    ser = serial.Serial(
        port=port,
        baudrate=baud,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=0.2,
    )

    buf = bytearray()
    count = 0

    try:
        while count < max_lines:
            b = ser.read(1)
            if not b:
                continue

            if b in (b"\r", b"\n"):
                if buf:
                    s = buf.decode("utf-8", errors="ignore").strip()
                    buf.clear()
                    if s:
                        print("LINE:", repr(s))
                        count += 1
            else:
                if 32 <= b[0] <= 126:
                    buf += b
    finally:
        try:
            ser.close()
        except Exception:
            pass

    print("\nLive finished (max lines reached).")


def main():
    ports = available_ports()
    if not ports:
        print("No COM ports found.")
        return

    print("Detected COM ports:")
    for p in ports:
        print(f"  {p.device:<6} | {p.description}")

    print("\nScanning (COM, baud) combinations...")
    print(f"  BAUDS: {BAUDS}")
    print(f"  seconds/combo: {SNIFF_SECONDS_PER_COMBO}s\n")

    results = []

    for p in ports:
        port = p.device
        for baud in BAUDS:
            r, err = try_combo(port, baud, SNIFF_SECONDS_PER_COMBO)
            if err:
                # Most combos will fail; don't spam too much
                continue

            results.append(r)
            # Small summary line
            print(
                f"{port:>5} @ {baud:>6} | bytes={r['total_bytes']:>5} | "
                f"print%={int(r['printable_ratio']*100):>3} | "
                f"score={r['score']:>4} | nums={r['num_hits']:>3} | clean={r['short_numeric_lines']:>3}"
            )

    best = pick_best(results)

    if not best or best["score"] == 0:
        print("\nNo strong match found.")
        print("What you can do next:")
        print("  1) Ensure the radar is powered and connected.")
        print("  2) Try moving a target in front of it while scanning.")
        print("  3) Reduce BAUDS list to likely values (2400/4800/9600/19200).")
        print("  4) If device is binary-only, we’ll need a raw hex logger instead of line reader.")
        return

    print("\n" + "-" * 60)
    print("BEST GUESS:")
    print(f"  PORT: {best['port']}")
    print(f"  BAUD: {best['baud']}")
    print(f"  score={best['score']} | bytes={best['total_bytes']} | printable%={int(best['printable_ratio']*100)}")
    print("  sample lines:")
    for s in best["lines"][:10]:
        print("   ", repr(s))
    print("-" * 60)

    # Start live printing from the best combo
    live_print(best["port"], best["baud"], LIVE_PRINT_MAX_LINES)


if __name__ == "__main__":
    main()
