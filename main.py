import os
import sys
import tkinter as tk
import time
import json
from queue import Queue

# για να βρίσκει το app package
sys.path.append(os.path.dirname(__file__))

from app.game_manager import GameManager
from app.audio_engine import AudioEngine
from radar_emulator import RadarEmulator

BASE = os.path.dirname(__file__)

# φόρτωμα settings
with open(os.path.join(BASE, "settings.json"), encoding="utf-8") as f:
    settings = json.load(f)

# ήχος & game manager
audio = AudioEngine(sounds_path=os.path.join(BASE, "assets", "sounds"))
game = GameManager(settings, audio)


class App(tk.Tk):
    def __init__(self):
        super().__init__()

        # βασικά στοιχεία παραθύρου
        self.title("SpeedRacket Pro")
        self.geometry("1920x1080")
        self.state("zoomed")
        self.configure(bg="#0b0b10")

        self.queue_events = Queue()

        # mock mode ή κανονικό ραντάρ
        if settings.get("mock_mode", True):
            self.em = RadarEmulator(self.queue_events)
            self.em.start()
        else:
            self.em = None

        # Χρώματα
        self.bg = "#0b0b10"
        self.text_color = "#ffffff"
        self.highlight = "#00aaff"

        self.panel_bg = "#102544"        # μπλε panel
        self.panel_border = "#00ff99"    # φωτεινό πράσινο περίγραμμα
        self.panel_shadow = "#04101e"    # σκιά

        # πιο έντονο χρώμα για τα “σημαντικά” panels
        self.panel_strong_blue = "#0b4f9c"

        # Player colors
        self.player_a_color = "#4fb3ff"  # A = μπλε
        self.player_b_color = "#ff9f40"  # B = πορτακαλί

        # mini-cards background
        self.card_bg = "#1a1f2b"
        self.card_border_a = self.player_a_color
        self.card_border_b = self.player_b_color

        # κουμπιά - electric blue esports style
        self.button_style = {
            "bg": "#134A80",                # electric blue
            "fg": "white",
            "activebackground": "#1760A0",
            "activeforeground": "white",
            "font": ("Arial", 14, "bold"),
            "relief": "flat",
            "bd": 0,
            "padx": 18,
            "pady": 8,
        }

        # break timer από settings
        self.break_duration = int(settings.get("break_time_s", 10))
        self.break_remaining = 0
        self.in_break = False
        self.break_visible = False

        # radar sonar ping state
        self.radar_ping_running = False
        self.radar_ping_phase = 0

        # βασικό grid του root
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)  # τίτλος
        self.rowconfigure(1, weight=2)  # κάμερα + SPEED + last hits
        self.rowconfigure(2, weight=0)  # row1 stats
        self.rowconfigure(3, weight=0)  # row2 stats
        self.rowconfigure(4, weight=0)  # row3 stats
        self.rowconfigure(5, weight=0)  # buttons

        self._build_layout()

        # κύριοι βρόχοι
        self.after(100, self.poll_events)
        self.after(200, self.update_ui)

        # ξεκινάμε το radar ping animation (πάντα ενεργό)
        self._start_radar_ping()

    # --------------------------------------------------
    # LAYOUT
    # --------------------------------------------------
    def _build_layout(self):
        # ----- TITLE BAR -----
        title_frame = tk.Frame(self, bg=self.bg)
        title_frame.grid(row=0, column=0,
                         sticky="ew", padx=10, pady=(5, 5))

        self.title_label = tk.Label(
            title_frame,
            text="SpeedRacket Pro",
            bg=self.bg,
            fg="#00ff99",
            font=("Arial", 18, "bold")
        )
        self.title_label.pack(anchor="w")

        line = tk.Frame(title_frame, bg="#00ff99", height=2)
        line.pack(fill="x", pady=(3, 0))

        # ==================================================
        # TOP FRAME: CAMERA | SPEED | LAST HITS
        # ==================================================
        top = tk.Frame(self, bg=self.bg)
        top.grid(row=1, column=0, sticky="ew", padx=10, pady=(8, 4))

        top.columnconfigure(0, weight=0, minsize=500)   # camera area
        top.columnconfigure(1, weight=1, minsize=420)   # speed area (κέντρο)
        top.columnconfigure(2, weight=0, minsize=360)   # last hits area
        top.rowconfigure(0, weight=1)

        # ----- CAMERA LEFT -----
        camera_frame = tk.Frame(top, bg=self.bg)
        camera_frame.grid(row=0, column=0, sticky="nw", padx=(8, 8), pady=0)

        self.camera_panel = tk.Canvas(
            camera_frame,
            bg="#000",
            width=480,
            height=260,
            highlightthickness=2,
            highlightbackground="#444444",
        )
        self.camera_panel.grid(row=0, column=0, sticky="nw")
        self.camera_panel.create_text(
            240,
            130,
            text="CAMERA FEED",
            fill="#777",
            font=("Arial", 18, "bold"),
        )

        # ----- SPEED CENTER -----
        speed_frame = tk.Frame(top, bg=self.bg, width=420, height=200)
        speed_frame.grid(row=0, column=1, sticky="n", pady=(40, 0))
        speed_frame.grid_propagate(False)

        # Γραμμή τίτλου: radar icon + SPEED
        title_row = tk.Frame(speed_frame, bg=self.bg)
        title_row.pack(pady=(0, 6))

        # RADAR ICON (original style + extra arc)

        # RADAR ICON (original style + extra arc, tuned)
        self.radar_icon = tk.Canvas(
            title_row,
            width=30,
            height=30,
            bg=self.bg,
            highlightthickness=0
        )
        self.radar_icon.pack(side="left", padx=(0, 8))

        neon = "#00ffcc"
        cx, cy = 15, 15

        # δύο τόξα ραντάρ (slim arcs, flipped orientation)
        for r in (10, 14):
            x0, y0 = cx - r, cy - r
            x1, y1 = cx + r, cy + r
            self.radar_icon.create_arc(
                x0, y0, x1, y1,
                start=30, extent=120,
                style="arc",
                outline=neon,
                width=2
            )

        # γεμάτος κεντρικός κύκλος (χωρίς τρύπα)
        self.radar_icon.create_oval(
            cx - 3, cy - 3, cx + 3, cy + 3,
            outline=neon,
            fill=neon,
            width=1
        )

        # beam γραμμή (ίδια φορά με το animation)
        self.radar_icon.create_line(
            cx, cy, cx + 10, cy - 8,
            fill=neon,
            width=2
        )

        self.speed_label_title = tk.Label(
            title_row,
            text="SPEED",
            bg=self.bg,
            fg="#ffffff",
            font=("Arial", 22, "bold"),
        )
        self.speed_label_title.pack(side="left")

        # container για PIXEL offset στο value
        self.speed_value_container = tk.Frame(
            speed_frame, bg=self.bg, width=420, height=80
        )
        self.speed_value_container.pack()
        self.speed_value_container.pack_propagate(False)

        # SPEED value (monospace)
        self.speed_label_value = tk.Label(
            self.speed_value_container,
            text="0 km/h",
            bg=self.bg,
            fg="#ffffff",
            font=("Consolas", 46, "bold"),
            width=14,
            anchor="center",
        )
        # μικρό offset για να έρθει το h πάνω από το m στα panels
        self.speed_label_value.place(relx=0.5, rely=0.5, anchor="center", x=-10)


        # ----- LAST HITS RIGHT -----
        hits_outer = tk.Frame(top, bg=self.bg, width=360, height=260)
        hits_outer.grid(row=0, column=2, sticky="ne", padx=(8, 20), pady=0)
        hits_outer.grid_propagate(False)

        hits_frame = tk.Frame(hits_outer, bg=self.bg)
        hits_frame.pack(fill="both", expand=True)

        self.hit_log_label = tk.Label(
            hits_frame,
            text="Hit log",
            bg=self.bg,
            fg="#cccccc",
            font=("Consolas", 10, "italic"),
            anchor="w",
            width=42,
        )
        self.hit_log_label.grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4)
        )

        tk.Label(
            hits_frame,
            text="LAST 4 HITS",
            bg=self.bg,
            fg=self.text_color,
            font=("Arial", 13, "bold"),
        ).grid(row=1, column=0, columnspan=2, pady=(0, 3))

        tk.Label(
            hits_frame,
            text="PLAYER A",
            bg=self.bg,
            fg=self.player_a_color,
            font=("Arial", 10, "bold"),
        ).grid(row=2, column=0, sticky="w", padx=(2, 8))

        tk.Label(
            hits_frame,
            text="PLAYER B",
            bg=self.bg,
            fg=self.player_b_color,
            font=("Arial", 10, "bold"),
        ).grid(row=2, column=1, sticky="w", padx=(2, 8))

        self.last_A_labels = []
        self.last_B_labels = []

        for i in range(4):
            cardA_shadow = tk.Frame(
                hits_frame, bg="#02060d", width=170, height=40
            )
            cardA_shadow.grid(
                row=3 + i, column=0, sticky="w", padx=(4, 2), pady=(2, 1)
            )
            cardA_shadow.grid_propagate(False)

            cardA = tk.Frame(
                cardA_shadow,
                bg=self.card_bg,
                highlightthickness=3,
                highlightbackground=self.card_border_a,
            )
            cardA.pack(fill="both", expand=True, padx=1, pady=1)

            lblA = tk.Label(
                cardA,
                text="",
                bg=self.card_bg,
                fg=self.player_a_color,
                font=("Consolas", 10, "bold"),
                anchor="w",
                justify="left",
                width=18,
            )
            lblA.pack(fill="both", expand=True, padx=4, pady=1)
            self.last_A_labels.append(lblA)

            cardB_shadow = tk.Frame(
                hits_frame, bg="#02060d", width=170, height=40
            )
            cardB_shadow.grid(
                row=3 + i, column=1, sticky="e", padx=(4, 4), pady=(2, 1)
            )
            cardB_shadow.grid_propagate(False)

            cardB = tk.Frame(
                cardB_shadow,
                bg=self.card_bg,
                highlightthickness=3,
                highlightbackground=self.card_border_b,
            )
            cardB.pack(fill="both", expand=True, padx=1, pady=1)

            lblB = tk.Label(
                cardB,
                text="",
                bg=self.card_bg,
                fg=self.player_b_color,
                font=("Consolas", 10, "bold"),
                anchor="w",
                justify="left",
                width=18,
            )
            lblB.pack(fill="both", expand=True, padx=4, pady=1)
            self.last_B_labels.append(lblB)

        # ==================================================
        # ROW 1 PANELS
        # ==================================================
        row1 = tk.Frame(self, bg=self.bg)
        row1.grid(row=2, column=0, sticky="ew", padx=10, pady=(4, 2))
        for c in range(4):
            row1.columnconfigure(c, weight=1)

        self.distance_panel = self._panel(
            row1, 0, "LAST DISTANCE", "0.00 m"
        )
        self.hit_panel = self._panel(
            row1, 1, "LAST HIT SCORE", "0"
        )
        self.game_total_panel = self._panel(
            row1, 2, "GAME TOTAL SCORE / TOTAL HITS", "0  /  0"
        )
        self.game_avg_panel = self._panel(
            row1, 3, "GAME AVG SPD / DIST", "0 km/h\n0.00 m"
        )

        self._make_premium_panel(self.hit_panel)
        self._make_premium_panel(self.game_total_panel)

        # ==================================================
        # ROW 2 PANELS
        # ==================================================
        row2 = tk.Frame(self, bg=self.bg)
        row2.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 2))
        for c in range(5):
            row2.columnconfigure(c, weight=1)

        self.player_a_panel = self._panel(
            row2, 0, "PLAYER A TOTAL SCORE / HITS", "0  /  0"
        )
        self.set_time_panel = self._panel(
            row2, 1, "SET TIME", "00:00"
        )
        self.break_time_panel = self._panel(
            row2, 2, "BREAK TIME", "--:--"
        )
        self.set_progress_panel = self._panel(
            row2, 3, "SET / AVG SET TIME", "Set 1 of 10\nAvg 00:00"
        )
        self.player_b_panel = self._panel(
            row2, 4, "PLAYER B TOTAL SCORE / HITS", "0  /  0"
        )

        self._show_break_panel(False)

        # ==================================================
        # ROW 3 PANELS
        # ==================================================
        row3 = tk.Frame(self, bg=self.bg)
        row3.grid(row=4, column=0, sticky="ew", padx=10, pady=(2, 6))
        for c in range(3):
            row3.columnconfigure(c, weight=1)

        self.avgA_panel = self._panel(
            row3, 0, "PLAYER A AVG SPD / DIST", "0 km/h\n0.00 m"
        )
        self.total_set_time_panel = self._panel(
            row3, 1, "TOTAL SET DURATION", "00:00"
        )
        self.avgB_panel = self._panel(
            row3, 2, "PLAYER B AVG SPD / DIST", "0 km/h\n0.00 m"
        )

        # ==================================================
        # BUTTON BAR
        # ==================================================
        buttons = tk.Frame(self, bg=self.bg)
        buttons.grid(row=5, column=0, pady=(0, 10))
        for c in range(5):
            buttons.columnconfigure(c, weight=1)

        self._add_button(buttons, 0, "START", self.on_start)
        self._add_button(buttons, 1, "PAUSE", self.on_pause)
        self._add_button(buttons, 2, "STOP", self.on_stop)
        self._add_button(buttons, 3, "SAVE", self.on_save)
        self._add_button(buttons, 4, "SETTINGS", self.on_settings)

    # --------------------------------------------------
    # PANEL & BUTTON HELPERS
    # --------------------------------------------------
    def _panel(self, parent, col, title, initial):
        shadow = tk.Frame(parent, bg=self.panel_shadow)
        shadow.grid(row=0, column=col,
                    sticky="nsew", padx=6, pady=1)

        frame = tk.Frame(
            shadow,
            bg=self.panel_bg,
            highlightthickness=2,
            highlightbackground=self.panel_border,
            height=46
        )
        frame.pack(fill="both", expand=True, padx=1, pady=1)

        lbl_title = tk.Label(
            frame,
            text=title,
            bg=self.panel_bg,
            fg=self.highlight,
            font=("Arial", 9, "bold")
        )
        lbl_title.pack(pady=(2, 0))

        lbl_value = tk.Label(
            frame,
            text=initial,
            bg=self.panel_bg,
            fg=self.text_color,
            font=("Consolas", 13, "bold"),
            width=18,
            justify="center"
        )
        lbl_value.pack(pady=(0, 2))

        return {"frame": frame, "title": lbl_title, "value": lbl_value}

    def _make_premium_panel(self, panel_dict):
        frame = panel_dict["frame"]
        frame.config(
            bg=self.panel_strong_blue,
            highlightthickness=3,
            highlightbackground="#00ffcc"
        )
        panel_dict["title"].config(bg=self.panel_strong_blue, fg="#ffffff")
        panel_dict["value"].config(bg=self.panel_strong_blue, fg="#ffffff")

    def _add_button(self, parent, col, text, cmd):
        shadow = tk.Frame(parent, bg=self.panel_shadow)
        shadow.grid(row=0, column=col,
                    padx=6, pady=2, sticky="ew")

        wrapper = tk.Frame(
            shadow,
            bg="#0D2A45",
            highlightthickness=2,
            highlightbackground="#00FFB0"
        )
        wrapper.pack(fill="both", expand=True, padx=1, pady=1)

        btn = tk.Button(
            wrapper,
            text=text,
            command=cmd,
            **self.button_style
        )
        btn.pack(fill="both", expand=True)

        # hover glow σε νεον πράσινο
        def on_enter(e, w=wrapper):
            w.config(highlightbackground="#00ff99")

        def on_leave(e, w=wrapper):
            w.config(highlightbackground="#00FFB0")

        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)

    # --------------------------------------------------
    # BUTTON HANDLERS
    # --------------------------------------------------
    def on_start(self):
        self._set_log("Match START")
        game.start_match()
        self.in_break = False
        self.break_remaining = 0
        self._show_break_panel(False)

    def on_pause(self):
        paused = game.toggle_pause()
        self._set_log("Paused" if paused else "Resumed")

    def on_stop(self):
        self._set_log("Stopped")
        game.end_set("manual")

    def on_save(self):
        fname = f"match_{int(time.time())}.json"
        path = os.path.join(BASE, fname)
        data = {
            "A": game.get_player_score("A"),
            "B": game.get_player_score("B"),
            "total": game.get_total_score()
        }
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        self._set_log(f"Saved {fname}")

    def on_settings(self):
        self._set_log("Settings (not implemented yet)")

    # --------------------------------------------------
    # LOG / BREAK TIMER
    # --------------------------------------------------
    def _set_log(self, msg):
        self.hit_log_label.config(text=f"{msg}")

    def _set_hit_log(self, side, speed, distance, score):
        s = int(round(speed))
        d = distance
        sc = int(round(score))
        self.hit_log_label.config(
            text=f"Hit {side} | {s:3d} km/h | {d:5.2f} m | Score {sc}"
        )

    def start_break(self, duration=None):
        if duration is not None:
            self.break_duration = duration
        self.in_break = True
        self.break_remaining = self.break_duration
        self._set_log("Break")
        self._show_break_panel(True)
        self._tick_break()

    def _tick_break(self):
        if not self.in_break:
            return
        if self.break_remaining <= 0:
            self.in_break = False
            self.break_time_panel["value"].config(text="00:00")
            self._set_log("Break finished")
            self._show_break_panel(False)
            game.start_set()
            return
        self.break_remaining -= 1
        self.after(1000, self._tick_break)

    def _show_break_panel(self, visible: bool):
        if visible:
            self.break_time_panel["title"].config(fg=self.highlight)
            self.break_time_panel["value"].config(fg=self.text_color)
        else:
            self.break_time_panel["title"].config(fg=self.bg)
            self.break_time_panel["value"].config(fg=self.bg)
        self.break_visible = visible

    # --------------------------------------------------
    # RADAR SONAR PING ANIMATION
    # --------------------------------------------------
    def _start_radar_ping(self):
        if self.radar_ping_running:
            return
        self.radar_ping_running = True
        self.radar_ping_phase = 0
        self._radar_ping_step()

    def _radar_ping_step(self):
        if not self.radar_ping_running:
            return

        # καθαρίζουμε το προηγούμενο frame του animation
        self.radar_icon.delete("ping")
        neon = "#00ffcc"

        # ------------------------
        # R2: Glow arc pulse
        # ------------------------
        steps = 24
        phase = self.radar_ping_phase % steps
        min_r = 9
        max_r = 17
        t = phase / (steps - 1)

        cx, cy = 15, 15
        r = min_r + (max_r - min_r) * t
        x0, y0 = cx - r, cy - r
        x1, y1 = cx + r, cy + r

        width = 3 if self.in_break else 2
        self.radar_icon.create_arc(
            x0, y0, x1, y1,
            start=30, extent=120,
            style="arc",
            outline=neon,
            width=width,
            tags="ping"
        )

        # ------------------------
        # R1: Beam sweep
        # ------------------------
        import math
        start_deg = 30
        sweep_deg = 120
        angle_deg = start_deg + sweep_deg * t
        angle_rad = math.radians(angle_deg)
        beam_r = 17

        bx = cx + beam_r * math.cos(angle_rad)
        by = cy - beam_r * math.sin(angle_rad)

        self.radar_icon.create_line(
            cx, cy, bx, by,
            fill=neon,
            width=2 if self.in_break else 1,
            tags="ping"
        )

        # επόμενο frame
        self.radar_ping_phase += 1
        interval = 45 if self.in_break else 110
        self.after(interval, self._radar_ping_step)   


    # --------------------------------------------------
    # EVENT POLLING
    # --------------------------------------------------
    def poll_events(self):
        try:
            while True:
                evt = self.queue_events.get_nowait()
                if evt[0] == "hit":
                    # μην επεξεργάζεσαι hits κατά τη διάρκεια του break
                    if self.in_break:
                        continue
                    _, side, speed, distance, flight = evt
                    game.process_hit(side, speed, distance, flight)
                    self._set_hit_log(side, speed, distance, game.last_score)
        except Exception:
            pass

        self.after(100, self.poll_events)

    # --------------------------------------------------
    def update_ui(self):
        if hasattr(game, "pop_last_end_reason"):
            reason = game.pop_last_end_reason()
            if reason in ("timeout", "no_exchange", "manual"):
                if not self.in_break:
                    self.start_break(duration=10)

        self.speed_label_value.config(
            text=f"{int(game.last_speed):3d} km/h"
        )

        self.distance_panel["value"].config(
            text=f"{game.last_distance:5.2f} m"
        )
        self.hit_panel["value"].config(
            text=str(int(round(game.last_score)))
        )

        total_score = int(round(game.get_total_score()))
        total_hits = game.get_total_valid_hits()
        total_score_str = f"{total_score:4d}"
        total_hits_str = f"{total_hits:4d}"
        self.game_total_panel["value"].config(
            text=f"{total_score_str}  /  {total_hits_str}"
        )

        g_avg_spd, g_avg_dist = game.get_global_avg_speed_distance()
        self.game_avg_panel["value"].config(
            text=f"{int(round(g_avg_spd)):3d} km/h\n{g_avg_dist:5.2f} m"
        )

        score_a = int(round(game.get_player_score("A")))
        hits_a = game.get_player_valid_hits("A")
        score_a_str = f"{score_a:4d}"
        hits_a_str = f"{hits_a:4d}"
        self.player_a_panel["value"].config(
            text=f"{score_a_str}  /  {hits_a_str}"
        )

        score_b = int(round(game.get_player_score("B")))
        hits_b = game.get_player_valid_hits("B")
        score_b_str = f"{score_b:4d}"
        hits_b_str = f"{hits_b:4d}"
        self.player_b_panel["value"].config(
            text=f"{score_b_str}  /  {hits_b_str}"
        )

        secs = game.get_timer_seconds()
        mm, ss = secs // 60, secs % 60
        self.set_time_panel["value"].config(text=f"{mm:02d}:{ss:02d}")

        if self.in_break:
            br = max(0, self.break_remaining)
            bm, bs = br // 60, br % 60
            self.break_time_panel["value"].config(
                text=f"{bm:02d}:{bs:02d}"
            )
            self._show_break_panel(True)
        else:
            self.break_time_panel["value"].config(text="--:--")
            self._show_break_panel(False)

        current_set, total_sets = game.get_set_progress()
        avg_set_sec = game.get_avg_set_duration()
        m2, s2 = int(avg_set_sec) // 60, int(avg_set_sec) % 60
        self.set_progress_panel["value"].config(
            text=f"Set {current_set} of {total_sets}\nAvg {m2:02d}:{s2:02d}"
        )

        a_avg_spd, a_avg_dist = game.get_player_avg_speed_distance("A")
        self.avgA_panel["value"].config(
            text=f"{int(round(a_avg_spd)):3d} km/h\n{a_avg_dist:5.2f} m"
        )

        b_avg_spd, b_avg_dist = game.get_player_avg_speed_distance("B")
        self.avgB_panel["value"].config(
            text=f"{int(round(b_avg_spd)):3d} km/h\n{b_avg_dist:5.2f} m"
        )

        total_set_sec = game.get_total_set_duration()
        m3, s3 = int(total_set_sec) // 60, int(total_set_sec) % 60
        self.total_set_time_panel["value"].config(
            text=f"{m3:02d}:{s3:02d}"
        )

        valid = [e for e in reversed(game.last_balls) if e["score"] > 0]
        a_list = [e for e in valid if e["player"] == "A"][-4:]
        b_list = [e for e in valid if e["player"] == "B"][-4:]

        for i in range(4):
            if i < len(a_list):
                spd_a = int(round(a_list[i]["speed"]))
                sc_a = int(round(a_list[i]["score"]))
                self.last_A_labels[i].config(
                    text=f"{spd_a:3d} km/h  {sc_a:3d} pts"
                )
            else:
                self.last_A_labels[i].config(text="")

            if i < len(b_list):
                spd_b = int(round(b_list[i]["speed"]))
                sc_b = int(round(b_list[i]["score"]))
                self.last_B_labels[i].config(
                    text=f"{spd_b:3d} km/h  {sc_b:3d} pts"
                )
            else:
                self.last_B_labels[i].config(text="")

        self.after(150, self.update_ui)


if __name__ == "__main__":
    app = App()
    app.mainloop()