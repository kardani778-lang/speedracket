import os
import json
from collections import defaultdict
from openpyxl import Workbook


def _safe(d, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return cur if cur is not None else default


def _num(x):
    try:
        return float(x)
    except Exception:
        return 0.0


def _date_only(iso):
    if not iso:
        return ""
    return iso[:10]


def _competition_profile(data):
    if not isinstance(data, dict):
        return {}
    cp = data.get("competition_profile", {})
    return cp if isinstance(cp, dict) else {}


def _competition_signature(data):
    try:
        sig = _competition_profile(data).get("signature", "")
        return str(sig).strip()
    except Exception:
        return ""


def _competition_short_label(data):
    try:
        cp = _competition_profile(data)
        label = cp.get("short_label") or cp.get("label") or ""
        return str(label).strip()
    except Exception:
        return ""


def _competition_full_label(data):
    try:
        cp = _competition_profile(data)
        label = cp.get("full_label") or cp.get("label") or ""
        return str(label).strip()
    except Exception:
        return ""


def export_tournament_report(matches_dir, out_path):
    matches = []
    top_hits = []

    for fn in os.listdir(matches_dir):
        if not fn.startswith("match_") or not fn.endswith(".json"):
            continue
        if fn.endswith("_hits.json"):
            continue

        p = os.path.join(matches_dir, fn)

        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue

        score = _num(_safe(data, "leaderboard", "score_total", default=0))
        roster = _safe(data, "leaderboard", "roster_label", default="")
        date_iso = data.get("saved_at_iso", "")
        date = _date_only(date_iso)

        adj_hits = _num(_safe(data, "total", "adjusted_hits", default=0))
        penalty = _num(_safe(data, "total", "penalty", default=0))
        session = _safe(data, "session", "run_id", default="")
        competition_signature = _competition_signature(data)
        competition_short_label = _competition_short_label(data)
        competition_full_label = _competition_full_label(data)

        matches.append({
            "score": score,
            "roster": roster,
            "date": date,
            "date_iso": date_iso,
            "hits": adj_hits,
            "penalty": penalty,
            "match": fn,
            "session": session,
            "competition_signature": competition_signature,
            "competition_short_label": competition_short_label,
            "competition_full_label": competition_full_label,
        })

        hits_file = _safe(data, "attachments", "valid_hits", "filename")
        if hits_file:
            hp = os.path.join(matches_dir, hits_file)
            if os.path.exists(hp):
                try:
                    with open(hp, "r", encoding="utf-8") as hf:
                        hdata = json.load(hf)

                    for h in hdata.get("hits", []):
                        speed = _num(h.get("speed_kmh", h.get("speed", 0)))
                        score_h = _num(h.get("score", 0))
                        player = h.get("player", "")

                        top_hits.append({
                            "speed": speed,
                            "score": score_h,
                            "player": player,
                            "match": fn,
                            "date": date,
                        })
                except Exception:
                    pass

    matches.sort(key=lambda x: x["score"], reverse=True)
    top_hits.sort(key=lambda x: x["speed"], reverse=True)

    wb = Workbook()

    # ================= RANKING =================
    ws = wb.active
    ws.title = "Ranking"
    ws.append([
        "Rank", "Score", "Players", "Hits", "Penalty", "Match", "Date",
        "Signature", "Ruleset", "Ruleset Full"
    ])

    for i, m in enumerate(matches, 1):
        ws.append([
            i,
            m["score"],
            m["roster"],
            m["hits"],
            m["penalty"],
            m["match"],
            m["date"],
            m["competition_signature"],
            m["competition_short_label"],
            m["competition_full_label"],
        ])

    # ================= FAIR RANKING =================
    ws_fair = wb.create_sheet("Fair Ranking")
    ws_fair.append([
        "Ruleset", "Signature", "Rank", "Score", "Players", "Hits",
        "Penalty", "Match", "Date", "Ruleset Full"
    ])

    fair_groups = defaultdict(list)
    for m in matches:
        sig = (m.get("competition_signature") or "").strip()
        if sig:
            fair_groups[sig].append(m)

    for sig in sorted(fair_groups.keys()):
        group = sorted(fair_groups[sig], key=lambda x: x["score"], reverse=True)
        short_label = group[0].get("competition_short_label", "") if group else ""
        full_label = group[0].get("competition_full_label", "") if group else ""

        for i, m in enumerate(group, 1):
            ws_fair.append([
                short_label,
                sig,
                i,
                m["score"],
                m["roster"],
                m["hits"],
                m["penalty"],
                m["match"],
                m["date"],
                full_label,
            ])

        ws_fair.append([])

    # ================= TOP HITS =================
    ws2 = wb.create_sheet("Top Hits")
    ws2.append(["Rank", "Speed", "Score", "Player", "Match", "Date"])

    for i, h in enumerate(top_hits[:100], 1):
        ws2.append([i, h["speed"], h["score"], h["player"], h["match"], h["date"]])

    # ================= STATS =================
    ws3 = wb.create_sheet("Stats")

    total_matches = len(matches)
    total_scores = sum(m["score"] for m in matches)
    total_hits = sum(m["hits"] for m in matches)

    avg_score = total_scores / total_matches if total_matches else 0
    best_score = matches[0]["score"] if matches else 0
    avg_hit_speed = sum(h["speed"] for h in top_hits) / len(top_hits) if top_hits else 0

    ws3.append(["Metric", "Value"])
    ws3.append(["Matches", total_matches])
    ws3.append(["Avg Score", avg_score])
    ws3.append(["Best Score", best_score])
    ws3.append(["Total Hits", total_hits])
    ws3.append(["Avg Hit Speed", avg_hit_speed])

    # ================= BY DATE =================
    ws4 = wb.create_sheet("By Date")

    by_date = defaultdict(list)
    for m in matches:
        by_date[m["date"]].append(m["score"])

    ws4.append(["Date", "Matches", "Total Score", "Avg Score"])

    for d, scores in sorted(by_date.items()):
        ws4.append([d, len(scores), sum(scores), sum(scores) / len(scores)])

    # ================= BY PLAYERS =================
    ws5 = wb.create_sheet("By Players")

    by_players = defaultdict(list)
    for m in matches:
        by_players[m["roster"]].append(m["score"])

    ws5.append(["Players", "Matches", "Best", "Avg", "Total"])

    for p, scores in by_players.items():
        ws5.append([p, len(scores), max(scores), sum(scores) / len(scores), sum(scores)])

    # ================= BY SESSION =================
    ws6 = wb.create_sheet("By Session")

    by_session = defaultdict(list)
    for m in matches:
        by_session[m["session"]].append(m["score"])

    ws6.append(["Session", "Matches", "Best", "Avg"])

    for s, scores in by_session.items():
        ws6.append([s, len(scores), max(scores), sum(scores) / len(scores)])

    # ================= BY RULESET =================
    ws7 = wb.create_sheet("By Ruleset")

    grouped = defaultdict(list)
    short_labels = {}
    full_labels = {}

    for m in matches:
        sig = (m.get("competition_signature") or "").strip() or "legacy/no_profile"
        grouped[sig].append(m["score"])
        if sig not in short_labels:
            short_labels[sig] = (m.get("competition_short_label") or "").strip()
        if sig not in full_labels:
            full_labels[sig] = (m.get("competition_full_label") or "").strip()

    ws7.append(["Signature", "Ruleset", "Ruleset Full", "Matches", "Best", "Avg", "Total"])

    for sig, scores in grouped.items():
        ws7.append([
            sig,
            short_labels.get(sig, ""),
            full_labels.get(sig, ""),
            len(scores),
            max(scores),
            sum(scores) / len(scores),
            sum(scores),
        ])

    wb.save(out_path)
