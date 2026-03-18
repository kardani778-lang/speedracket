import time
import serial
from serial.tools import list_ports

print("Available ports:")
for p in list_ports.comports():
    print(" ", p.device, "-", p.description)

PORT = "COM3"     # άλλαξέ το
BAUD = 2400

print(f"\nOpening {PORT} @ {BAUD} ...")
ser = serial.Serial(PORT, BAUD, timeout=1)

t0 = time.time()
while time.time() - t0 < 10:
    data = ser.read(256)
    if data:
        print("RAW:", data)
ser.close()
print("Done.")
