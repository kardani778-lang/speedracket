
import random
import threading
import time


class RadarEmulator(threading.Thread):
    """
    Προσομοίωση ραντάρ για το SpeedRacket Pro.

    - Τυχαίες μπαλιές A/B με ρεαλιστικές ταχύτητες & αποστάσεις
    - Ταχύτητα: 75–135 km/h
    - Απόσταση: 6.5–11.0 m
    - Συνεχές παιχνίδι, αλλά το UI αγνοεί τα hits κατά το break
    (η λογική του break ελέγχεται από το main.py & το GameManager).
    """

    def __init__(self, event_queue, base_interval=0.9):
        super().__init__(daemon=True)
        self.queue = event_queue
        self.base_interval = base_interval
        self.running = True

    def run(self):
        last_side = "B"
        while self.running:
            # εναλλαγή παικτών με μικρή πιθανότητα "ίδιου" side
            if random.random() < 0.8:
                side = "A" if last_side == "B" else "B"
            else:
                side = last_side
            last_side = side

            # ρεαλιστικό range για ταχύτητα και απόσταση
            speed = random.uniform(75, 135)      # km/h
            distance = random.uniform(6.5, 11)   # m

            # υπολογισμός flight time
            speed_m_s = speed / 3.6
            flight = distance / speed_m_s if speed_m_s > 0 else 0.0

            # στέλνουμε ένα "hit" event
            self.queue.put(("hit", side, speed, distance, flight))

            # μικρή τυχαιότητα στο ρυθμό
            dt = random.uniform(self.base_interval * 0.7,
                                self.base_interval * 1.3)
            time.sleep(dt)

    def stop(self):
        self.running = False
