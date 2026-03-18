import os
import sys
import json
import tkinter as tk
import threading
import time
import uuid
import platform
from datetime import datetime
from queue import Queue, Empty
from radar_emulator import RadarEmulator
from radar_serial_reader import SerialRadarReader
from camera_manager import CameraManager
import zipfile
import glob
import hashlib
from hw_timer_display import create_display_from_settings

try:
    import cv2
    from PIL import Image, ImageTk
except Exception:
    cv2 = None
    Image = None
    ImageTk = None


BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(BASE)

# ----------- CORRECT IMPORTS ----------
from make_sounds import SoundEngine
from app.audio_engine import AudioEngine
from app.game_manager import GameManager

# ----------- LOAD SETTINGS ------------
settings_path = os.path.join(BASE, "settings.json")

defaults = {
        "total_sets": 10,
        "set_duration_s": 60,
        "break_time_s": 15,
        "sets_before_long_break": 5,
        "long_break_time_s": 30,
        "min_speed_kmh": 70.0,
        "max_allowed_distance_m": 11.0,
        "no_exchange_time_s": 2.0,
        "no_power_hit_time_s": 20.0,
        "allow_early_start": True,
        "auto_leveling_enabled": True,
        "auto_save_on_end": False,
        "match_mode": "training",
        "radar_com_port": "COM3",
        "radar_baud": 2400,
        "mock_mode": False,
        "camera_enabled": True,
        "camera_record_on_start": False,
        "camera_device_index": 2,
        "camera_width": 640,
        "camera_height": 360,
        "camera_fps": 30,
        "camera_preview_mode": "fill",          # "fill" or "fit"
        "camera_autocrop_black_bars": True,    # True/False
        "sound_enabled": True,
        "sound_levels": 6,       # ήδη το χρησιμοποιεί ο GameManager
        "sound_volume": 0.8,     # προαιρετικό (αν το υποστηρίξουμε)
        "auto_zip_on_save": False,
        "auto_zip_requires_video": False
    }

def round_floats(obj, ndigits=2):
    """
    Recursively round ALL float values in dicts/lists to ndigits.
    Leaves ints, strings, bools untouched.
    """
    if isinstance(obj, float):
        return round(obj, ndigits)
    if isinstance(obj, dict):
        return {k: round_floats(v, ndigits) for k, v in obj.items()}
    if isinstance(obj, list):
        return [round_floats(v, ndigits) for v in obj]
    return obj

def parse_time_to_seconds(v, allow_float=False):
    """
    Accepts:
      120
      "120"
      "90s"
      "2m"
      "1:30"
      "2"  (plain number -> minutes)
    Returns seconds (int by default, float if allow_float=True)
    """
    if v is None:
        return 0.0 if allow_float else 0

    # numeric already
    if isinstance(v, (int, float)):
        return float(v) if allow_float else int(v)

    s = str(v).strip().lower()

    # mm:ss
    if ":" in s:
        try:
            m, s2 = s.split(":")
            val = float(m) * 60.0 + float(s2)
            return val if allow_float else int(val)
        except:
            return 0.0 if allow_float else 0

    # minutes (e.g. 2m, 1.5m)
    if s.endswith("m"):
        try:
            val = float(s[:-1]) * 60.0
            return val if allow_float else int(val)
        except:
            return 0.0 if allow_float else 0

    # milliseconds (e.g. 800ms)
    if s.endswith("ms"):
        try:
            val = float(s[:-2]) / 1000.0
            return val if allow_float else int(val)
        except:
            return 0.0 if allow_float else 0

    # seconds (e.g. 1.2s)
    if s.endswith("s"):
        try:
            val = float(s[:-1])
            return val if allow_float else int(val)
        except:
            return 0.0 if allow_float else 0

    # plain number → seconds
    try:
        val = float(s)
        return val if allow_float else int(val)
    except:
        return 0.0 if allow_float else 0

# ---- SETTINGS LOAD (defaults + settings.json merge) ----
settings_path = os.path.join(BASE, "settings.json")

# 1) Ξεκινάμε από defaults (ΠΟΤΕ δεν χάνουμε keys)
settings = dict(defaults)

# 2) Αν υπάρχει settings.json, κάνουμε merge
if os.path.exists(settings_path):
    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            settings.update(loaded)
    except Exception as e:
        print("WARNING: settings.json load failed:", e)
        
# ✅ NORMALIZE TIME SETTINGS (accept m, s, mm:ss)
# set/break = ints, thresholds = floats
for k in ("set_duration_s", "break_time_s", "long_break_time_s"):
    if k in settings:
        settings[k] = int(parse_time_to_seconds(settings[k], allow_float=False))

for k in ("no_exchange_time_s", "no_power_hit_time_s"):
    if k in settings:
        settings[k] = float(parse_time_to_seconds(settings[k], allow_float=True))
    

# ----------- INIT ENGINES -------------
sound_engine = SoundEngine()
audio_engine = AudioEngine(
    sounds_path=os.path.join(BASE, "assets", "sounds"),
    volume=float(settings.get("sound_volume", 0.8))
)


# -------------------------------------------------------
#                  TKINTER APP STARTS HERE
# -------------------------------------------------------
class MainApp(tk.Tk):
    def __init__(self):
        super().__init__()

        # ✅ flag για ασφαλές κλείσιμο
        self.closing = False
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # ✅ AUTO SAVE ON END guard (fire once per match)
        self._auto_saved_on_end = False
        self._auto_save_job = None
        
        self._ui_after_id = None
        self._last_evt_id = None

        # βασικά στοιχεία παραθύρου
        self.title("SpeedRacket Pro")
        self.geometry("1920x1080")
        self.state("zoomed")
        self.configure(bg="#0b0b10")

        # Χρώματα
        self.bg = "#0b0b10"
        self.text_color = "#ffffff"
        self.highlight = "#00aaff"

        self.panel_bg = "#102544"
        self.panel_border = "#00ff99"
        self.panel_shadow = "#04101e"
        self.panel_strong_blue = "#0b4f9c"

        # Player colors
        self.player_a_color = "#4fb3ff"
        self.player_b_color = "#00ff99"

        # mini-cards background
        self.card_bg = "#1a1f2b"
        self.card_border_a = self.player_a_color
        self.card_border_b = self.player_b_color

        # κουμπιά style
        self.button_style = {
            "bg": "#134A80",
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
        self.break_paused = False
        self.break_visible = False       
        self._ui_after_id = None
        self._last_status_hit_id = None
        self._ui_running = False
        self._last_event_msg = ""
        self._break_msg = ""
        self._status_override_msg = ""
        self._status_override_until = 0.0
        self.run_id = str(uuid.uuid4())
        self._rec_blink_on = True
        self._rec_blink_after_id = None
        self._auto_level_applied = False



        # radar sonar ping state
        self.radar_ping_running = False
        self.radar_ping_phase = 0

        # -------- Core objects --------
        self.queue_events = Queue()
        self.game = GameManager(settings, audio=audio_engine)
        
        # HW external timer display (ESP32 / Fake)
        try:
            self.hw_display = create_display_from_settings(settings)
        except Exception as e:
            print("HW display disabled:", e)
            self.hw_display = None

        def _as_bool(v):
            if isinstance(v, bool):
                return v
            if isinstance(v, (int, float)):
                return v != 0
            if isinstance(v, str):
                return v.strip().lower() in ("1", "true", "yes", "on")
            return False

        if _as_bool(settings.get("mock_mode", False)):
            self.radar = RadarEmulator(self.queue_events, self.game, interval=(0.48, 0.55))
        else:
            self.radar = SerialRadarReader(
                self.queue_events,
                self.game,
                port=str(settings.get("radar_com_port", "COM3")),
                baud=int(settings.get("radar_baud", 2400)),
            )

        self.radar.start()

        # βασικό grid του root
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=2)
        self.rowconfigure(2, weight=0)
        self.rowconfigure(3, weight=0)
        self.rowconfigure(4, weight=0)
        self.rowconfigure(5, weight=0)

        # ✅ Χτίζει ΟΛΟ το UI (labels/panels)
        self._build_layout()

        # ✅ ξεκινάμε radar ping animation
        self._start_radar_ping()

        # ✅ κύριοι βρόχοι (ΜΟΝΟ ΕΔΩ, ΜΙΑ ΦΟΡΑ)
        self.after(50, self.poll_events)
        self._arm_update_ui(200)
        
        self._camera_photo = None  # για να μη χάνεται από garbage collector

        self.camera = CameraManager(
            base_dir=BASE,
            enabled=bool(settings.get("camera_enabled", False)),
            device_index=int(settings.get("camera_device_index", 0)),
            width=int(settings.get("camera_width", 640)),
            height=int(settings.get("camera_height", 360)),
            fps=int(settings.get("camera_fps", 30)),
        )
        
        # ✅ feed HUD strings to camera thread (so they get burned into the recorded video)
        try:
            self._video_hud_cache = {"status": "", "total": "", "avg": "", "set": ""}
            self.camera.set_overlay_callback(lambda: getattr(self, "_video_hud_cache", {}))
        except Exception:
            pass
        
        # ξεκινάει το preview loop (αν το camera_enabled είναι True)
        self.after(200, self._update_camera_preview)


        # αν είναι enabled, ξεκίνα preview
        try:
            self.camera.start_preview()
        except Exception:
            pass
        
    def _clear_break_status(self):
        self._last_break_msg = None
        self._break_msg = None



    def on_close(self):
        self.closing = True

        # stop radar thread (if any)
        try:
            if hasattr(self, "radar") and self.radar:
                self.radar.stop()
                try:
                    self.radar.join(timeout=1.0)
                except Exception:
                    pass
        except Exception as e:
            print("close radar error:", e)

        # stop camera (if any)
        try:
            if hasattr(self, "camera") and self.camera:
                self.camera.stop_recording()
                try:
                    self._stop_rec_blink()
                except Exception:
                    pass
                self.camera.stop_preview()
        except Exception as e:
            print("close camera error:", e)

        self.destroy()
        
    def _get_name_or_default(self, var, default: str):
        try:
            s = var.get().strip()
            return s if s else default
        except Exception:
            return default

        
    def _uppercase_var(self, var: tk.StringVar):
        # Guard to avoid recursion when we set() inside trace
        if getattr(self, "_upper_guard", False):
            return
        try:
            s = var.get()
            up = s.upper()
            if s != up:
                self._upper_guard = True
                var.set(up)
        finally:
            self._upper_guard = False

        # Names (fallback if empty)
        nameA = self._get_name_or_default(self.playerA_name_var, "PLAYER A")
        nameB = self._get_name_or_default(self.playerB_name_var, "PLAYER B")

        # Panel titles that will be shown on the UI panels
        self.playerA_panel_title_var.set(f"{nameA} TOTAL SCORE / HITS")
        self.playerB_panel_title_var.set(f"{nameB} TOTAL SCORE / HITS")



    # --------------------------------------------------
    # LAYOUT
    # --------------------------------------------------
    def _build_layout(self):
        # ----- TITLE BAR -----
        title_frame = tk.Frame(self, bg=self.bg)
        title_frame.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 2))

        title_frame.grid_columnconfigure(0, weight=1)
        title_frame.grid_columnconfigure(1, weight=0)

        self.title_label = tk.Label(
            title_frame,
            text="SpeedRacket Pro",
            bg=self.bg,
            fg="#00ff99",
            font=("Arial", 18, "bold")
        )
        self.title_label.grid(row=0, column=0, sticky="w")

        try:
            self.logo_img = tk.PhotoImage(
                file=os.path.join(BASE, "assets", "sounds", "logo_small.png")
            )
            self.logo_label = tk.Label(title_frame, image=self.logo_img, bg=self.bg)
            self.logo_label.grid(row=0, column=1, sticky="e")
        except Exception as e:
            print("Logo load failed:", e)

        # ✅ Underline κάτω από ΤΙΤΛΟ + LOGO (χωρίς να αλλάζει το layout)
        self.title_underline = tk.Frame(title_frame, bg="#00ff99", height=2)
        self.title_underline.place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")

        
        # ------------------------------
        # Player names (2 lines per side)
        # Shown ONLY in the bottom name panels
        # ------------------------------
        self.playerA_name_var  = tk.StringVar(value="")
        self.playerA_name_var2 = tk.StringVar(value="")
        self.playerB_name_var  = tk.StringVar(value="")
        self.playerB_name_var2 = tk.StringVar(value="")

        # auto-uppercase while typing
        self.playerA_name_var.trace_add("write",  lambda *_: self._uppercase_var(self.playerA_name_var))
        self.playerA_name_var2.trace_add("write", lambda *_: self._uppercase_var(self.playerA_name_var2))
        self.playerB_name_var.trace_add("write",  lambda *_: self._uppercase_var(self.playerB_name_var))
        self.playerB_name_var2.trace_add("write", lambda *_: self._uppercase_var(self.playerB_name_var2))

        # ==================================================
        # TOP FRAME: CAMERA | SPEED | LAST HITS
        # ==================================================
        top = tk.Frame(self, bg=self.bg)
        top.grid(row=1, column=0, sticky="ew", padx=10, pady=(8, 4))

        top.columnconfigure(0, weight=2, minsize=500)   # camera expands
        top.columnconfigure(1, weight=1, minsize=340)
        top.columnconfigure(2, weight=0, minsize=260)

        camera_frame = tk.Frame(top, bg=self.bg)
        camera_frame.grid(row=0, column=0, sticky="nsew", padx=(8, 8), pady=0)
        camera_frame.grid_rowconfigure(0, weight=1)
        camera_frame.grid_columnconfigure(0, weight=1)

        self.camera_panel = tk.Canvas(
            camera_frame,
            bg="#000",
            highlightthickness=2,
            highlightbackground="#444444",
        )
        self.camera_panel.grid(row=0, column=0, sticky="nsew")
        
        # REC overlay items (Canvas ids) - created once, then shown/hidden
        self._rec_dot_id = None
        self._rec_text_id = None
        # HUD overlay ids on camera (Canvas)
        self._cam_status_id = None   # top-right (STATUS HIT)
        self._cam_total_id  = None   # top-left  (GAME TOTAL numbers)
        self._cam_avg_id    = None   # bottom-left (AVG SPEED only)
        self._cam_set_id    = None   # bottom-center (SET line + total set duration)

        # ----- SPEED CENTER -----
        speed_frame = tk.Frame(top, bg=self.bg, width=320, height=200)
        speed_frame.grid(row=0, column=1, sticky="n", pady=(40, 0))
        speed_frame.grid_propagate(False)

        # Γραμμή τίτλου: radar icon + SPEED
        title_row = tk.Frame(speed_frame, bg=self.bg)
        title_row.pack(pady=(0, 6))

        # RADAR ICON (bigger & clearer)
        self.radar_icon = tk.Canvas(
            title_row,
            width=42,
            height=42,
            bg=self.bg,
            highlightthickness=0
        )
        self.radar_icon.pack(side="left", padx=(0, 10), pady=(12, 0))

        neon = "#00ffcc"
        cx, cy = 21, 21

        # τόξα ραντάρ – 3 απομακρυσμένα, παχύτερα arcs
        for r in (10, 15, 20):
            x0, y0 = cx - r, cy - r
            x1, y1 = cx + r, cy + r
            self.radar_icon.create_arc(
                x0, y0, x1, y1,
                start=30, extent=120,
                style="arc",
                outline=neon,
                width=2
            )

        # γεμάτη κεντρική τελεία (χωρίς τρύπα)
        self.radar_icon.create_oval(
            cx - 3, cy - 3, cx + 3, cy + 3,
            fill=neon,
            outline=neon
        )
        
        self.speed_label_title = tk.Label(
        title_row,
        text="SPEED",
        bg=self.bg,
        fg="#ffffff",
        font=("Arial", 22, "bold"),
        )
        self.speed_label_title.pack(side="left")

        # ---------------------------------------------------
        # SPEED VALUE ROW (χρησιμοποιεί ΜΟΝΟ pack)
        # ---------------------------------------------------
        value_row = tk.Frame(speed_frame, bg=self.bg)
        value_row.pack(pady=(0, 0))

        # ---- BIG NUMBER ----
        self.speed_value_number = tk.Label(
            value_row,
            text="000",
            bg=self.bg,
            fg="white",
            font=("Lucida Console", 66, "bold"),
            width=3,          # κρατάει σταθερό χώρο
            anchor="e"        # δεξιά στοίχιση → km/h έρχεται πιο κοντά
        )
        self.speed_value_number.pack(side="left", padx=(0, 0))

        # ---- "km/" ----
        self.speed_value_km = tk.Label(
            value_row,
            text="km/",
            bg=self.bg,
            fg="white",
            font=("Lucida Console", 26, "bold")
        )
        self.speed_value_km.pack(side="left", padx=(2, 0), pady=(28, 0))

        # ---- "h" ----
        self.speed_value_h = tk.Label(
            value_row,
            text="h",
            bg=self.bg,
            fg="white",
            font=("Lucida Console", 26, "bold")
        )
        self.speed_value_h.pack(side="left", padx=(0, 0), pady=(28, 0))


        
        # ελαφρύ αρνητικό padding για να “έρθει” προς τα αριστερά
        self.speed_value_h.pack(side="left", padx=(0, 0))

        # ----- LAST HITS RIGHT -----
        hits_outer = tk.Frame(top, bg=self.bg, width=280, height=260)
        hits_outer.grid(row=0, column=2, sticky="ne", padx=(8, 0), pady=0)
        hits_outer.grid_propagate(False)

        hits_frame = tk.Frame(hits_outer, bg=self.bg)
        hits_frame.pack(fill="both", expand=True)

        # grid columns για τα LAST 5 HITS
        hits_frame.grid_columnconfigure(0, weight=1)
        hits_frame.grid_columnconfigure(1, weight=1)


        self.hit_log_label = tk.Label(
            hits_frame,
            text="",  # ✅ ξεκινάει κενό
            bg=self.bg,
            fg="#cccccc",
            font=("Lucida Console", 9, "italic"),
            anchor="center",
            width=42,
        )

        self.hit_log_label.grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=(0, 2), pady=(0, 4)
        )

        tk.Label(
            hits_frame,
            text="LAST 5 HITS",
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

        LAST_HITS_COUNT = 5

        for i in range(LAST_HITS_COUNT):
        
        

            cardA_shadow = tk.Frame(
                hits_frame, bg="#02060d", width=170, height=40
            )
            cardA_shadow.grid(
                row=3 + i, column=0, sticky="w", padx=(0, 2), pady=(2, 1)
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
                fg="white" ,
                font=("Lucida Console", 10, "bold"),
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
                row=3 + i, column=1, sticky="w", padx=(0, 2), pady=(2, 1)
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
                fg="white" ,
                font=("Lucida Console", 10, "bold"),
                anchor="w",
                justify="left",
                width=18,
            )
            lblB.pack(fill="both", expand=True, padx=4, pady=1)
            self.last_B_labels.append(lblB)
            
        # ==================================================
        # SYSTEM / FLOW BAR  (κάτω από LAST 5 HITS)
        # ==================================================
        SYSTEM_BAR_H = 28
        system_row = 3 + LAST_HITS_COUNT

        system_bar = tk.Frame(hits_frame, bg=self.bg, height=SYSTEM_BAR_H)
        system_bar.grid(
            row=system_row,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=(0, 2),
            pady=(2, 0)
        )
        system_bar.grid_propagate(False)

        # 🔒 κλείδωμα ύψους για να ΜΗΝ σπρώχνει τα LAST HITS
        hits_frame.grid_rowconfigure(system_row, minsize=SYSTEM_BAR_H)

        # layout inside system bar: label left (expand), 🏆 right (fixed)
        system_bar.grid_columnconfigure(0, weight=1)
        system_bar.grid_columnconfigure(1, weight=0)

        self.system_log_label = tk.Label(
            system_bar,
            text="",
            bg=self.bg,
            fg="#00ff99",
            font=("Arial", 14, "bold"),
            anchor="w",
            padx=0
        )
        self.system_log_label.grid(row=0, column=0, sticky="ew", padx=(6, 2), pady=(0, 0))

        self.leaderboard_btn = tk.Button(
            system_bar,
            text="🏆",
            command=self.on_leaderboard,
            bg=self.bg,
            fg="#FFD700",
            activebackground=self.bg,
            activeforeground="#FFF1A8",
            bd=0,
            relief="flat",
            font=("Arial", 14, "bold"),
            takefocus=0,
            cursor="hand2",
            padx=2,
            pady=0,
        )
        self.leaderboard_btn.grid(row=0, column=1, sticky="e", padx=(2, 6), pady=0)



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
        
        self.distance_panel["value"].config(anchor="center")
        self.distance_panel["value"].config(font=("Consolas", 14, "bold"))
        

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

        # ROW 2 PANELS
        row2 = tk.Frame(self, bg=self.bg)
        row2.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 2))

        # 🔒 ΚΛΕΙΔΩΝΟΥΜΕ ΤΟ GRID
        row2.grid_columnconfigure(0, weight=5, uniform="row2")  # PLAYER A
        row2.grid_columnconfigure(1, weight=1, uniform="row2")  # SET TIME
        row2.grid_columnconfigure(2, weight=1, uniform="row2")  # BREAK TIME
        row2.grid_columnconfigure(3, weight=2, uniform="row2")  # SET / AVG
        row2.grid_columnconfigure(4, weight=5, uniform="row2")  # PLAYER B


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
        
        
        # ==================================================
        # COLORS: Make TOTAL panels (title + value) YELLOW
        # ==================================================
        YELLOW = "#FFEA00"




        for p in (self.game_total_panel, self.player_a_panel, self.player_b_panel):
            try:
                p["title"].config(fg=YELLOW)
                p["value"].config(fg=YELLOW)
            except Exception:
                pass


        self._show_break_panel(False)

        # ==================================================
        # ROW 3 PANELS
        # ==================================================
        row3 = tk.Frame(self, bg=self.bg)
        row3.grid(row=4, column=0, sticky="ew", padx=10, pady=(2, 6))

        row3.columnconfigure(0, weight=1)  # PLAYER A AVG (πλατύ)
        row3.columnconfigure(1, weight=3)  # RETURN SPEED (στενό)
        row3.columnconfigure(2, weight=3)  # TOTAL SET (στενό)
        row3.columnconfigure(3, weight=1)  # PLAYER B AVG (πλατύ)


        self.avgA_panel = self._panel(
            row3, 0, "PLAYER A AVG SPD / DIST", "0 km/h\n0.00 m"
        )

        self.total_set_time_panel = self._panel(
            row3, 1, "TOTAL SET DURATION", "00:00"
        )

        self.return_speed_panel = self._panel(
            row3, 2, "RETURN SPEED", "0 km/h"
        )

        self.avgB_panel = self._panel(
            row3, 3, "PLAYER B AVG SPD / DIST", "0 km/h\n0.00 m"
        )
        
        # ==================================================
        # COLORS: Make AVG panels (title + value) ORANGE
        # ==================================================
        ORANGE = "#FF7A00"







        for p in (self.game_avg_panel, self.avgA_panel, self.avgB_panel):
            try:
                p["title"].config(fg=ORANGE)
                p["value"].config(fg=ORANGE)
            except Exception:
                pass



        # ==================================================
        # BUTTON BAR  (Player Names + Buttons)
        # ==================================================
        bottom_bar = tk.Frame(self, bg=self.bg)
        bottom_bar.grid(row=5, column=0, sticky="ew", padx=10, pady=(0, 10))

        SIDE_W = 280  # δοκίμασε 260 / 280 / 300

        bottom_bar.grid_columnconfigure(0, weight=0, minsize=SIDE_W)  # left name (locked)
        bottom_bar.grid_columnconfigure(1, weight=1)                  # buttons (take the rest)
        bottom_bar.grid_columnconfigure(2, weight=0, minsize=SIDE_W)  # right name (locked)

        # ---------- helpers ----------
        def _caps_entry(entry: tk.Entry, var: tk.StringVar):
            """Force uppercase while typing (keeps cursor)."""
            def on_key(_evt=None):
                s = var.get()
                up = s.upper()
                if s != up:
                    pos = entry.index(tk.INSERT)
                    var.set(up)
                    try:
                        entry.icursor(pos)
                    except Exception:
                        pass
            entry.bind("<KeyRelease>", on_key)

        def _tab_to(widget: tk.Widget):
            def handler(event):
                widget.focus_set()
                return "break"
            return handler
        
        def _exit_names(event=None):
            # βγάζει focus από τα entries χωρίς να πάει σε START/κουμπιά
            self.focus_set()
            return "break"

        def _tab_stop(event):
            # Stop tab here (do NOT go back to A1, do NOT start game)
            return "break"

        # ------------------------------
        # PLAYER A NAME PANEL (left) - 2 lines
        # ------------------------------
        a_shadow = tk.Frame(bottom_bar, bg=self.panel_shadow)
        a_shadow.grid(row=0, column=0, sticky="nsew", padx=6, pady=2)
         
        a_shadow.grid_propagate(False)     # <-- να ΜΗΝ μεγαλώνει από τα παιδιά του
        a_shadow.configure(height=56)      # <-- εδώ ρυθμίζεις ύψος (δοκίμασε 62-72)
        
        a_box = tk.Frame(a_shadow, bg=self.panel_bg, highlightthickness=2, highlightbackground=self.panel_border)
        a_box.pack(fill="both", expand=True, padx=1, pady=1)

        tk.Label(
            a_box, text="PLAYER A NAME",
            bg=self.panel_bg, fg=self.highlight,
            font=("Arial", 9, "bold")
        ).pack(pady=(2, 0))

        # A1
        self.playerA_entry1 = tk.Entry(
            a_box,
            textvariable=self.playerA_name_var,
            justify="center",
            bg="#0D2A45",
            fg="white",
            insertbackground="white",
            relief="flat",
            font=("Arial", 7, "bold")
        )
        self.playerA_entry1.pack(fill="x", padx=10, pady=(0, 1))

        # A2
        self.playerA_entry2 = tk.Entry(
            a_box,
            textvariable=self.playerA_name_var2,
            justify="center",
            bg="#0D2A45",
            fg="white",
            insertbackground="white",
            relief="flat",
            font=("Arial", 7, "bold")
        )
        self.playerA_entry2.pack(fill="x", padx=10, pady=(0, 2))

        # caps
        _caps_entry(self.playerA_entry1, self.playerA_name_var)
        _caps_entry(self.playerA_entry2, self.playerA_name_var2)

        # ------------------------------
        # BUTTONS (center)
        # ------------------------------
        buttons = tk.Frame(bottom_bar, bg=self.bg)
        buttons.grid(row=0, column=1, sticky="ew")

        for c in range(6):
            buttons.grid_columnconfigure(c, weight=1)

        self.btn_start    = self._add_button(buttons, 0, "START",    self.on_start)
        self.btn_pause    = self._add_button(buttons, 1, "PAUSE",    self.on_pause)
        self.btn_end      = self._add_button(buttons, 2, "END",      self.on_end)
        self.btn_reset    = self._add_button(buttons, 3, "RESET",    self.on_reset)
        self.btn_save     = self._add_button(buttons, 4, "SAVE",     self.on_save)
        self.btn_settings = self._add_button(buttons, 5, "SETTINGS", self.on_settings)

        # ------------------------------
        # PLAYER B NAME PANEL (right) - 2 lines
        # ------------------------------
        b_shadow = tk.Frame(bottom_bar, bg=self.panel_shadow)
        b_shadow.grid(row=0, column=2, sticky="nsew", padx=6, pady=2)
        
        b_shadow.grid_propagate(False)
        b_shadow.configure(height=56)

        b_box = tk.Frame(b_shadow, bg=self.panel_bg, highlightthickness=2, highlightbackground=self.panel_border)
        b_box.pack(fill="both", expand=True, padx=1, pady=1)

        tk.Label(
            b_box, text="PLAYER B NAME",
            bg=self.panel_bg, fg=self.highlight,
            font=("Arial", 9, "bold")
        ).pack(pady=(2, 0))

        # B1
        self.playerB_entry1 = tk.Entry(
            b_box,
            textvariable=self.playerB_name_var,
            justify="center",
            bg="#0D2A45",
            fg="white",
            insertbackground="white",
            relief="flat",
            font=("Arial", 7, "bold")
        )
        self.playerB_entry1.pack(fill="x", padx=10, pady=(0, 1))

        # B2
        self.playerB_entry2 = tk.Entry(
            b_box,
            textvariable=self.playerB_name_var2,
            justify="center",
            bg="#0D2A45",
            fg="white",
            insertbackground="white",
            relief="flat",
            font=("Arial", 7, "bold")
        )
        self.playerB_entry2.pack(fill="x", padx=10, pady=(0, 2))

        # caps
        _caps_entry(self.playerB_entry1, self.playerB_name_var)
        _caps_entry(self.playerB_entry2, self.playerB_name_var2)
        
        def _exit_names(event=None):
            self.focus_set()     # φεύγει focus από τα Entry
            return "break"       # σταματάει default συμπεριφορά του Enter
        
        self.playerA_entry1.bind("<Return>", _exit_names)
        self.playerA_entry2.bind("<Return>", _exit_names)
        self.playerB_entry1.bind("<Return>", _exit_names)
        self.playerB_entry2.bind("<Return>", _exit_names)

        self.playerA_entry1.bind("<Tab>", _tab_to(self.playerA_entry2))
        self.playerA_entry2.bind("<Tab>", _tab_to(self.playerB_entry1))
        self.playerB_entry1.bind("<Tab>", _tab_to(self.playerB_entry2))

        # ✅ B2: Tab = έξοδος (όχι START / όχι κύκλος)
        self.playerB_entry2.bind("<Tab>", _exit_names)

        
        # ENTER από οποιαδήποτε γραμμή -> έξοδος από τα name panels
        for w in (self.playerA_entry1, self.playerA_entry2, self.playerB_entry1, self.playerB_entry2):
            w.bind("<Return>", _exit_names)
            w.bind("<KP_Enter>", _exit_names)   # numpad enter

        for w in (self.playerA_entry1, self.playerA_entry2, self.playerB_entry1, self.playerB_entry2):
            w.bind("<Escape>", _exit_names)
            
    # --------------------------------------------------
    # PANEL & BUTTON HELPERS
    # --------------------------------------------------
    def _panel(self, parent, col, title, initial):
        # Shadow container (grid-managed)
        shadow = tk.Frame(parent, bg=self.panel_shadow)
        shadow.grid(
            row=0,
            column=col,
            sticky="nsew",
            padx=6,
            pady=2
        )

        # Κάνε το shadow responsive
        shadow.rowconfigure(0, weight=1)
        shadow.columnconfigure(0, weight=1)

        # Main panel frame
        frame = tk.Frame(
            shadow,
            bg=self.panel_bg,
            highlightthickness=2,
            highlightbackground=self.panel_border
        )
        frame.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=1,
            pady=1
        )

        # Εσωτερικό layout
        frame.rowconfigure(0, weight=0)  # title
        frame.rowconfigure(1, weight=1)  # value
        frame.columnconfigure(0, weight=1)

        # Title
        lbl_title = tk.Label(
            frame,
            text=title,
            bg=self.panel_bg,
            fg=self.highlight,
            font=("Arial", 9, "bold"),
            anchor="center"
        )
        lbl_title.grid(
            row=0,
            column=0,
            sticky="ew",
            pady=(2, 0)
        )

        # Value (FULL RESPONSIVE)
        lbl_value = tk.Label(
            frame,
            text=initial,
            bg=self.panel_bg,
            fg=self.text_color,
            font=("Lucida Console", 13, "bold"),
            justify="center",
            anchor="center",
            width=38        # 🔒 ΣΤΑΘΕΡΟ ΠΛΑΤΟΣ → ΤΕΛΟΣ ΤΟ ΚΟΥΝΗΜΑ
        )

        lbl_value.grid(
            row=1,
            column=0,
            sticky="nsew",
            pady=(0, 4),
            padx=4
        )

        return {
            "frame": frame,
            "title": lbl_title,
            "value": lbl_value
        }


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
        wrapper = tk.Frame(
            parent,
            bg=self.bg,
            highlightthickness=2,
            highlightbackground="#00FFB0"
        )
        wrapper.grid(row=0, column=col, padx=10, pady=8, sticky="nsew")

        btn = tk.Button(
            wrapper,
            text=text,
            command=None,        # προσωρινά None
            takefocus=0,         # δεν μπαίνει στο Tab traversal
            **self.button_style
        )
        btn.pack(fill="both", expand=True)

        normal_border = "#00FFB0"
        flash_border  = "#00ff99"

        # στιγμιαίο “πάτημα” χωρίς να μένει ενεργό
        def _flash():
            wrapper.config(highlightbackground=flash_border)
            # προαιρετικό "click" effect
            old_relief = btn.cget("relief")
            btn.config(relief="sunken")
            self.after(120, lambda: (btn.config(relief=old_relief),
                                    wrapper.config(highlightbackground=normal_border)))

        def _run(f=cmd):
            _flash()
            f()

        btn.configure(command=_run)

        # hover glow
        def on_enter(e, w=wrapper):
            w.config(highlightbackground=flash_border)

        def on_leave(e, w=wrapper):
            w.config(highlightbackground=normal_border)

        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)

        return btn
    # --------------------------------------------------
    # BUTTON HANDLERS (FINAL & CLEAN)
    # --------------------------------------------------

    def on_start(self):
        # Αν έχει τελειώσει το match, δεν ξεκινάει ξανά χωρίς RESET
        st = self.game.get_state() if hasattr(self.game, "get_state") else getattr(self.game, "state", None)
        ended_token = getattr(self.game, "ENDED", "ended")

        if st == ended_token:
            self._ended_prompt_reset = True
            self._set_log("PRESS RESET TO START MATCH")
            return

        if getattr(self, "_voice_countdown_active", False):
            self._flash_status("COUNTDOWN ACTIVE", ms=900)
            return

        # ✅ Αν είμαστε paused στο SET: START δεν κάνει τίποτα, δείχνει μόνο hint
        if getattr(self.game, "paused", False):
            self._flash_status("PRESS PAUSE TO RESUME", ms=1400)
            return

        # If we are in break:
        if getattr(self, "in_break", False):

            # If break is paused, START should NOT early-start
            if getattr(self, "break_paused", False):
                self._flash_status("PRESS PAUSE TO RESUME", ms=1400)
                return

            # Single source of truth
            if self._try_early_start(source="start_button"):
                # optional: cancel any pending break status write
                try:
                    if getattr(self, "_break_after_id", None):
                        self.after_cancel(self._break_after_id)
                        self._break_after_id = None
                except Exception:
                    pass
                return

            # allow_early_start is off -> do nothing (keep break as-is)
            return

        # Normal match start -> voice countdown first
        self._start_match_with_voice_countdown()
            
    def _start_match_with_voice_countdown(self):
        if getattr(self, "_voice_countdown_active", False):
            return

        self._voice_countdown_active = True
        self._set_log("VOICE COUNTDOWN")
        self._flash_status("5 4 3 2 1 START", ms=900)

        def _begin_match_on_ui_thread():
            try:
                ok = self.game.start_match()
                if ok:
                    self._ended_prompt_reset = False
                    self._ended_msg = ""
                    self._set_log("MATCH START")
                    self._flash_status("MATCH START", ms=900)

                    try:
                        if hasattr(self, "camera") and self.camera and bool(settings.get("camera_record_on_start", False)):
                            self.camera.start_recording()
                            try:
                                self._start_rec_blink()
                            except Exception:
                                pass
                    except Exception:
                        pass

                    self._arm_update_ui(0)
            finally:
                self._voice_countdown_active = False

        try:
            from voice_announce import speak_countdown_then
            speak_countdown_then(callback=lambda: self.after(0, _begin_match_on_ui_thread))
        except Exception as e:
            try:
                print("VOICE COUNTDOWN ERROR:", e)
            except Exception:
                pass
            self._voice_countdown_active = False
            _begin_match_on_ui_thread()

    def _get_voice_team_label(self):
        def _nm(v, default=""):
            try:
                s = v.get().strip()
                return s if s else default
            except Exception:
                return default

        a1 = _nm(getattr(self, "playerA_name_var", None), "PLAYER A")
        a2 = _nm(getattr(self, "playerA_name_var2", None), "")
        b1 = _nm(getattr(self, "playerB_name_var", None), "PLAYER B")
        b2 = _nm(getattr(self, "playerB_name_var2", None), "")

        parts = [p for p in (a1, a2, b1, b2) if p and p.strip()]
        if not parts:
            return "ΟΜΑΔΑ"
        return " και ".join(parts)
    
    def _build_competition_profile(self, settings_dict=None):
        s = settings_dict or getattr(self.game, "settings", {}) or {}

        fairness_fields = {
            "set_duration_s": int(s.get("set_duration_s", 60)),
            "total_sets": int(s.get("total_sets", 20)),
            "break_time_s": int(s.get("break_time_s", 15)),
            "sets_before_long_break": int(s.get("sets_before_long_break", 5)),
            "long_break_time_s": int(s.get("long_break_time_s", 30)),
            "min_speed_kmh": float(s.get("min_speed_kmh", 70.0)),
            "max_allowed_distance_m": float(s.get("max_allowed_distance_m", 11.0)),
            "no_power_hit_time_s": float(s.get("no_power_hit_time_s", 20.0)),
            "auto_leveling_enabled": bool(s.get("auto_leveling_enabled", True)),
        }

        raw = json.dumps(fairness_fields, sort_keys=True, ensure_ascii=False)
        signature = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

        short_label = (
            f"{fairness_fields['set_duration_s']}s x {fairness_fields['total_sets']} | "
            f"break {fairness_fields['break_time_s']}s | "
            f"long/{fairness_fields['sets_before_long_break']}={fairness_fields['long_break_time_s']}s | "
            f"min {int(fairness_fields['min_speed_kmh'])} | "
            f"dist {fairness_fields['max_allowed_distance_m']}m | "
            f"np {fairness_fields['no_power_hit_time_s']}s | "
            f"AL {'on' if fairness_fields['auto_leveling_enabled'] else 'off'}"
        )

        full_label = (
            f"set {fairness_fields['set_duration_s']}s / "
            f"{fairness_fields['total_sets']} total sets / "
            f"break {fairness_fields['break_time_s']}s / "
            f"long break every {fairness_fields['sets_before_long_break']} sets / "
            f"long break {fairness_fields['long_break_time_s']}s / "
            f"min speed {int(fairness_fields['min_speed_kmh'])} km/h / "
            f"max allowed distance {fairness_fields['max_allowed_distance_m']} m / "
            f"no power hit time {fairness_fields['no_power_hit_time_s']}s / "
            f"auto leveling {'enabled' if fairness_fields['auto_leveling_enabled'] else 'disabled'}"
        )

        return {
            "schema": "SpeedRacket.competition.v1",
            "fairness_fields": fairness_fields,
            "signature": signature,
            "short_label": short_label,
            "full_label": full_label,
        }

    def _get_current_competition_signature(self):
        try:
            profile = self._build_competition_profile()
            return str(profile.get("signature", "")).strip()
        except Exception:
            return ""

    def _extract_competition_signature(self, data):
        try:
            cp = data.get("competition_profile", {}) if isinstance(data, dict) else {}
            sig = cp.get("signature")
            return str(sig).strip() if sig else ""
        except Exception:
            return ""

    def _iter_saved_match_rows(self):
        matches_dir = os.path.join(BASE, "matches")
        if not os.path.isdir(matches_dir):
            return []

        current_signature = self._get_current_competition_signature()
        rows = []

        for fn in os.listdir(matches_dir):
            if not fn.lower().endswith(".json"):
                continue
            if fn.endswith("_hits.json"):
                continue
            if not fn.startswith("match_"):
                continue

            path = os.path.join(matches_dir, fn)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue

            saved_signature = self._extract_competition_signature(data)

            # fair ranking: μόνο ίδια competition signature
            if not saved_signature or saved_signature != current_signature:
                continue

            score = self._extract_total_score(data)
            if score is None:
                continue

            rows.append({
                "score": int(score),
                "players": self._extract_players_label(data),
                "file": fn,
                "competition_signature": saved_signature,
            })

        rows.sort(key=lambda r: r["score"], reverse=True)
        return rows

    def _get_current_ranking_info(self):
        try:
            current_score = self._extract_total_score(
                self.game.export_match_dict(include_settings=True, include_last_hits=False)
            )
        except Exception:
            current_score = None

        if current_score is None:
            try:
                current_score = int(round(float(self.game.get_adjusted_totals()[0])))
            except Exception:
                current_score = 0

        current_players = self._get_voice_team_label()

        current_signature = self._get_current_competition_signature()

        rows = list(self._iter_saved_match_rows())
        rows.append({
            "score": current_score,
            "players": current_players,
            "file": "<current_match>",
            "competition_signature": current_signature,
        })
        rows.sort(key=lambda r: r["score"], reverse=True)

        position = 1
        for i, row in enumerate(rows, start=1):
            if row.get("file") == "<current_match>":
                position = i
                break

        return {
            "position": position,
            "total": len(rows),
            "is_leader": position == 1,
            "team_label": current_players,
            "score": int(current_score),
        }

    def _announce_match_ranking_async(self):
        try:
            from voice_announce import build_ranking_announcement, speak_async

            info = self._get_current_ranking_info()
            msg = build_ranking_announcement(
                team_label=info.get("team_label"),
                position=info.get("position", 0),
                is_leader=bool(info.get("is_leader", False)),
            )

            print("VOICE RANKING MSG:", msg)
            speak_async(msg)

        except Exception as e:
            print("VOICE RANKING ERROR:", e)


    def on_pause(self):
        # ✅ Αν είμαστε σε break: παγώνει/ξεπαγώνει ΜΟΝΟ το break
        if self.in_break:
            self.break_paused = not self.break_paused
            self._flash_status("BREAK PAUSED" if self.break_paused else "BREAK RESUMED", ms=1400)
            return

        # ✅ Κανονικό pause μόνο όταν τρέχει set
        result = self.game.toggle_pause()
        if result is True:
            self._set_log("MATCH PAUSED")
        elif result is False:
            self._set_log("MATCH RESUMED")
            
    def _schedule_auto_save_on_end(self):
        """Auto-save once when match ends (manual END or auto end)."""
        try:
            s = getattr(self.game, "settings", {}) or {}
            if not bool(s.get("auto_save_on_end", False)):
                return

            # already scheduled/executed for this match
            if getattr(self, "_auto_saved_on_end", False):
                return

            self._auto_saved_on_end = True

            # cancel any previous scheduled job (extra safety)
            job = getattr(self, "_auto_save_job", None)
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass

            self._auto_save_job = self.after(
                300,
                lambda: self.on_save(source="AUTO_SAVE_ON_END")
            )
        except Exception:
            pass


    def on_end(self):
        # Αν είμαστε σε break -> κόψ’το
        if self.in_break:
            self.in_break = False
            self.break_paused = False
            self.break_visible = False
            self.break_remaining = 0
            self._show_break_panel(False)
            try:
                self.break_time_panel["value"].config(text="--:--")
            except Exception:
                pass

        # Stop match
        ended_now = False
        try:
            ended_now = bool(self.game.end_match())
        except Exception:
            ended_now = False
            self._schedule_auto_level_totals_after_end(1500)

        if ended_now:
            self._ended_msg = "MATCH ENDED"
            self._ended_prompt_reset = False
            self._flash_status("MATCH ENDED", ms=1400)

            # ✅ παίξε τον ήχο ΜΟΝΟ την 1η φορά που όντως τελειώνει τώρα
            try:
                self.game.audio.play_event("match_end")
            except Exception:
                pass

            try:
                self._announce_match_ranking_async()
            except Exception as e:
                print("VOICE RANKING ERROR:", e)
        else:
            # ήταν ήδη ended -> ΜΗΝ ξαναπαίζεις κορνά
            self._flash_status("MATCH ALREADY ENDED", ms=900)

        # ✅ stop UI loop (prevents leftover scheduling / lag)
        try:
            self._stop_update_ui()
        except Exception:
            pass
        
        self._schedule_auto_save_on_end()

        
        # --- CAMERA: stop recording on END ---
        try:
            if hasattr(self, "camera") and self.camera:
                self.camera.stop_recording()
                try:
                    self._stop_rec_blink()
                except Exception:
                    pass
        except Exception:
            pass

        # Optional: refresh one last time to show final state
        try:
            self._arm_update_ui(0)
        except Exception:
            pass
        
        self._auto_level_applied = False
        
        # --- AUTO LEVEL DELAY (TOTAL PANELS ONLY) ---
        try:
            if self.game._auto_level_enabled():
                self.after(1500, self._apply_auto_level_totals)
        except Exception:
            pass
        
    def _schedule_auto_level_totals_after_end(self, delay_ms=1500):
        """Μετά το MATCH END: κράτα RAW για λίγο, μετά γύρνα το Game Total σε adjusted."""
        try:
            if getattr(self, "_auto_level_after_id", None):
                self.after_cancel(self._auto_level_after_id)
        except Exception:
            pass

        self._auto_level_applied = False

        try:
            if hasattr(self, "game") and self.game and self.game._auto_level_enabled():
                self._auto_level_after_id = self.after(delay_ms, self._apply_auto_level_totals_now)
        except Exception:
            pass


    def _apply_auto_level_totals_now(self):
        """
        Apply auto-level to TOTAL panel AFTER match end
        and set persistent MATCH ENDED status with correction.
        """
        try:
            raw_total = self.game.get_total_score()
            raw_hits  = self.game.get_total_valid_hits()

            adj_total, adj_hits = self.game.get_adjusted_totals()

            penalty = int(round(raw_total - adj_total))
            hits_removed = int(round(raw_hits - adj_hits))

            # --- UPDATE TOTAL PANEL (adjusted) ---
            if hasattr(self, "game_total_panel"):
                self.game_total_panel["value"].config(
                    text=f"{int(round(adj_total))}  /  {int(round(adj_hits))}"
                )

            # mark applied
            self._auto_level_applied = True

            # --- BUILD PERSISTENT STATUS MESSAGE ---
            if hits_removed > 0 or penalty > 0:
                msg = f"MATCH ENDED  |  -{hits_removed}H  -{penalty}P"
            else:
                msg = "MATCH ENDED"

            # ✅ STORE persistent ended message
            self._ended_msg = msg

            # ✅ FORCE STATUS LINE NOW
            try:
                if hasattr(self, "system_log_label"):
                    self.system_log_label.config(text=self._ended_msg)
            except Exception:
                pass
            try:
                self.after(150, self._announce_match_ranking_async)
            except Exception:
                pass
            

        except Exception as e:
            print("AUTO LEVEL UI ERROR:", e)





    def on_reset(self):
        self._last_event_msg = ""
        self._break_msg = ""
        self.in_break = False
        self.break_remaining = 0
        self._auto_saved_on_end = False
        try:
            if getattr(self, "_auto_save_job", None):
                self.after_cancel(self._auto_save_job)
        except Exception:
            pass
        self._auto_save_job = None

        self._set_log("PRESS START TO BEGIN")
        
        # 1) Reset όλων των δεδομένων στο GameManager
        self.game.reset_all()

        # 2) UI-only flags
        self.in_break = False
        self.break_paused = False
        self.break_visible = False
        self.break_remaining = 0
        self._show_break_panel(False)
        self.break_time_panel["value"].config(text="--:--")
        self._ended_prompt_reset = False
        self._ended_msg = ""

        # 3) Καθάρισμα STATUS HIT (αν υπάρχει)
        if hasattr(self, "hit_log_label"):
            self.hit_log_label.config(text="")


        # 4) Καθάρισμα last hits labels (αν υπάρχουν)
        if hasattr(self, "last_A_labels"):
            for lbl in self.last_A_labels:
                lbl.config(text="")
        if hasattr(self, "last_B_labels"):
            for lbl in self.last_B_labels:
                lbl.config(text="")

        # 5) (ΠΡΟΑΙΡΕΤΙΚΟ) άμεσο “οπτικό” μηδέν στα βασικά panels
        if hasattr(self, "speed_value_number"):
            self.speed_value_number.config(text="0")
        if hasattr(self, "distance_panel"):
            self.distance_panel["value"].config(text=" 0.00 m")
        if hasattr(self, "hit_panel"):
            self.hit_panel["value"].config(text="0")
        if hasattr(self, "set_time_panel"):
            self.set_time_panel["value"].config(text="00:00")
            
        # --- CAMERA: stop recording on RESET ---
        try:
            if hasattr(self, "camera") and self.camera:
                self.camera.stop_recording()
                try:
                    self._stop_rec_blink()
                except Exception:
                    pass
        except Exception:
            pass

        # ❌ ΜΗΝ καλείς self.update_ui() εδώ
        # Το update_ui ήδη τρέχει μόνο του από το after loop.





    def on_save(self, source="SAVE_BUTTON"):
        # Ensure matches folder
        matches_dir = os.path.join(BASE, "matches")
        try:
            os.makedirs(matches_dir, exist_ok=True)
        except Exception:
            matches_dir = BASE  # fallback

        # Timestamped filename (readable)
        dt = datetime.now().astimezone()
        stamp = dt.strftime("%Y-%m-%d_%H-%M-%S")
        fname = f"match_{stamp}.json"
        path = os.path.join(matches_dir, fname)

        # Build payload from GameManager (single source of truth)
        data = self.game.export_match_dict(include_settings=True, include_last_hits=False)
        data["schema"] = "speedracket.match.v1.2"
        # --- FORCE AUTO-LEVEL TOTALS INTO JSON ---
        try:
            raw_total = self.game.get_total_score()
            raw_hits  = self.game.get_total_valid_hits()

            adj_total, adj_hits = self.game.get_adjusted_totals()

            penalty = raw_total - adj_total

            # extra hits removed
            hitsA = self.game._valid_hits.get("A", 0)
            hitsB = self.game._valid_hits.get("B", 0)
            extra_hits_removed = abs(hitsA - hitsB)

            # avg hit value
            if getattr(self.game, "_global_valid_hits", 0) > 0:
                avg_hit_value = raw_total / self.game._global_valid_hits
            else:
                avg_hit_value = 0.0

            data.setdefault("total", {})
            data["total"]["raw_total"] = float(raw_total)
            data["total"]["raw_hits"] = int(raw_hits)
            data["total"]["adjusted_total"] = float(adj_total)
            data["total"]["adjusted_hits"] = int(adj_hits)
            data["total"]["penalty"] = float(penalty)
            data["total"]["extra_hits_removed"] = int(extra_hits_removed)
            data["total"]["avg_hit_value"] = float(avg_hit_value)
            data["total"]["auto_leveling_enabled"] = bool(self.game._auto_level_enabled())

        except Exception as e:
            print("AUTO LEVEL SAVE ERROR:", e)
        # --- 6A: PRO identity ---
        data["match_id"] = str(uuid.uuid4())
        data["app"] = {
            "name": "SpeedRacket Pro",
            "version": "1.0.0"
        }

        # --- 6B: PRO timestamps (timezone-aware) ---
        try:
            data["saved_at_iso"] = dt.isoformat(timespec="seconds")
            data["saved_at_epoch"] = int(dt.timestamp())
        except Exception:
            pass

        # Add player names from UI (no UI change, just extra metadata)
        def _nm(v, default):
            try:
                s = v.get().strip()
                return s if s else default
            except Exception:
                return default

        nameA = _nm(getattr(self, "playerA_name_var", None), "PLAYER A")
        nameB = _nm(getattr(self, "playerB_name_var", None), "PLAYER B")
        data.setdefault("players", {}).setdefault("A", {})["name"] = nameA
        data.setdefault("players", {}).setdefault("B", {})["name"] = nameB
        # save 2nd line names too (for 4-player co-op)
        nameA2 = _nm(getattr(self, "playerA_name_var2", None), "")
        nameB2 = _nm(getattr(self, "playerB_name_var2", None), "")

        data["players"]["A"]["name2"] = nameA2
        data["players"]["B"]["name2"] = nameB2
        
        # --- A: file + session metadata ---
        data["file"] = {
            "filename": fname,
            "dir": os.path.abspath(matches_dir),
            "path": os.path.abspath(path),
        }

        data["session"] = {
            "run_id": getattr(self, "run_id", None),
            "source": str(source or "SAVE_BUTTON"),
        }
        
        # --- B: environment / mode ---
        try:
            s = getattr(self.game, "settings", {}) or {}
            mode = "mock" if bool(s.get("mock_mode", False)) else "radar"

            data["environment"] = {
                "mode": mode,
                "radar": {
                    "com_port": s.get("radar_com_port"),
                    "baud": s.get("radar_baud"),
                },
                "os": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "version": platform.version(),
                },
                "machine": {
                    "node": platform.node(),
                },
                "python": {
                    "version": platform.python_version(),
                },
            }
        except Exception:
            pass
        
        try:
            if hasattr(self, "camera") and self.camera:
                vi = self.camera.get_video_info()
                data["video"] = {
                    "enabled": bool(vi.enabled),
                    "recording": bool(vi.recording),
                    "file": vi.file,
                    "start_epoch": vi.start_epoch,
                    "fps": vi.fps,
                    "resolution": list(vi.resolution) if vi.resolution else None,
                    "device_index": vi.device_index,
                }
        except Exception:
            pass
        
        # --- TOURNAMENT / LEADERBOARD (CO-OP roster + score) ---
        nameA1 = nameA
        nameA2 = _nm(getattr(self, "playerA_name_var2", None), "")
        nameB1 = nameB
        nameB2 = _nm(getattr(self, "playerB_name_var2", None), "")

        roster = [n for n in [nameA1, nameA2, nameB1, nameB2] if n and n.strip()]

        def _label(parts):
            parts = [p.strip() for p in parts if p and p.strip()]
            return " / ".join(parts)

        label_left  = _label([nameA1, nameA2])
        label_right = _label([nameB1, nameB2])

        if label_left and label_right:
            roster_label = f"{label_left} + {label_right}"
        else:
            roster_label = label_left or label_right or "TEAM"

        # score used for ranking: TOTAL (adjusted_total already exists in your JSON)
        try:
            leaderboard_score = float(data.get("total", {}).get("adjusted_total", 0.0))
        except Exception:
            leaderboard_score = 0.0

        data["leaderboard"] = {
            "roster": roster,
            "roster_label": roster_label,
            "score_total": leaderboard_score
        }
        
        try:
            data["competition_profile"] = self._build_competition_profile()
        except Exception as e:
            print("COMPETITION PROFILE SAVE ERROR:", e)
        
        # --- ATTACHMENT: save ALL hits (excluding TOP10) in a separate file ---
        hits_path = None  # <-- add this (so it's always defined)       
        try:
            hits_payload = self.game.export_hits_attachment(exclude_top_hits=True)
            
            # ✅ ROUND ALL FLOATS in hits (2 decimals)
            hits_payload = round_floats(hits_payload, ndigits=2)

            hits_fname = f"match_{stamp}_hits.json"
            hits_path = os.path.join(matches_dir, hits_fname)
            
            # ✅ ROUND ALL FLOATS (2 decimals) BEFORE SAVE
            data = round_floats(data, ndigits=2)

            with open(hits_path, "w", encoding="utf-8") as hf:
                json.dump(hits_payload, hf, indent=2, ensure_ascii=False)

            data.setdefault("attachments", {})
            data["attachments"]["valid_hits"] = {
                "filename": hits_fname,
                "path": os.path.abspath(hits_path),
                "count": int(hits_payload.get("count", 0)),
                "note": "VALID hits only (excluding TOP10 if enabled)."
            }
        except Exception:
            pass

        # Write JSON (FIRST WRITE always)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            self._flash_status("MATCH SAVED", ms=1200)
        except Exception as e:
            self._set_log(f"SAVE ERROR: {e}")
            return

        # ✅ AUTO ZIP + AUDIT (PRO)  (SECOND WRITE only when auto_zip_on_save=True)
        try:
            s = getattr(self.game, "settings", {}) or {}
            auto_zip = bool(s.get("auto_zip_on_save", False))
            require_video = bool(s.get("auto_zip_requires_video", True))

            if auto_zip:
                zip_audit = {
                    "created": False,
                    "requires_video": require_video,
                    "path": None,
                    "created_at_iso": None,
                    "size_bytes": None,
                    "checksum_sha256": None,
                }

                match_path = os.path.abspath(path)

                # --------- find video (best effort) ---------
                video_path = None
                try:
                    v = data.get("video") or {}
                    if isinstance(v, dict):
                        vf = v.get("file")
                        if vf:
                            for p in (vf, os.path.join(BASE, vf), os.path.join(matches_dir, vf)):
                                if p and os.path.exists(p):
                                    video_path = p
                                    break
                except Exception:
                    pass

                if not video_path:
                    try:
                        if hasattr(self, "camera") and self.camera:
                            vi = self.camera.get_video_info()
                            if getattr(vi, "file", None) and os.path.exists(vi.file):
                                video_path = vi.file
                    except Exception:
                        pass

                # --------- require video rule ---------
                if require_video and not video_path:
                    zip_audit["reason"] = "requires_video"
                else:
                    # hits sidecar (optional)  ✅ DO NOT clobber outer hits_path
                    hits_sidecar_path = None
                    try:
                        att = (data.get("attachments") or {}).get("valid_hits") or {}
                        if isinstance(att, dict):
                            p = att.get("path")
                            fn = att.get("filename")
                            if p and os.path.exists(p):
                                hits_sidecar_path = p
                            elif fn:
                                p2 = os.path.join(matches_dir, fn)
                                if os.path.exists(p2):
                                    hits_sidecar_path = p2
                    except Exception:
                        pass

                    base_name = os.path.splitext(os.path.basename(match_path))[0]
                    zip_name = f"SpeedRacket_{base_name}.zip"
                    zip_path = os.path.join(matches_dir, zip_name)

                    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                        z.write(match_path, arcname="match.json")
                        if hits_sidecar_path and os.path.exists(hits_sidecar_path):
                            z.write(hits_sidecar_path, arcname="hits.json")
                        if video_path and os.path.exists(video_path):
                            ext = os.path.splitext(video_path)[1].lower() or ".mp4"
                            z.write(video_path, arcname=f"video{ext}")
                            
                        # --- build manifest.json inside the ZIP ---
                        def _sha256_file(p):
                            h = hashlib.sha256()
                            with open(p, "rb") as rf:
                                for chunk in iter(lambda: rf.read(1024 * 1024), b""):
                                    h.update(chunk)
                            return h.hexdigest()

                        manifest = {
                            "schema": "speedracket.export.v1",
                            "created_at_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
                            "files": []
                        }

                        # match.json
                        try:
                            manifest["files"].append({
                                "name": "match.json",
                                "size_bytes": int(os.path.getsize(match_path)),
                                "sha256": _sha256_file(match_path)
                            })
                        except Exception:
                            pass

                        # hits.json (optional)
                        if hits_path and os.path.exists(hits_path):
                            try:
                                manifest["files"].append({
                                    "name": "hits.json",
                                    "size_bytes": int(os.path.getsize(hits_path)),
                                    "sha256": _sha256_file(hits_path)
                                })
                            except Exception:
                                pass

                        # video (optional)
                        if video_path and os.path.exists(video_path):
                            try:
                                ext = os.path.splitext(video_path)[1].lower() or ".mp4"
                                arc = f"video{ext}"
                                manifest["files"].append({
                                    "name": arc,
                                    "size_bytes": int(os.path.getsize(video_path)),
                                    "sha256": _sha256_file(video_path)
                                })
                            except Exception:
                                pass

                        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

                    zip_audit.update({
                        "created": True,
                        "path": os.path.abspath(zip_path),
                        "created_at_iso": datetime.now().astimezone().isoformat(timespec="seconds")
                    })
                    
                    abs_zip = zip_audit["path"]

                    # size in bytes
                    try:
                        zip_audit["size_bytes"] = int(os.path.getsize(abs_zip))
                    except Exception:
                        zip_audit["size_bytes"] = None

                    # sha256 checksum (A-level integrity)
                    try:
                        h = hashlib.sha256()
                        with open(abs_zip, "rb") as rf:
                            for chunk in iter(lambda: rf.read(1024 * 1024), b""):
                                h.update(chunk)
                        zip_audit["checksum_sha256"] = h.hexdigest()
                    except Exception:
                        zip_audit["checksum_sha256"] = None

                # ---- write audit fields into data ----
                data["zip"] = zip_audit
                if zip_audit.get("created"):
                    data.setdefault("file", {})["zip_path"] = zip_audit["path"]

                # 🔁 SECOND WRITE (only if auto_zip_on_save=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)

                if zip_audit.get("created"):
                    self._flash_status("MATCH SAVED + ZIP READY", ms=1400)

        except Exception as e:
            try:
                print("PRO Auto ZIP error:", e)
            except Exception:
                pass
            
        # ✅ AUTO EXPORT XLSX (every SAVE)  (NO PDF)
        try:
            from report_export import export_xlsx
            xlsx_path = export_xlsx(path, hits_path)
            print("XLSX READY:", xlsx_path)
            self._flash_status("XLSX READY", ms=1200)
        except Exception as e:
            print("XLSX export error:", e)
            
        # --- AUTO TOURNAMENT REPORT ---
        try:
            from tournament_export import export_tournament_report

            tour_path = os.path.join(matches_dir, "tournament_report.xlsx")
            export_tournament_report(matches_dir, tour_path)

            print("TOURNAMENT REPORT READY:", tour_path)
        except Exception as e:
            print("Tournament report error:", e)

        # play save sound (last)
        try:
            self.game.audio.play_event("save")
        except Exception:
            pass
            
    def on_leaderboard(self):
        import traceback
        try:
            self._open_leaderboard_window()
        except Exception:
            traceback.print_exc()

            
    def _open_leaderboard_window(self):
        # Αν είναι ήδη ανοιχτό, απλά φέρ’το μπροστά
        if hasattr(self, "_lb_win") and self._lb_win is not None:
            try:
                if self._lb_win.winfo_exists():
                    self._lb_win.lift()
                    self._lb_win.focus_force()
                    return
            except Exception:
                pass

        win = tk.Toplevel(self)
        self._lb_win = win
        win.title("TOP 10")
        win.configure(bg=self.bg)
        win.resizable(False, False)
        win.transient(self)

        # Μέγεθος παραθύρου
        w, h = 560, 420
        try:
            sx = self.winfo_rootx()
            sy = self.winfo_rooty()
            win.geometry(f"{w}x{h}+{sx+60}+{sy+60}")
        except Exception:
            win.geometry(f"{w}x{h}")

        header_row = tk.Frame(win, bg=self.bg)
        header_row.pack(pady=(12, 8))

        header_row.grid_columnconfigure(0, weight=0)
        header_row.grid_columnconfigure(1, weight=1)

        trophy = tk.Label(
            header_row,
            text="🏆",
            bg=self.bg,
            fg="#FFD700",
            font=("Arial", 18, "bold")
        )
        trophy.pack(side="left", pady=(0, 2))

        title = tk.Label(
            header_row,
            text="TOP 10 (TOTAL SCORE)",
            bg=self.bg,
            fg="#FFD700",
            font=("Arial", 16, "bold")
        )
        title.pack(side="left", padx=(10, 0), pady=(2, 0))


                
        # Box
        box = tk.Frame(win, bg=self.bg, highlightthickness=2, highlightbackground="#00FFB0")
        box.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        # Text + scrollbar
        scr = tk.Scrollbar(box)
        scr.pack(side="right", fill="y")

        txt = tk.Text(
            box,
            bg=self.bg,
            fg="white",
            insertbackground="white",
            relief="flat",
            highlightthickness=0,
            font=("Lucida Console", 11, "bold"),
            wrap="none",
            yscrollcommand=scr.set
        )
        txt.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        scr.config(command=txt.yview)

        import traceback
        try:
            rows = self._load_top10_from_matches(limit=10)
            print("[LB] rows_len =", len(rows))
        except Exception:
            traceback.print_exc()
            rows = []
        

        # Γράψιμο περιεχομένου
        txt.insert("end", " #   SCORE    PLAYERS\n")
        txt.insert("end", "------------------------------\n")

        if not rows:
            txt.insert("end", " (No saved matches found in /matches)\n")
        else:
            for i, r in enumerate(rows, start=1):
                # π.χ. " 1.  3459   NIKOS / GIANNIS"
                txt.insert("end", f"{i:2d}.  {r['score']:6d}   {r['players']}\n")

        txt.config(state="disabled")


    def _load_top10_from_matches(self, limit=10):
        """Read matches/*.json and return top-N by total.adjusted_total."""
        matches_dir = os.path.join(BASE, "matches")

        # DEBUG (always)
        print("[LB] matches_dir =", matches_dir)
        try:
            print("[LB] exists?", os.path.isdir(matches_dir))
            if os.path.isdir(matches_dir):
                print("[LB] json files =", [f for f in os.listdir(matches_dir) if f.lower().endswith(".json")])
        except Exception as e:
            print("[LB] debug error:", e)

        if not os.path.isdir(matches_dir):
            return []

        rows = []
        for fn in os.listdir(matches_dir):
            if not fn.lower().endswith(".json"):
                continue
            # accept any .json

            path = os.path.join(matches_dir, fn)

            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue

            score = self._extract_total_score(data)
            if score is None:
                continue

            players = self._extract_players_label(data)

            rows.append({
                "score": score,
                "players": players,
                "file": fn
            })

        rows.sort(key=lambda r: r["score"], reverse=True)
        return rows[:int(limit)]


    def _extract_total_score(self, data):
        """Returns int score (rounded) or None."""
        try:
            if not isinstance(data, dict):
                return None

            # Προτιμάμε το leaderboard.score_total (αν υπάρχει), αλλιώς total.adjusted_total
            lb = data.get("leaderboard", {})
            if isinstance(lb, dict) and lb.get("score_total") is not None:
                val = lb.get("score_total")
            else:
                val = data.get("total", {}).get("adjusted_total", None)

            if val is None:
                return None
            return int(round(float(val)))
        except Exception:
            return None


    def _extract_players_label(self, data):
        try:
            lb = data.get("leaderboard", {}) if isinstance(data, dict) else {}
            roster = lb.get("roster", [])
            if not isinstance(roster, list):
                roster = []

            def short_name(full: str) -> str:
                full = (full or "").strip()
                if not full:
                    return ""
                parts = full.split()
                surname = parts[0]
                first = parts[1] if len(parts) > 1 else ""
                # κόψε επίθετο για να χωράει ΠΑΝΤΑ (π.χ. 10 chars)
                if len(surname) > 10:
                    surname = surname[:10] + "…"
                ini = (first[:1] + ".") if first else ""
                return f"{surname} {ini}".strip()

            roster = [r for r in roster if isinstance(r, str) and r.strip()]

            if len(roster) >= 4:
                a1 = short_name(roster[0])
                b1 = short_name(roster[2])  # δείχνουμε A1 και B1
                return f"{a1} / {b1} +2"
            elif len(roster) == 2:
                a = short_name(roster[0])
                b = short_name(roster[1])
                return f"{a} / {b}"
            elif len(roster) == 1:
                return short_name(roster[0]) or "TEAM"
            return "TEAM"

        except Exception:
            return "TEAM"



    def on_settings(self):
        self._open_settings_dialog()

    def _open_settings_dialog(self):
        # μην ανοίγει δεύτερο παράθυρο αν υπάρχει ήδη
        if hasattr(self, "_settings_win") and self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.lift()
            return

        win = tk.Toplevel(self)
        self._settings_win = win
        win.title("SETTINGS")
        win.configure(bg=self.bg)
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()  # modal
        
        # --- dialog size (fit screen) ---
        win.update_idletasks()
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        win.geometry(f"{min(560, sw-80)}x{min(720, sh-120)}")

        pad = 12

        # --- scrollable area ---
        outer = tk.Frame(win, bg=self.bg)
        outer.grid(row=0, column=0, sticky="nsew", padx=pad, pady=(pad, 6))

        win.grid_rowconfigure(0, weight=1)   # scroll area expands
        win.grid_rowconfigure(1, weight=0)   # buttons fixed
        win.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(outer, bg=self.bg, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        outer.grid_rowconfigure(0, weight=1)
        outer.grid_columnconfigure(0, weight=1)

        vsb = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        vsb.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=vsb.set)

        container = tk.Frame(canvas, bg=self.bg)
        container_id = canvas.create_window((0, 0), window=container, anchor="nw")

        def _on_container_configure(event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas_configure(event):
            canvas.itemconfigure(container_id, width=event.width)

        container.bind("<Configure>", _on_container_configure)
        canvas.bind("<Configure>", _on_canvas_configure)
        
        # -------------------------------------------
        # Right-click context menu for Entry widgets
        # -------------------------------------------
        def _attach_context_menu(entry: tk.Entry):
            menu = tk.Menu(win, tearoff=0)
            menu.add_command(label="Cut",   command=lambda: entry.event_generate("<<Cut>>"))
            menu.add_command(label="Copy",  command=lambda: entry.event_generate("<<Copy>>"))
            menu.add_command(label="Paste", command=lambda: entry.event_generate("<<Paste>>"))

            def _popup(event):
                try:
                    menu.tk_popup(event.x_root, event.y_root)
                finally:
                    menu.grab_release()

            entry.bind("<Button-3>", _popup)          # δεξί κλικ (Windows)
            entry.bind("<Control-Button-1>", _popup)  # fallback (κάποια touchpads)
            
        def _validate_float(P):
            if P == "":
                return True
            try:
                float(P)
                return True
            except:
                return False

        # mouse wheel scrolling (Windows) - works anywhere inside the dialog
        def _mw(e):
            canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
            return "break"

        win.bind("<MouseWheel>", _mw)     # όταν ο κέρσορας είναι πάνω στο παράθυρο
        canvas.bind("<MouseWheel>", _mw)  # όταν είναι πάνω στο scroll area
                
        # title (inside scroll area)
        tk.Label(
            container,
            text="SETTINGS",
            bg=self.bg,
            fg="#00ff99",
            font=("Arial", 16, "bold"),
            anchor="w"
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        tk.Label(
            container,
            text=f"CURRENT FILE: {os.path.basename(settings_path)}",
            bg=self.bg,
            fg="#7f8792",
            font=("Arial", 10, "normal"),
            anchor="w"
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))



        # ✅ dynamic sections from settings.json
        self._settings_vars = {}

        sections = {
            "MATCH": ["match_mode", "total_sets", "set_duration_s"],
            "BREAKS": ["break_time_s", "sets_before_long_break", "long_break_time_s"],
            "LIMITS": ["min_speed_kmh", "max_allowed_distance_m"],
            "RULES": ["no_exchange_time_s", "no_power_hit_time_s", "auto_leveling_enabled", "auto_save_on_end"],
            "RADAR": ["radar_com_port", "radar_baud", "mock_mode"],
            "CAMERA": ["camera_enabled", "camera_record_on_start", "camera_device_index",
            "camera_width", "camera_height", "camera_fps",
            "camera_preview_mode", "camera_autocrop_black_bars"],
            "OTHER": []
        }


        def pretty_label(k: str) -> str:
            return k.replace("_", " ").upper()

        def infer_type(v):
            if isinstance(v, bool): return bool
            if isinstance(v, int):  return int
            if isinstance(v, float):return float
            return str

        all_keys = list(settings.keys()) if isinstance(settings, dict) else []
        known = set(sum(sections.values(), []))

        for k in all_keys:
            if k not in known:
                sections["OTHER"].append(k)
        sections["OTHER"] = sorted(sections["OTHER"])

        r = 2

        for section_name, keys in sections.items():
            if not keys:
                continue

            tk.Label(
                container,
                text=section_name,
                bg=self.bg,
                fg="#00ff99",
                font=("Arial", 12, "bold"),
                anchor="w"
            ).grid(row=r, column=0, columnspan=2, sticky="w", pady=(10, 4))
            r += 1

            tk.Frame(container, bg="#22262e", height=1).grid(
                row=r, column=0, columnspan=2, sticky="ew", pady=(0, 6)
            )
            r += 1

            for key in keys:
                current = settings.get(key, defaults.get(key))
                typ = infer_type(current)

                tk.Label(
                    container,
                    text=pretty_label(key),
                    bg=self.bg,
                    fg="#cfd3da",
                    font=("Arial", 11, "normal"),
                    anchor="w"
                ).grid(row=r, column=0, sticky="w", pady=4)

                if typ is bool:
                    var = tk.BooleanVar(value=bool(current))
                    self._settings_vars[key] = (var, bool, defaults.get(key, current))
                    cb = tk.Checkbutton(
                        container,
                        variable=var,
                        onvalue=True,
                        offvalue=False,
                        bg=self.bg,
                        fg="#cfd3da",
                        activebackground=self.bg,
                        activeforeground="#cfd3da",
                        selectcolor="#0b0b10",
                        highlightthickness=0,
                        bd=0,
                        cursor="hand2"
                    )
                    cb.grid(row=r, column=1, sticky="w", pady=4)
                    cb.bind("<MouseWheel>", _mw)
                else:
                    # --- SPECIAL: match_mode as dropdown (prevents invalid values) ---
                    if key == "match_mode":
                        cur = ("" if current is None else str(current)).strip().lower()
                        if cur not in ("tournament", "training", "test"):
                            cur = str(defaults.get("match_mode", "training")).strip().lower()

                        var = tk.StringVar(value=cur)
                        self._settings_vars[key] = (var, str, defaults.get("match_mode", "training"))

                        om = tk.OptionMenu(container, var, "tournament", "training", "test")
                        om.config(
                            bg="#0b0b10",
                            fg="#ffffff",
                            activebackground="#22262e",
                            activeforeground="#ffffff",
                            highlightthickness=1,
                            highlightbackground="#22262e",
                            font=("Arial", 11, "normal"),
                        )
                        om["menu"].config(
                            bg="#0b0b10",
                            fg="#ffffff",
                            activebackground="#22262e",
                            activeforeground="#ffffff",
                        )
                        om.grid(row=r, column=1, sticky="e", pady=4)
                    else:
                        var = tk.StringVar(value="" if current is None else str(current))
                        self._settings_vars[key] = (var, typ, defaults.get(key, current))

                        e = tk.Entry(
                            container,
                            textvariable=var,
                            width=18,
                            bg="#0b0b10",
                            fg="#ffffff",
                            insertbackground="#ffffff",
                            relief="flat",
                            highlightthickness=1,
                            highlightbackground="#22262e",
                            highlightcolor="#00ff99",
                            font=("Arial", 12, "normal"),
                        )
                        e.grid(row=r, column=1, sticky="e", pady=4)
                        _attach_context_menu(e)          # ✅ Β2: right-click menu
                        e.bind("<MouseWheel>", _mw)


                r += 1


        # ✅ fixed buttons (NOT in container)
        btns = tk.Frame(win, bg=self.bg)
        btns.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 12))
        btns.grid_columnconfigure(0, weight=1)
        btns.grid_columnconfigure(1, weight=1)
        btns.grid_columnconfigure(2, weight=1)

        def cancel():
            win.destroy()

        def reset_to_defaults():
            for key, (var, typ, default) in self._settings_vars.items():
                if typ is bool:
                    var.set(bool(default))
                else:
                    var.set(str(default))
            # (όχι _set_log εδώ)
            
        # normalize time inputs
        if key in ("set_duration_s", "break_time_s", "long_break_time_s"):
            value = int(parse_time_to_seconds(value, allow_float=False))

        elif key in ("no_exchange_time_s", "no_power_hit_time_s"):
            value = float(parse_time_to_seconds(value, allow_float=True))


        def save():
            self._save_settings_from_dialog()
            win.destroy()

        tk.Button(
            btns,
            text="RESET",
            command=reset_to_defaults,
            bg="#22262e",
            fg="#ffffff",
            activebackground="#2b313b",
            activeforeground="#ffffff",
            relief="flat",
            font=("Arial", 11, "bold"),
            padx=12,
            pady=6
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6))

        tk.Button(
            btns,
            text="CANCEL",
            command=cancel,
            bg="#22262e",
            fg="#ffffff",
            activebackground="#2b313b",
            activeforeground="#ffffff",
            relief="flat",
            font=("Arial", 11, "bold"),
            padx=12,
            pady=6
        ).grid(row=0, column=1, sticky="ew", padx=(6, 6))

        tk.Button(
            btns,
            text="SAVE",
            command=save,
            bg="#00ff99",
            fg="#0b0b10",
            activebackground="#00e68a",
            activeforeground="#0b0b10",
            relief="flat",
            font=("Arial", 11, "bold"),
            padx=12,
            pady=6
        ).grid(row=0, column=2, sticky="ew", padx=(6, 0))
        
        # ✅ FIX SIZE: αφού φτιάχτηκαν ΟΛΑ τα widgets
        win.update_idletasks()
        win.minsize(win.winfo_reqwidth(), win.winfo_reqheight())

        # ESC closes
        win.bind("<Escape>", lambda e: cancel())

        # ENTER = SAVE
        win.bind("<Return>", lambda e: save())
        win.bind("<KP_Enter>", lambda e: save())



    def _save_settings_from_dialog(self):
        global settings
        """Read dialog entries -> validate -> write settings.json -> apply live."""

        new_settings = dict(settings) if isinstance(settings, dict) else {}

        for key, (var, typ, default) in self._settings_vars.items():
            if typ is bool:
                value = bool(var.get())
            else:
                raw = var.get().strip()
                if raw == "":
                    value = default
                elif key in ("set_duration_s", "break_time_s", "long_break_time_s",
                             "no_exchange_time_s", "no_power_hit_time_s"):
                    # IMPORTANT: keep the raw text (e.g. "2m", "90s", "1:30", "800ms")
                    value = raw
                else:
                    try:
                        value = typ(raw)
                    except Exception:
                        value = default


            int_time_keys = ("set_duration_s", "break_time_s", "long_break_time_s")
            float_time_keys = ("no_exchange_time_s", "no_power_hit_time_s")

            if key == "total_sets":
                value = int(value)
                if value < 1:
                    value = 1

            elif key in int_time_keys:
                value = int(parse_time_to_seconds(value, allow_float=False))

            elif key in float_time_keys:
                value = float(parse_time_to_seconds(value, allow_float=True))
                
            if key in ("min_speed_kmh", "max_allowed_distance_m",
                    "no_exchange_time_s", "no_power_hit_time_s"):
                value = float(value)
                if value < 0.1:
                    value = 0.1
            
            # --- match_mode validation (pro) ---
            if key == "match_mode":
                v = str(value).strip().lower()
                allowed = {"tournament", "training", "test"}
                if v not in allowed:
                    v = str(default).strip().lower() if default else "training"
                value = v

            new_settings[key] = value


        # ⚠️ καθαρότητα: αφαίρεσε παλιά keys αν υπάρχουν
        new_settings.pop("prestart_countdown_s", None)
        new_settings.pop("long_break_every", None)
        new_settings.pop("speed_threshold", None)
        new_settings.pop("auto_leveling_penalty_hits", None)

        # write json (robust)
        try:
            abs_settings_path = os.path.abspath(settings_path)
            with open(abs_settings_path, "w", encoding="utf-8") as f:
                json.dump(new_settings, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            # για να το βλέπεις ξεκάθαρα στο System Bar:
            self._set_log(f"SETTINGS SAVED → {abs_settings_path}")

        except Exception as e:
            self._set_log(f"SETTINGS SAVE ERROR: {e}")
            return
        
        # ✅ SAVE sound (only after successful write)
        try:
            self.game.audio.play_event("save")
        except Exception:
            pass

        # apply live
        settings = new_settings
        self._apply_settings_live()
        self._set_log("SETTINGS SAVED")


    def _apply_settings_live(self):
        """Apply what must take effect immediately without restart."""
        # Update GameManager config
        try:
            self.game.settings = settings
            self.game.total_sets = int(settings.get("total_sets", self.game.total_sets))
        except Exception:
            pass
        # --- Apply CAMERA live ---
        try:
            cam_enabled = bool(settings.get("camera_enabled", False))

            if hasattr(self, "camera") and self.camera:
                # αν άλλαξαν device/params, κάνε restart preview
                self.camera.enabled = cam_enabled
                self.camera.device_index = int(settings.get("camera_device_index", 0))
                self.camera.width = int(settings.get("camera_width", 640))
                self.camera.height = int(settings.get("camera_height", 360))
                self.camera.fps = int(settings.get("camera_fps", 30))

                if cam_enabled:
                    self.camera.start_preview()
                else:
                    self.camera.stop_recording()
                    try:
                        self._stop_rec_blink()
                    except Exception:
                        pass
                    self.camera.stop_preview()
        except Exception:
            pass


    def _set_rec_status(self, is_on: bool):
        if is_on:
            self._set_log("REC ● RECORDING")
        else:
            self._set_log("REC OFF")
            
    def _update_rec_overlay(self, cw: int, ch: int, recording: bool):
        """REC badge bottom-right on the camera canvas."""
        try:
            pad = 12
            x_right = cw - pad
            y_bottom = ch - pad

            # positions
            tx = x_right - 28
            ty = y_bottom - 10

            dx = x_right - 8
            dy = y_bottom - 10
            r = 5

            # create once
            if self._rec_text_id is None:
                self._rec_text_id = self.camera_panel.create_text(
                    tx, ty,
                    text="REC",
                    fill="white",
                    font=("Arial", 11, "bold"),
                    anchor="e"
                )
            else:
                self.camera_panel.coords(self._rec_text_id, tx, ty)

            if self._rec_dot_id is None:
                self._rec_dot_id = self.camera_panel.create_oval(
                    dx - r, dy - r, dx + r, dy + r,
                    fill="red",
                    outline="red"
                )
            else:
                self.camera_panel.coords(self._rec_dot_id, dx - r, dy - r, dx + r, dy + r)

            # show/hide
            state = "normal" if recording else "hidden"
            self.camera_panel.itemconfigure(self._rec_text_id, state=state)
            self.camera_panel.itemconfigure(self._rec_dot_id,  state=state)

        except Exception:
            pass
        
    def _update_camera_hud(self, cw: int, ch: int):
        """Draw HUD overlays on top of the camera feed (no titles, numbers only)."""
        try:
            pad = 10
            font_small = ("Lucida Console", 8, "normal")

            # 1) STATUS HIT (exactly as UI shows)
            try:
                status_txt = self.hit_log_label.cget("text") if hasattr(self, "hit_log_label") else ""
            except Exception:
                status_txt = ""

            # 2) GAME TOTAL numbers (already formatted in panel value)
            try:
                total_txt = self.game_total_panel["value"].cget("text") if hasattr(self, "game_total_panel") else ""
            except Exception:
                total_txt = ""

            # 3) GAME AVG SPD only (first line only)
            try:
                avg_raw = self.game_avg_panel["value"].cget("text") if hasattr(self, "game_avg_panel") else ""
                avg_txt = avg_raw.splitlines()[0] if avg_raw else ""
            except Exception:
                avg_txt = ""

            # 4) SET line + TOTAL SET DURATION number only
            try:
                set_raw = self.set_progress_panel["value"].cget("text") if hasattr(self, "set_progress_panel") else ""
                set_line = set_raw.splitlines()[0] if set_raw else ""   # "Set 1 of 10"
            except Exception:
                set_line = ""

            try:
                dur_txt = self.total_set_time_panel["value"].cget("text") if hasattr(self, "total_set_time_panel") else ""
            except Exception:
                dur_txt = ""

            if set_line and dur_txt:
                set_txt = f"{set_line} / {dur_txt}"
            else:
                set_txt = set_line or dur_txt or ""

            # --- TOP-LEFT: TOTAL ---
            if self._cam_total_id is None:
                self._cam_total_id = self.camera_panel.create_text(
                    pad, pad, text=total_txt, anchor="nw", fill="white", font=font_small
                )
            else:
                self.camera_panel.coords(self._cam_total_id, pad, pad)
                self.camera_panel.itemconfigure(self._cam_total_id, text=total_txt)

            # --- TOP-RIGHT: STATUS HIT ---
            if self._cam_status_id is None:
                self._cam_status_id = self.camera_panel.create_text(
                    cw - pad, pad, text=status_txt, anchor="ne", fill="white", font=font_small
                )
            else:
                self.camera_panel.coords(self._cam_status_id, cw - pad, pad)
                self.camera_panel.itemconfigure(self._cam_status_id, text=status_txt)

            # --- BOTTOM-LEFT: AVG SPD ---
            if self._cam_avg_id is None:
                self._cam_avg_id = self.camera_panel.create_text(
                    pad, ch - pad, text=avg_txt, anchor="sw", fill="white", font=font_small
                )
            else:
                self.camera_panel.coords(self._cam_avg_id, pad, ch - pad)
                self.camera_panel.itemconfigure(self._cam_avg_id, text=avg_txt)

            # --- BOTTOM-CENTER: SET / DURATION ---
            if self._cam_set_id is None:
                self._cam_set_id = self.camera_panel.create_text(
                    cw // 2, ch - pad, text=set_txt, anchor="s", fill="white", font=font_small
                )
            else:
                self.camera_panel.coords(self._cam_set_id, cw // 2, ch - pad)
                self.camera_panel.itemconfigure(self._cam_set_id, text=set_txt)
                
            # ✅ cache for video overlay (camera thread MUST NOT touch Tk widgets)
            self._video_hud_cache = {
                "status": status_txt,
                "total": total_txt,
                "avg": avg_txt,
                "set": set_line,
            }

        except Exception:
            pass

        
    def _start_rec_blink(self):
        # ξεκίνα ΜΟΝΟ αν δεν τρέχει ήδη
        if getattr(self, "_rec_blink_after_id", None) is not None:
            return
        self._rec_blink_on = True
        self._rec_blink_step()

    def _stop_rec_blink(self):
        try:
            if getattr(self, "_rec_blink_after_id", None) is not None:
                self.after_cancel(self._rec_blink_after_id)
        except Exception:
            pass
        self._rec_blink_after_id = None
        self._rec_blink_on = True

    def _rec_blink_step(self):
        try:
            vi = self.camera.get_video_info() if hasattr(self, "camera") and self.camera else None
            is_rec = bool(getattr(vi, "recording", False))
        except Exception:
            is_rec = False

        # αν δεν γράφει -> σταμάτα blinking και κρύψε dot
        if not is_rec:
            self._stop_rec_blink()
            try:
                if self._rec_dot_id is not None:
                    self.camera_panel.itemconfigure(self._rec_dot_id, state="hidden")
            except Exception:
                pass
            return

        # toggle dot
        self._rec_blink_on = not self._rec_blink_on
        try:
            if self._rec_dot_id is not None:
                self.camera_panel.itemconfigure(self._rec_dot_id, state=("normal" if self._rec_blink_on else "hidden"))
        except Exception:
            pass

        # ξανατρέξε
        self._rec_blink_after_id = self.after(500, self._rec_blink_step)





    # --------------------------------------------------
    # LOG / BREAK TIMER
    # --------------------------------------------------
    def _set_log(self, msg):
        """Write to status line (ALWAYS uppercase) and remember last event message."""
        text = str(msg).upper()

        if hasattr(self, "system_log_label"):
            self.system_log_label.config(text=text)

        # ✅ remember last event (but do NOT overwrite while in break or after match ended)
        if not getattr(self, "in_break", False) and \
        getattr(self.game, "state", None) != getattr(self.game, "ENDED", "ended"):
            self._last_event_msg = text
            
    def _flash_status(self, msg: str, ms: int = 1200):
        """Show a temporary status message that must stay visible for a moment."""
        text = str(msg).upper()
        self._status_override_msg = text
        self._status_override_until = time.time() + (ms / 1000.0)

        # show it immediately
        if hasattr(self, "system_log_label"):
            self.system_log_label.config(text=text)


    def _apply_status_contract(self):
        """Default 'contract' + priority for the status line."""
        if not hasattr(self, "system_log_label"):
            return
        
        # 0) Temporary override (keeps messages readable)
        now = time.time()
        if getattr(self, "_status_override_until", 0.0) > now and getattr(self, "_status_override_msg", ""):
            self.system_log_label.config(text=self._status_override_msg)
            return
        
        # 1) ENDED always wins
        st = getattr(self.game, "state", None)
        ended_token = getattr(self.game, "ENDED", "ended")

        if st == ended_token:
            # Default after end: show "MATCH ENDED"
            # Only show "PRESS RESET..." if user presses START without resetting
            if getattr(self, "_ended_prompt_reset", False):
                self.system_log_label.config(text="PRESS RESET TO START MATCH")
            else:
                self.system_log_label.config(text=getattr(self, "_ended_msg", "MATCH ENDED"))
            return
        
        # κράτα προηγούμενο state (μία φορά, σαν member)
        prev = getattr(self, "_prev_game_state", None)

        if st == ended_token and prev != ended_token:
            # μόλις τελείωσε ΤΩΡΑ
            try:
                if hasattr(self, "camera") and self.camera:
                    self.camera.stop_recording()
            except Exception:
                pass

            self._ended_prompt_reset = False
            self._set_log("Match ended")

        self._prev_game_state = st


        # 2) BREAK / LONG BREAK wins
        if getattr(self, "in_break", False) and getattr(self, "break_remaining", 0) > 0:
            msg = getattr(self, "_break_msg", "")
            self.system_log_label.config(text=str(msg).upper() if msg else "BREAK")
            return

        # 3) PAUSED wins
        if hasattr(self.game, "paused") and self.game.paused:
            # ✅ δείξε το τελευταίο event (π.χ. MATCH PAUSED) αντί για "GAME PAUSED"
            msg = getattr(self, "_last_event_msg", "")
            self.system_log_label.config(text=msg if msg else "MATCH PAUSED")
            return

        # 4) Otherwise show last event if we have one
        msg = getattr(self, "_last_event_msg", "")
        if msg:
            self.system_log_label.config(text=str(msg).upper())
            return

        # 5) Default READY
        self.system_log_label.config(text="PRESS START TO BEGIN")


    def _set_hit_log(self, side, speed, distance, score):
        s = int(round(float(speed)))
        d = float(distance)
        sc = int(round(float(score)))

        # Fixed-width formatting so text length stays stable (prevents shifting)
        txt = f"{side}  {s:3d} km/h  {d:5.2f} m  +{sc:4d}"

        self.hit_log_label.config(text=txt)



    def start_break(self, duration: int):
        self.in_break = True
        self.break_paused = False
        self.break_remaining = int(duration)
        self._show_break_panel(True)
        self._last_evt_id = None
        
        # ✅ break start timestamp (used to ignore stale hits from previous set)
        self._break_started_at = time.time()

        # ✅ flush old queued events from previous set
        try:
            while True:
                self.queue_events.get_nowait()
        except Exception:
            pass

        # ✅ mark break start time (used to ignore instant stale hits)
        self._break_started_at = time.time()

        # ✅ flush any queued hits that were produced before break began
        try:
            while True:
                self.queue_events.get_nowait()
        except Exception:
            pass

        # ΜΗΝ γράφεις _set_log εδώ (για να μείνει το "Set ended: ...")
        self._tick_break()
        
    def _tick_break(self):
        if getattr(self, "closing", False):
            return
        if not self.in_break:
            return

        # If break is paused, just keep ticking fast but DO NOT change remaining
        if self.break_paused:
            self.after(250, self._tick_break)
            return

        # Normal break countdown (1 sec)
        self.break_remaining -= 1
        if self.break_remaining < 0:
            self.break_remaining = 0

        bm, bs = self.break_remaining // 60, self.break_remaining % 60
        self.break_time_panel["value"].config(text=f"{bm:02d}:{bs:02d}")

        # Break finished -> start next set
        if self.break_remaining <= 0:
            self.in_break = False
            self.break_paused = False
            self.break_visible = False
            self._show_break_panel(False)

            try:
                self.break_time_panel["value"].config(text="--:--")
            except Exception:
                pass

            # start set NOW
            self.game.start_set()
            self._set_log(f"Set {self.game.current_set} START")

            # hard sync timer display + immediate UI refresh (SAFE)
            try:
                if hasattr(self, "set_time_panel"):
                    self.set_time_panel["value"].config(text="00:00")
            except Exception:
                pass

            # ✅ IMPORTANT: use arm, not direct after(update_ui)
            self._arm_update_ui(0)
            return

        # continue break tick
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

        self.radar_icon.delete("ping")
        neon = "#00ffcc"

        # R2: Glow arc pulse
        steps = 24
        phase = self.radar_ping_phase % steps
        min_r = 13
        max_r = 21
        t = phase / (steps - 1)

        cx, cy = 21, 21
        r = min_r + (max_r - min_r) * t
        x0, y0 = cx - r, cy - r
        x1, y1 = cx + r, cy + r

        width = 4 if self.in_break else 3
        self.radar_icon.create_arc(
            x0, y0, x1, y1,
            start=30, extent=120,
            style="arc",
            outline=neon,
            width=width,
            tags="ping"
        )

        # R1: Beam sweep
        import math
        start_deg = 30
        sweep_deg = 120
        angle_deg = start_deg + sweep_deg * t
        angle_rad = math.radians(angle_deg)
        inner_r = 9
        beam_r = 21

        sx = cx + inner_r * math.cos(angle_rad)
        sy = cy - inner_r * math.sin(angle_rad)
        bx = cx + beam_r * math.cos(angle_rad)
        by = cy - beam_r * math.sin(angle_rad)

        self.radar_icon.create_line(
            sx, sy, bx, by,
            fill=neon,
            width=3 if self.in_break else 2,
            tags="ping"
        )

        self.radar_ping_phase += 1
        interval = 45 if self.in_break else 110
        self.after(interval, self._radar_ping_step)

    # --------------------------------------------------
    # EVENT POLLING
    # --------------------------------------------------
    from queue import Empty

    def poll_events(self):
        if getattr(self, "closing", False):
            return

        try:
            max_events = 50
            processed = 0

            while processed < max_events:
                evt = self.queue_events.get_nowait()
                processed += 1  # ✅ ΠΑΝΤΑ μετράμε το event, αλλιώς μπορεί να κολλήσει

                # -------- BREAK early-start gate (needs hit_ts parsed BEFORE call) --------
                if self.in_break:
                    if (not self.break_paused) and evt and evt[0] == "hit":
                        # Extract timestamp from evt safely (without unpacking full hit yet)
                        _hit_ts = None
                        if len(evt) >= 7:
                            _hit_ts = evt[6]
                        elif len(evt) == 6:
                            x = evt[5]
                            if isinstance(x, (int, float)):
                                _hit_ts = float(x)

                        if self._try_early_start(source="hit", hit_ts=_hit_ts):
                            # Early-start happened -> do NOT continue; process this hit normally now
                            self._clear_break_status()
                        else:
                            # Still in break -> ignore event
                            continue
                    else:
                        # Still in break -> ignore non-hit or paused
                        continue

                if evt[0] == "hit":
                    hit_ts = None

                    # supports:
                    # ("hit", side, speed, distance, flight)
                    # ("hit", side, speed, distance, flight, direction)
                    # ("hit", side, speed, distance, flight, hit_ts)            <-- emulator (we add this)
                    # ("hit", side, speed, distance, flight, direction, hit_ts) <-- future real radar

                    if len(evt) >= 7:
                        _, side, speed, distance, flight, direction, hit_ts = evt[:7]
                    elif len(evt) == 6:
                        _, side, speed, distance, flight, x = evt
                        # x can be direction OR timestamp
                        if isinstance(x, (int, float)):
                            direction = None
                            hit_ts = float(x)
                        else:
                            direction = x
                            hit_ts = None
                    else:
                        _, side, speed, distance, flight = evt
                        direction = None
                        hit_ts = None

                    # ✅ FIX: πάντα αριθμοί
                    try:
                        speed = float(speed)
                        distance = float(distance)
                        flight = float(flight)
                    except Exception:
                        continue

                    # ✅ DEDUPE: include direction too
                    evt_id = (
                        side,
                        round(speed, 1),
                        round(distance, 2),
                        round(flight, 2),
                        str(direction) if direction is not None else None
                    )
                    if evt_id == getattr(self, "_last_evt_id", None):
                        continue
                    self._last_evt_id = evt_id

                    self.game.process_hit(side, speed, distance, flight, direction)

                    # ✅ RETURN SPEED update immediately on LOW hits
                    try:
                        min_speed = float(getattr(self.game, "settings", {}).get("min_speed_kmh", 70.0))
                        margin = float(getattr(self.game, "settings", {}).get("speed_display_margin_kmh", 10.0))
                        near_min = min_speed - margin

                        if speed < near_min:
                            if hasattr(self, "return_speed_panel"):
                                self.return_speed_panel["value"].config(text=f"{int(round(speed))} km/h")
                    except Exception:
                        pass

                    # ✅ STATUS HIT: ONLY last valid hit (newest) from last_balls[0]
                    try:
                        if getattr(self.game, "last_hit_kind", None) == "valid" and len(getattr(self.game, "last_balls", [])) > 0:
                            h = self.game.last_balls[0]  # newest valid hit

                            hid = (
                                h.get("player"),
                                int(round(float(h.get("speed", 0)))),
                                round(float(h.get("distance", 0.0)), 2),
                                int(round(float(h.get("score", 0)))),
                            )

                            if hid != getattr(self, "_last_status_hit_id", None):
                                self._last_status_hit_id = hid
                                self._set_hit_log(
                                    h.get("player"),
                                    float(h.get("speed", 0)),
                                    float(h.get("distance", 0.0)),
                                    float(h.get("score", 0)),
                                )
                    except Exception:
                        pass


        except Empty:
            pass
        except Exception as e:
            print("poll_events error:", e)

        self.after(80, self.poll_events)
        
    def _try_early_start(self, source: str = "hit", hit_ts: float | None = None) -> bool:
        """
        Single source of truth for early start.
        Returns True if it performed BREAK -> SET transition.
        """
        if not getattr(self, "in_break", False):
            return False

        # If break is paused, never early-start
        if getattr(self, "break_paused", False):
            return False
        
        # ✅ ignore "instant" hits right after break starts (stale queue / emulator noise)
        if source == "hit":
            try:
                t0 = float(getattr(self, "_break_started_at", 0.0) or 0.0)
                if t0 > 0 and (time.time() - t0) < 0.30:
                    return False
            except Exception:
                return False

        # Read allow_early_start from GameManager settings (DEFAULT = False)
        try:
            s = getattr(self.game, "settings", {}) or {}
            allow_early = bool(s.get("allow_early_start", False))
        except Exception:
            allow_early = False

        if not allow_early:
            return False

        # ✅ cancel pending "write BREAK after 1250ms"
        try:
            if getattr(self, "_break_after_id", None):
                self.after_cancel(self._break_after_id)
                self._break_after_id = None
        except Exception:
            pass
        
        # ✅ If triggered by HIT, accept only hits that happened AFTER break started
        if source == "hit":
            try:
                bs = float(getattr(self, "_break_started_at", 0.0) or 0.0)
                if bs > 0 and hit_ts is not None and float(hit_ts) < bs:
                    return False  # stale hit from previous set
            except Exception:
                pass

        # --- BREAK -> SET transition (UI + state) ---
        self.in_break = False
        self.break_paused = False
        self.break_visible = False
        self.break_remaining = 0
        self._show_break_panel(False)
        try:
            self.break_time_panel["value"].config(text="--:--")
        except Exception:
            pass

        # Start set (plays set_start sound by default)
        self.game.start_set(play_audio=True)
        
        # Αν υπάρχει pending "γράψε BREAK μετά από λίγο", ακύρωσέ το (αλλιώς θα μας γυρίσει πίσω το status)
        try:
            if getattr(self, "_break_after_id", None):
                self.after_cancel(self._break_after_id)
                self._break_after_id = None
        except Exception:
            pass

        # καθάρισε και το stored break message
        try:
            self._break_msg = None
        except Exception:
            pass

        # IMPORTANT: Set a REAL event message so status contract stays correct
        self._set_log(f"SET {self.game.current_set} START (EARLY)")
        self._flash_status(f"SET {self.game.current_set} START (EARLY)", ms=900)

        self._arm_update_ui(0)
        return True
        
    def _update_camera_preview(self):
        """Draw latest camera frame into Tk Canvas with FIT/FILL + optional black-bar autocrop."""
        if getattr(self, "closing", False):
            return

        try:
            enabled = bool(settings.get("camera_enabled", False))
        except Exception:
            enabled = False

        if not enabled or not hasattr(self, "camera") or self.camera is None:
            self.after(250, self._update_camera_preview)
            return

        if cv2 is None or Image is None or ImageTk is None:
            self.after(500, self._update_camera_preview)
            return

        try:
            frame = self.camera.get_latest_frame()
            if frame is None:
                self.after(33, self._update_camera_preview)
                return

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # --- 1) πάρε real canvas size (ΧΩΡΙΣ hardcode fallback) ---
            self.update_idletasks()
            cw = int(self.camera_panel.winfo_width())
            ch = int(self.camera_panel.winfo_height())

            # αν το Tk δεν έχει μετρήσει ακόμα σωστά, περίμενε λίγο
            if cw < 50 or ch < 50:
                self.after(33, self._update_camera_preview)
                return

            # --- 2) optional: κόψε "ενσωματωμένες" μαύρες μπάρες από την πηγή ---
            # (ιδιαίτερα χρήσιμο όταν DroidCam/OBS βγάζουν letterbox μέσα στο ίδιο το frame)
            if bool(settings.get("camera_autocrop_black_bars", True)):
                rgb = self._autocrop_black_bars(rgb, thr=10, max_crop_pct=0.22)

            # --- 3) FIT ή FILL από settings ---
            mode = str(settings.get("camera_preview_mode", "fill")).strip().lower()
            if mode not in ("fit", "fill"):
                mode = "fill"

            rgb = self._scale_to_canvas(rgb, cw, ch, mode=mode)

            img = Image.fromarray(rgb)
            self._camera_photo = ImageTk.PhotoImage(image=img)

            if not hasattr(self, "_cam_img_id") or self._cam_img_id is None:
                self._cam_img_id = self.camera_panel.create_image(0, 0, anchor="nw", image=self._camera_photo)
            else:
                self.camera_panel.itemconfig(self._cam_img_id, image=self._camera_photo)

            # --- REC overlay + blinking (NO extra try inside) ---
            vi = self.camera.get_video_info()
            is_rec = bool(vi.recording)

            self._update_rec_overlay(cw, ch, is_rec)
            
            self._update_camera_hud(cw, ch)

            if is_rec:
                self._start_rec_blink()
            else:
                self._stop_rec_blink()


        except Exception:
            pass

        self.after(33, self._update_camera_preview)

        
    def _autocrop_black_bars(self, rgb, thr=10, max_crop_pct=0.25):
        """
        Κόβει 'ενσωματωμένες' μαύρες μπάρες από το ίδιο το frame (pillarbox/letterbox).
        Γρήγορο heuristic, ασφαλές (δεν κόβει πάνω από max_crop_pct ανά πλευρά).
        """
        try:
            import numpy as np
            h, w = rgb.shape[:2]
            if h < 40 or w < 40:
                return rgb

            # downscale για speed
            step = max(1, min(h, w) // 200)
            small = rgb[::step, ::step, :]
            sh, sw = small.shape[:2]
            gray = (small[..., 0].astype(np.int32) + small[..., 1].astype(np.int32) + small[..., 2].astype(np.int32)) // 3

            # μέγιστο crop σε pixels (στο small)
            max_l = int(sw * max_crop_pct)
            max_t = int(sh * max_crop_pct)

            # find left
            left = 0
            for x in range(max_l):
                if int(gray[:, x].mean()) > thr:
                    break
                left = x + 1

            # right
            right = sw
            for x in range(sw - 1, sw - 1 - max_l, -1):
                if int(gray[:, x].mean()) > thr:
                    break
                right = x

            # top
            top = 0
            for y in range(max_t):
                if int(gray[y, :].mean()) > thr:
                    break
                top = y + 1

            # bottom
            bottom = sh
            for y in range(sh - 1, sh - 1 - max_t, -1):
                if int(gray[y, :].mean()) > thr:
                    break
                bottom = y

            if right - left < int(sw * 0.6) or bottom - top < int(sh * 0.6):
                return rgb  # πολύ crop -> άκυρο

            # map πίσω σε full res
            L = left * step
            R = right * step
            T = top * step
            B = bottom * step
            return rgb[T:B, L:R]
        except Exception:
            return rgb


    def _scale_to_canvas(self, rgb, cw, ch, mode="fill"):
        """
        mode:
        - "fit": χωράει όλο το frame, μπορεί να έχει μπάρες (letterbox)
        - "fill": γεμίζει όλο το canvas, κόβει άκρες (center crop)
        """
        fh, fw = rgb.shape[:2]
        if fw <= 0 or fh <= 0 or cw <= 2 or ch <= 2:
            return rgb

        if mode == "fit":
            scale = min(cw / fw, ch / fh)
        else:  # "fill"
            scale = max(cw / fw, ch / fh)

        new_w = max(2, int(fw * scale))
        new_h = max(2, int(fh * scale))

        rgb = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)

        if mode == "fill":
            x0 = max(0, (new_w - cw) // 2)
            y0 = max(0, (new_h - ch) // 2)
            rgb = rgb[y0:y0 + ch, x0:x0 + cw]

        return rgb
        
    def _arm_update_ui(self, delay_ms: int = 200):
        """Ensure ONLY one update_ui scheduled at a time (prevents multiple loops / lag)."""
        try:
            if getattr(self, "_ui_after_id", None) is not None:
                self.after_cancel(self._ui_after_id)
        except Exception:
            pass

        try:
            self._ui_after_id = self.after(delay_ms, self.update_ui)
        except Exception:
            self._ui_after_id = None
    
    def _stop_update_ui(self):
        """Stop scheduled update_ui if any."""
        try:
            if getattr(self, "_ui_after_id", None) is not None:
                self.after_cancel(self._ui_after_id)
        except Exception:
            pass
        self._ui_after_id = None





    # --------------------------------------------------
    # UI UPDATE LOOP
    # --------------------------------------------------
    def update_ui(self):
        # --- MATCH ENDED persistent status ---
        try:
            if getattr(self.game, "state", None) == getattr(self.game, "ENDED", "ended"):
                if getattr(self, "_ended_msg", None):
                    if hasattr(self, "system_log_label"):
                        self.system_log_label.config(text=self._ended_msg)
                else:
                    if hasattr(self, "system_log_label"):
                        self.system_log_label.config(text="MATCH ENDED")
        except Exception:
            pass
        
        # ✅ αν κλείνουμε, σταμάτα να κάνεις update
        if getattr(self, "closing", False):
            return

        try:
            # -----------------------------------------------
            # AUTO END-OF-SET + AUTO BREAK (timers)
            # -----------------------------------------------
            st = self.game.get_state() if hasattr(self.game, "get_state") else getattr(self.game, "state", None)
            ended_token = getattr(self.game, "ENDED", "ended")
            running_token = getattr(self.game, "RUNNING", "running")
            idle_token = getattr(self.game, "IDLE", "idle")
            if (self.game.state == self.game.RUNNING) and (not self.in_break) and self.game.set_active and (not getattr(self.game, "paused", False)):
                # 1) Set duration uses GameManager timer (already pause-safe)
                set_duration_s = int(settings.get("set_duration_s", 90))
                if self.game.get_timer_seconds() >= set_duration_s:
                    self.game.end_set(reason="time")

                # 2) These use wall-clock; MUST be disabled while paused
                now = time.time()

                no_hit = float(settings.get("no_exchange_time_s", 1.5))  # κρατάμε το ίδιο setting σαν timeout
                last_any = getattr(self.game, "last_any_hit_time", None)
                if last_any is not None and (now - last_any) >= no_hit:
                    self.game.end_set(reason="ball_drop")


                no_valid = float(settings.get("no_power_hit_time_s", 15.0))
                if getattr(self.game, "last_valid_hit_time", None) and (now - self.game.last_valid_hit_time) >= no_valid:
                    self.game.end_set(reason="no_valid")


            # -----------------------------------------------
            # CHECK END REASON -> break / end match
            # -----------------------------------------------
            reason = self.game.pop_last_end_reason()
            # ✅ total_sets must exist (prevents UnboundLocalError)
            try:
                total_sets = int(settings.get("total_sets", getattr(self.game, "total_sets", 1)))
            except Exception:
                total_sets = int(getattr(self.game, "total_sets", 1) or 1)

            if reason in ("time", "ball_drop", "no_valid"):
                ended_set_num = self.game.current_set - 1

                # durations from settings (clean: break_time_s only)
                short_break = int(settings.get("break_time_s", 10))
                long_every  = int(settings.get("sets_before_long_break", 5))
                long_break  = int(settings.get("long_break_time_s", 60))

                is_long = (long_every > 0 and (ended_set_num % long_every == 0))

                # message: BREAK for ALL reasons, LONG BREAK when applicable
                if is_long:
                    self._break_msg = f"Set {ended_set_num} ended: LONG BREAK"
                else:
                    self._break_msg = f"Set {ended_set_num} ended: BREAK"

                # ✅ δείξε πρώτα τον λόγο (ball drop / no valid / time) για λίγο
                reason_msg = None
                if reason == "ball_drop":
                    reason_msg = "BALL DROP"
                elif reason == "no_valid":
                    reason_msg = "NO VALID HIT"
                elif reason == "time":
                    reason_msg = "TIME OUT"

                if reason_msg:
                    self._flash_status(reason_msg, ms=1200)

                    # ✅ cancel previous pending break write (if any)
                    try:
                        if getattr(self, "_break_after_id", None):
                            self.after_cancel(self._break_after_id)
                    except Exception:
                        pass

                    # ✅ schedule break write BUT only if we are STILL in break when it fires
                    msg_snapshot = str(self._break_msg)
                    self._break_after_id = self.after(
                        1250,
                        lambda m=msg_snapshot: (
                            self._set_log(m)
                            if (getattr(self, "in_break", False) and getattr(self, "break_remaining", 0) > 0 and str(getattr(self, "_break_msg", "")) == m)
                            else None
                        )
                    )
                else:
                    self._set_log(self._break_msg)

                if ended_set_num >= total_sets:
                    ended = self.game.end_match()
                    if ended:
                        # Stop REC if it is recording (important for auto end)
                        try:
                            if hasattr(self, "camera") and self.camera is not None:
                                self.camera.stop_recording()
                        except Exception:
                            pass
                        
                        self._schedule_auto_save_on_end()
                        self._schedule_auto_level_totals_after_end(1500)


                        # show match ended message (do NOT force "press reset" automatically)
                        self._ended_msg = "MATCH ENDED"
                        self._ended_prompt_reset = False
                        self._flash_status("MATCH ENDED", ms=1200)
                        

                else:
                    duration = long_break if is_long else short_break
                    self.start_break(duration)
                    

            # -----------------------------------------------
            # PANELS UPDATE (με “ασφάλεια” σε αριθμούς)
            # -----------------------------------------------
            def _num(x, default=0.0):
                try:
                    return float(x)
                except Exception:
                    return float(default)

            if hasattr(self, "speed_value_number"):
                s = int(round(_num(getattr(self.game, "last_speed", 0))))
                self.speed_value_number.config(text=("0" if s <= 0 else str(s)))


            if hasattr(self, "distance_panel"):
                d = float(_num(getattr(self.game, "last_distance", 0.0)))
                self.distance_panel["value"].config(text=f"{d:5.2f} m")


            if hasattr(self, "hit_panel"):
                self.hit_panel["value"].config(text=str(int(round(_num(self.game.last_score)))))

            # GAME TOTAL PANEL (RAW during match, adjusted ONLY after end + delay)
            if hasattr(self, "game_total_panel"):
                if getattr(self, "_auto_level_applied", False):
                    adj_score, adj_hits = self.game.get_adjusted_totals()
                    total_score = int(round(_num(adj_score)))
                    total_hits  = int(round(_num(adj_hits)))
                else:
                    # RAW totals during match (και αμέσως στο end πριν την καθυστέρηση)
                    total_score = int(round(_num(self.game.get_total_score())))
                    total_hits  = int(self.game.get_total_valid_hits())

                self.game_total_panel["value"].config(text=f"{total_score:4d}  /  {total_hits:<4d}")

            # RETURN SPEED (LOW hits)
            if hasattr(self, "return_speed_panel"):
                rs = int(round(_num(getattr(self.game, "last_return_speed", 0))))
                self.return_speed_panel["value"].config(text=f"{rs} km/h")

            # Game averages
            if hasattr(self, "game_avg_panel"):
                g_avg_spd, g_avg_dist = self.game.get_global_avg_speed_distance()
                self.game_avg_panel["value"].config(text=f"{int(round(_num(g_avg_spd))):3d} km/h\n{_num(g_avg_dist):6.2f} m")

            # Player totals
            if hasattr(self, "player_a_panel") and hasattr(self, "player_b_panel"):
                score_a = int(round(_num(self.game.get_player_score("A"))))
                hits_a = int(self.game.get_player_valid_hits("A"))
                score_b = int(round(_num(self.game.get_player_score("B"))))
                hits_b = int(self.game.get_player_valid_hits("B"))

                total_score_players = score_a + score_b
                total_hits_players  = hits_a + hits_b

                pctA_score = int(score_a / total_score_players * 100) if total_score_players > 0 else 0
                pctB_score = int(score_b / total_score_players * 100) if total_score_players > 0 else 0
                pctA_hits  = int(hits_a / total_hits_players * 100) if total_hits_players > 0 else 0
                pctB_hits  = int(hits_b / total_hits_players * 100) if total_hits_players > 0 else 0

                self.player_a_panel["value"].config(text=f"{score_a:6d} pts ({pctA_score:02d}%)   /   {hits_a:3d} hits ({pctA_hits:2d}%)")
                self.player_b_panel["value"].config(text=f"{score_b:6d} pts ({pctB_score:02d}%)   /   {hits_b:3d} hits ({pctB_hits:2d}%)")

            # Set timer (display only)
            if hasattr(self, "set_time_panel"):
                try:
                    elapsed = float(self.game.get_timer_elapsed())
                except Exception:
                    elapsed = float(self.game.get_timer_seconds())

                # 🔧 DISPLAY BIAS (μόνο εμφάνιση): κάνει το 00:01 να μην “αργεί”
                # Δεν επηρεάζει end-of-set logic γιατί εκεί συνεχίζεις να χρησιμοποιείς get_timer_seconds()
                secs = int(elapsed + 0.35)
                if secs < 0:
                    secs = 0

                mm, ss = secs // 60, secs % 60
                self.set_time_panel["value"].config(text=f"{mm:02d}:{ss:02d}")



            # Break timer panel
            if hasattr(self, "break_time_panel"):
                if self.in_break:
                    br = max(0, int(self.break_remaining))
                    bm, bs = br // 60, br % 60
                    self.break_time_panel["value"].config(text=f"{bm:02d}:{bs:02d}")
                    if hasattr(self, "_show_break_panel"):
                        self._show_break_panel(True)
                else:
                    self.break_time_panel["value"].config(text="--:--")
                    if hasattr(self, "_show_break_panel"):
                        self._show_break_panel(False)
                        
            # -----------------------------
            # HW Display update (ONE CALL)
            # -----------------------------
            if getattr(self, "hw_display", None) is not None:
                try:
                    # mode
                    paused = bool(getattr(self.game, "paused", False))
                    if paused:
                        mode = "PAUSE"
                    elif getattr(self, "in_break", False):
                        mode = "BREAK"
                    elif getattr(self.game, "state", None) == getattr(self.game, "RUNNING", "running"):
                        mode = "SET"
                    else:
                        mode = "IDLE"

                    # set number / total sets
                    set_no = int(getattr(self.game, "current_set", 1))
                    total_sets = int(getattr(self.game, "total_sets", int(settings.get("total_sets", 20))))

                    # set time already computed above as mm:ss
                    set_mmss = f"{mm:02d}:{ss:02d}"

                    # break time string
                    if getattr(self, "in_break", False):
                        br = max(0, int(getattr(self, "break_remaining", 0)))
                        bm, bs = br // 60, br % 60
                        brk_mmss = f"{bm:02d}:{bs:02d}"
                    else:
                        brk_mmss = "--:--"

                    self.hw_display.update(mode, set_no, total_sets, set_mmss, brk_mmss, paused)
                except Exception as e:
                    # never crash UI
                    pass

            # Set progress + Avg set
            if hasattr(self, "set_progress_panel"):
                current_set, total_sets = self.game.get_set_progress()
                avg_set_sec = self.game.get_avg_set_duration()
                m2, s2 = int(avg_set_sec) // 60, int(avg_set_sec) % 60
                self.set_progress_panel["value"].config(text=f"Set {current_set} of {total_sets}\nAvg {m2:02d}:{s2:02d}")

            # Player averages
            if hasattr(self, "avgA_panel"):
                a_avg_spd, a_avg_dist = self.game.get_player_avg_speed_distance("A")
                self.avgA_panel["value"].config(text=f"{int(round(_num(a_avg_spd))):3d} km/h\n{_num(a_avg_dist):6.2f} m")

            if hasattr(self, "avgB_panel"):
                b_avg_spd, b_avg_dist = self.game.get_player_avg_speed_distance("B")
                self.avgB_panel["value"].config(text=f"{int(round(_num(b_avg_spd))):3d} km/h\n{_num(b_avg_dist):6.2f} m")

            # Total set time
            if hasattr(self, "total_set_time_panel"):
                total_set_sec = self.game.get_total_set_duration()
                m3, s3 = int(total_set_sec) // 60, int(total_set_sec) % 60
                self.total_set_time_panel["value"].config(text=f"{m3:02d}:{s3:02d}")

            # Last 5 hits
            if hasattr(self, "last_A_labels") and hasattr(self, "last_B_labels"):
                LAST_HITS_COUNT = 5
                valid = [e for e in self.game.last_balls if e.get("score", 0) > 0]
                a_list = [e for e in valid if e.get("player") == "A"][:LAST_HITS_COUNT]
                b_list = [e for e in valid if e.get("player") == "B"][:LAST_HITS_COUNT]

                for i in range(LAST_HITS_COUNT):
                    if i < len(a_list):
                        spd_a = int(round(_num(a_list[i].get("speed", 0))))
                        sc_a  = int(round(_num(a_list[i].get("score", 0))))
                        self.last_A_labels[i].config(text=f"{spd_a:3d} km/h  {sc_a:3d} pts")
                    else:
                        self.last_A_labels[i].config(text="")

                    if i < len(b_list):
                        spd_b = int(round(_num(b_list[i].get("speed", 0))))
                        sc_b  = int(round(_num(b_list[i].get("score", 0))))
                        self.last_B_labels[i].config(text=f"{spd_b:3d} km/h  {sc_b:3d} pts")
                    else:
                        self.last_B_labels[i].config(text="")
                        
            # ✅ εφαρμόζει το "συμβόλαιο" / priority στο status line
            self._apply_status_contract()

        except Exception as e:
            print("update_ui error:", e)

        finally:
            # ✅ ONLY ONE loop
            self._arm_update_ui(200)




        


if __name__ == "__main__":
    app = MainApp()
    app.mainloop()