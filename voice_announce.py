import queue
import re
import threading
import time

try:
    import pyttsx3
except Exception:
    pyttsx3 = None


_voice_queue = queue.Queue()
_voice_worker_started = False
_voice_worker_lock = threading.Lock()

_GREEK_NUMBER_WORDS = {
    0: "μηδέν",
    1: "ένα",
    2: "δύο",
    3: "τρία",
    4: "τέσσερα",
    5: "πέντε",
    6: "έξι",
    7: "επτά",
    8: "οκτώ",
    9: "εννέα",
    10: "δέκα",
}


def _normalize_text(text):
    s = str(text or "").strip()
    if not s:
        return ""
    s = s.replace("/", " και ")
    s = s.replace("+", " και ")
    s = s.replace("_", " ")
    s = s.replace("—", ", ")
    s = re.sub(r"\s+", " ", s)
    return s


def _voice_tokens(voice):
    parts = []

    for attr in ("id", "name", "gender"):
        try:
            val = getattr(voice, attr, "")
            if val:
                parts.append(str(val))
        except Exception:
            pass

    try:
        langs = getattr(voice, "languages", None) or []
        for lang in langs:
            try:
                if isinstance(lang, bytes):
                    parts.append(lang.decode("utf-8", errors="ignore"))
                    parts.append(lang.decode("latin1", errors="ignore"))
                else:
                    parts.append(str(lang))
            except Exception:
                pass
    except Exception:
        pass

    return " | ".join(parts).lower()


def _pick_best_voice(engine):
    try:
        voices = engine.getProperty("voices") or []
    except Exception:
        voices = []

    if not voices:
        return None

    print("VOICE DEBUG: available voices =", len(voices))
    for i, v in enumerate(voices):
        try:
            print(
                f"VOICE DEBUG [{i}] "
                f"id={getattr(v, 'id', '')} | "
                f"name={getattr(v, 'name', '')} | "
                f"gender={getattr(v, 'gender', '')} | "
                f"langs={getattr(v, 'languages', '')}"
            )
        except Exception as e:
            print("VOICE DEBUG: voice print failed:", repr(e))

    preferred_ids = []
    fallback_ids = []

    for voice in voices:
        blob = _voice_tokens(voice)
        vid = getattr(voice, "id", None)
        if not vid:
            continue

        # 1) Greek female first
        if (
            ("greek" in blob or "el-gr" in blob or "ελλην" in blob)
            and ("female" in blob or "zira" in blob or "maria" in blob or "femaleadult" in blob)
        ):
            preferred_ids.append(vid)
            continue

        # 2) Any Greek voice
        if "greek" in blob or "el-gr" in blob or "ελλην" in blob or "stefanos" in blob:
            preferred_ids.append(vid)
            continue

        # 3) Last fallback = English female
        if "zira" in blob or "female" in blob:
            fallback_ids.append(vid)

    if preferred_ids:
        print("VOICE DEBUG: choosing preferred Greek voice:", preferred_ids[0])
        return preferred_ids[0]

    if fallback_ids:
        print("VOICE DEBUG: choosing fallback voice:", fallback_ids[0])
        return fallback_ids[0]

    return getattr(voices[0], "id", None)


def _make_engine():
    if pyttsx3 is None:
        print("VOICE DEBUG: pyttsx3 not available")
        return None

    try:
        engine = pyttsx3.init()
    except Exception as e:
        print("VOICE DEBUG: pyttsx3 init failed:", repr(e))
        return None

    try:
        engine.setProperty("rate", 220)
    except Exception:
        pass

    try:
        engine.setProperty("volume", 1.0)
    except Exception:
        pass

    voice_id = _pick_best_voice(engine)
    if voice_id:
        try:
            engine.setProperty("voice", voice_id)
            print("VOICE DEBUG: selected voice:", voice_id)
        except Exception as e:
            print("VOICE DEBUG: set voice failed:", repr(e))

    return engine


def _speak_once(text):
    msg = _normalize_text(text)
    if not msg:
        print("VOICE DEBUG: empty message")
        return False

    engine = _make_engine()
    if engine is None:
        return False

    try:
        engine.say(msg)
        engine.runAndWait()
        print("VOICE DEBUG: spoke:", msg)
        return True
    except Exception as e:
        print("VOICE DEBUG: speak failed:", repr(e))
        return False
    finally:
        try:
            engine.stop()
        except Exception:
            pass


def _worker_loop():
    while True:
        item = _voice_queue.get()
        if item is None:
            _voice_queue.task_done()
            continue

        text = item.get("text", "")
        delay_after = float(item.get("delay_after", 0.0) or 0.0)
        done_event = item.get("done_event")

        ok = False
        try:
            ok = _speak_once(text)
            if delay_after > 0:
                time.sleep(delay_after)
        except Exception as e:
            print("VOICE DEBUG: worker error:", repr(e))
            ok = False
        finally:
            if done_event is not None:
                try:
                    done_event.result = ok
                    done_event.set()
                except Exception:
                    pass
            _voice_queue.task_done()


def _ensure_worker():
    global _voice_worker_started
    if _voice_worker_started:
        return

    with _voice_worker_lock:
        if _voice_worker_started:
            return
        t = threading.Thread(target=_worker_loop, daemon=True)
        t.start()
        _voice_worker_started = True


def _enqueue(text, delay_after=0.0, wait=False):
    msg = _normalize_text(text)
    if not msg:
        return False

    _ensure_worker()

    done_event = threading.Event() if wait else None
    _voice_queue.put({
        "text": msg,
        "delay_after": float(delay_after or 0.0),
        "done_event": done_event,
    })

    if done_event is not None:
        done_event.wait(timeout=30.0)
        return bool(getattr(done_event, "result", False))

    return True


def speak(text):
    return _enqueue(text, wait=True)


def speak_async(text, daemon=True):
    _enqueue(text, wait=False)
    return None


def _greek_number_word(value):
    try:
        iv = int(value)
    except Exception:
        return _normalize_text(value)
    return _GREEK_NUMBER_WORDS.get(iv, str(iv))


def speak_countdown_then(callback=None, numbers=(5, 4, 3, 2, 1), interval_s=1.0, start_word=""):
    def _run():
        try:
            phrase = ", ".join(_greek_number_word(n) for n in numbers)
            print("VOICE DEBUG: countdown phrase:", phrase)
            speak(phrase)

        except Exception as e:
            print("VOICE DEBUG: countdown failed:", repr(e))

        finally:
            if callable(callback):
                try:
                    callback()
                except Exception:
                    pass

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def build_ranking_announcement(team_label, position, is_leader):
    team = _normalize_text(team_label) or "ομάδα"

    try:
        pos = int(position)
    except Exception:
        pos = 0

    if is_leader or pos == 1:
        return f"Η ομάδα {team} είναι πρώτη στην κατάταξη."

    return f"Η ομάδα {team} είναι στη θέση {pos} της κατάταξης."


def debug_list_voices():
    engine = _make_engine()
    if engine is None:
        print("VOICE DEBUG: cannot list voices")
        return

    try:
        voices = engine.getProperty("voices") or []
        print("VOICE DEBUG: available voices =", len(voices))
        for i, v in enumerate(voices):
            try:
                print(
                    f"VOICE DEBUG [{i}] id={getattr(v, 'id', '')} | "
                    f"name={getattr(v, 'name', '')} | "
                    f"gender={getattr(v, 'gender', '')} | "
                    f"langs={getattr(v, 'languages', '')}"
                )
            except Exception as e:
                print("VOICE DEBUG: voice print failed:", repr(e))
    finally:
        try:
            engine.stop()
        except Exception:
            pass
