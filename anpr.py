import cv2
import easyocr
import numpy as np
from datetime import datetime
from ultralytics import YOLO
import os
import csv
import json
from detector import CarDetector  # Assumes this file exists with detect_cars()
from google_sheets import update_google_sheet  # Your custom Google Sheets module

CONFIG_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), 'config', 'feeds_config.json'))

class PlateDetector:
    def __init__(self, model_path='license_plate_detector.pt'):
        self.model = YOLO(model_path)

    def detect_plates(self, car_crop):
        results = self.model(car_crop, verbose=False)
        plates = []
        for result in results:
            for box in result.boxes.xyxy.cpu().numpy():
                x1, y1, x2, y2 = map(int, box)
                plates.append((x1, y1, x2, y2))
        return plates

class SimpleTracker:
    def __init__(self):
        self.next_id = 0
        self.objects = {}

    def update(self, detections):
        updated = {}
        for (x1, y1, x2, y2) in detections:
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            matched_id = None
            min_dist = float('inf')
            for obj_id, (px, py, *_) in self.objects.items():
                dist = np.sqrt((cx - px) ** 2 + (cy - py) ** 2)
                if dist < min_dist and dist < 50:
                    min_dist = dist
                    matched_id = obj_id

            if matched_id is None:
                matched_id = self.next_id
                self.next_id += 1

            prev_cy = self.objects[matched_id][1] if matched_id in self.objects else cy
            updated[matched_id] = (cx, cy, x1, y1, x2, y2, prev_cy)

        self.objects = updated
        return self.objects

def scale_plate_image(plate_image):
    height, width = plate_image.shape[:2]
    if width == 0 or height == 0:
        return None
    target_width = 300
    scale_ratio = target_width / float(width)
    target_height = int(height * scale_ratio)
    interpolation = cv2.INTER_CUBIC if scale_ratio > 1 else cv2.INTER_AREA
    return cv2.resize(plate_image, (target_width, target_height), interpolation=interpolation)

def ocr_and_clean_plate(image, reader):
    try:
        result = reader.readtext(image)
        if result:
            text = result[0][1]
            cleaned = ''.join(filter(str.isalnum, text)).strip().upper()
            if len(cleaned) >= 4:
                return cleaned
            else:
                digits = ''.join(filter(str.isdigit, cleaned))
                return digits[-4:] if len(digits) >= 4 else ""
        return ""
    except Exception as e:
        print(f"⚠️ OCR error: {e}")
        return ""

# ---- Main Execution ----
car_detector = CarDetector()
car_detector.load_model()
plate_detector = PlateDetector()
reader = easyocr.Reader(['en'])
tracker = SimpleTracker()

output_dir = "plates_detected"
os.makedirs(output_dir, exist_ok=True)
log_file = "plates_log.csv"

if not os.path.isfile(log_file):
    with open(log_file, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['timestamp', 'license_plate'])

with open(CONFIG_PATH, 'r') as f:
    anpr_config = json.load(f)

counter_feeds = [feed for feed in anpr_config['feeds'] if feed['type'] == 'counter']

caps = []
feed_info = []
for feed in counter_feeds:
    source = feed['video_source']
    source = os.path.abspath(os.path.join(os.path.dirname(CONFIG_PATH), '..', source))

    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        print(f"❌ Error: Could not open video source {source}")
        continue
    caps.append(cap)
    feed_info.append({
        'id': feed['id'],
        'name': feed['name'],
        'frame_width': int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
        'frame_height': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        'line_y': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) // 2,
        'processed_car_ids': set()
    })

if not caps:
    print("No video feeds to process. Exiting.")
    exit()

# ✅ NEW: Track last known status of each license plate
plate_history = {}

while True:
    active_feeds_count = 0
    for i, cap in enumerate(caps):
        ret, frame = cap.read()
        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame = cap.read()
            if not ret:
                continue

        active_feeds_count += 1

        current_feed_info = feed_info[i]
        frame_width = current_feed_info['frame_width']
        frame_height = current_feed_info['frame_height']
        line_y = current_feed_info['line_y']
        processed_car_ids = current_feed_info['processed_car_ids']

        car_detections = car_detector.detect_cars(frame)
        formatted_detections = [[x1, y1, x1 + w, y1 + h] for x1, y1, w, h in car_detections]
        tracked_cars = tracker.update(formatted_detections)

        for car_id, (cx, cy, x1, y1, x2, y2, prev_cy) in tracked_cars.items():
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.circle(frame, (cx, cy), 5, (0, 0, 255), -1)
            cv2.putText(frame, f"ID: {car_id}", (x1, y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)

            if line_y - 10 < cy < line_y + 10 and car_id not in processed_car_ids:
                direction = "enter" if cy > prev_cy else "exit"
                print(f"🚗 Car {car_id} crossed the line in feed {current_feed_info['name']} ({direction})")
                processed_car_ids.add(car_id)

                car_crop = frame[y1:y2, x1:x2]
                if car_crop.size == 0:
                    continue

                plates = plate_detector.detect_plates(car_crop)
                for (px1, py1, px2, py2) in plates:
                    plate_crop = car_crop[py1:py2, px1:px2]
                    if plate_crop.size == 0:
                        continue

                    scaled_plate = scale_plate_image(plate_crop)
                    if scaled_plate is None:
                        continue

                    timestamp = datetime.now()
                    ts_str_file = timestamp.strftime("%Y%m%d_%H%M%S")
                    ts_str_log = timestamp.strftime("%Y-%m-%d %H:%M:%S")

                    img_path = os.path.join(output_dir, f"plate_{ts_str_file}.jpg")
                    cv2.imwrite(img_path, scaled_plate)
                    print(f"🖼️ Plate image saved at: {img_path}")

                    saved_image = cv2.imread(img_path)
                    if saved_image is not None:
                        plate_text = ocr_and_clean_plate(saved_image, reader)
                        if plate_text:
                            print(f"✅ OCR Detected Plate: {plate_text}")

                            last_status = plate_history.get(plate_text)
                            if last_status != direction:
                                plate_history[plate_text] = direction
                                with open(log_file, 'a', newline='') as f:
                                    writer = csv.writer(f)
                                    writer.writerow([ts_str_log, plate_text])
                                try:
                                    update_google_sheet(
                                        plate_text,
                                        status=direction,
                                        location=current_feed_info['name'],
                                        image_path=img_path  # ✅ Pass image to Google Sheets
                                    )
                                except Exception as e:
                                    print(f"⚠️ Google Sheet update failed: {e}")
                            else:
                                print(f"ℹ️ Duplicate {direction} for {plate_text} — skipped")

        cv2.line(frame, (0, line_y), (frame_width, line_y), (255, 0, 0), 2)
        cv2.imshow(f"License Plate Recognition - {current_feed_info['name']}", frame)

    if active_feeds_count == 0:
        break

    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

for cap in caps:
    cap.release()
cv2.destroyAllWindows()
