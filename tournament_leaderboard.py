import os, json, glob
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
MATCHES_DIR = os.path.join(BASE, "matches")

def safe_float(x, default=0.0):
    try:
        return float(x)
    except Exception:
        return default

def build_label(d):
    # Prefer the new saved label
    lb = d.get("leaderboard", {}) if isinstance(d, dict) else {}
    if isinstance(lb, dict) and lb.get("roster_label"):
        return lb["roster_label"]

    # Fallback from players A/B names (and optional name2 if you add it later)
    players = d.get("players", {}) if isinstance(d, dict) else {}
    A = players.get("A", {}) if isinstance(players, dict) else {}
    B = players.get("B", {}) if isinstance(players, dict) else {}

    def pick(*vals):
        for v in vals:
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    a1 = pick(A.get("name"))
    a2 = pick(A.get("name2"))
    b1 = pick(B.get("name"))
    b2 = pick(B.get("name2"))

    left = " / ".join([x for x in [a1, a2] if x])
    right = " / ".join([x for x in [b1, b2] if x])
    if left and right:
        return f"{left} + {right}"
    return left or right or "TEAM"

def get_score(d):
    lb = d.get("leaderboard", {}) if isinstance(d, dict) else {}
    if isinstance(lb, dict) and "score_total" in lb:
        return safe_float(lb.get("score_total"), 0.0)
    return safe_float(d.get("total", {}).get("adjusted_total"), 0.0)

def get_stamp(path, d):
    # prefer saved_at_iso if exists
    if isinstance(d, dict) and isinstance(d.get("saved_at_iso"), str):
        return d["saved_at_iso"]
    # fallback filename timestamp
    return os.path.basename(path)

def main():
    files = sorted(glob.glob(os.path.join(MATCHES_DIR, "match_*.json")))
    rows = []

    for fp in files:
        try:
            with open(fp, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue

        rows.append({
            "file": os.path.basename(fp),
            "when": get_stamp(fp, d),
            "team": build_label(d),
            "score": get_score(d),
        })

    rows.sort(key=lambda r: r["score"], reverse=True)

    print("\n=== TOURNAMENT LEADERBOARD (by TOTAL SCORE) ===\n")
    for i, r in enumerate(rows[:20], start=1):
        print(f"{i:>2}. {r['team']:<30}  {r['score']:.2f}   ({r['when']})")

    print(f"\nTotal matches found: {len(rows)}")

if __name__ == "__main__":
    main()
