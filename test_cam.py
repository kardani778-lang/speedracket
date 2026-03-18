import cv2

for i in range(10):
    cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)  # δοκιμή με DirectShow (Windows)
    ok, frame = cap.read()
    print(f"index {i}: opened={cap.isOpened()} frame={ok} shape={None if frame is None else frame.shape}")
    cap.release()
