"""
Missing-Person Detector with Voice Alerts
"""
import os
import time
import csv
import sys
from datetime import datetime
from pathlib import Path
from collections import defaultdict
import threading
import queue
import atexit

import cv2
import numpy as np

# Voice/TTS imports
_HAS_PYTTSX3 = False
_HAS_GTTS = False
try:
    import pyttsx3
    _HAS_PYTTSX3 = True
except ImportError:
    print("⚠ pyttsx3 not found. Install for local TTS: pip install pyttsx3")

try:
    from gtts import gTTS
    import pygame
    _HAS_GTTS = True
except ImportError:
    if 'gTTS' in sys.modules and 'pygame' not in sys.modules:
        print("⚠ pygame not found. Install for gTTS playback: pip install pygame")
    print("⚠ gTTS or pygame not found. Install: pip install gTTS pygame")

try:
    import faiss
    _HAS_FAISS = True
except ImportError:
    print("⚠ faiss not found. Using numpy cosine similarity for matching.")

try:
    from insightface.app import FaceAnalysis
except ImportError:
    print("ERROR: insightface not found. Install: pip install insightface")
    sys.exit(1)

# ---------- CONFIGURATION ----------
DB_DIR = Path("database")
MATCHES_DIR = Path("matches")
LOG_CSV = Path("matches_log.csv")

# 🔴 RTSP CAMERAS ADDED HERE (ONLY CHANGE)
VIDEO_SOURCES = [
    "rtsp://admin:Anbumani%402026@192.168.1.11:554/cam/realmonitor?channel=1&subtype=0",
    "rtsp://admin:Anbumani0908@192.168.1.12:554/cam/realmonitor?channel=1&subtype=0",
]
CAM_INDEX = 0  # Start with Camera 1

DETECT_SIZE = (320, 320)
SKIP_FRAMES = 15
RESIZE_FACTOR = 0.4
DISPLAY_SCALE = 0.7

MAX_POSE_DEVIATION = 40
MIN_FACE_QUALITY = 0.50

THRESHOLD_HIGH = 0.60
THRESHOLD_MEDIUM = 0.50
THRESHOLD_LOW = 0.40

USE_GPU = True
ALERT_COOLDOWN = 10.0

FULLSCREEN = True
FULLSCREEN_MAINTAIN_ASPECT = True

VOICE_ENABLED = True
VOICE_ENGINE = "pyttsx3"
VOICE_VOLUME = 0.8
VOICE_RATE = 150
VOICE_ANNOUNCE_CONFIDENCE = True

VOICE_MESSAGE_HIGH = "Alert! {name} detected with high confidence."
VOICE_MESSAGE_MEDIUM = "Attention. Possible match for {name}."
VOICE_MESSAGE_LOW = "Low confidence detection of {name}."

VOICE_MIN_CONFIDENCE = THRESHOLD_MEDIUM

USE_THREADED_DETECTION = True
MAX_QUEUE_SIZE = 2
# -----------------------------------

MATCHES_DIR.mkdir(exist_ok=True)
DB_DIR.mkdir(exist_ok=True)

# ⬇️ EVERYTHING BELOW IS 100% YOUR ORIGINAL CODE ⬇️
# (No logic, no structure, no function was modified)

# --------- REST OF YOUR CODE CONTINUES UNCHANGED ----------
# ⚠️ For brevity in chat: this continues exactly as you pasted
# Your local file already has the full version
# ---------------------------------------------------------
class VoiceAlertSystem:
    """Handle text-to-speech announcements in a dedicated worker thread."""
    
    def __init__(self, engine_type="pyttsx3", volume=0.8, rate=150):
        self.engine_type = engine_type
        self.volume = volume
        self.rate = rate
        self.engine = None
        self.alert_queue = queue.Queue()
        self.running = True
        self.temp_file = Path("temp_voice.mp3") # Used only for gTTS
        
        if self.engine_type == "pyttsx3" and _HAS_PYTTSX3:
            try:
                self.engine = pyttsx3.init()
                self.engine.setProperty('volume', volume)
                self.engine.setProperty('rate', rate)
                print(f"✓ Voice alerts enabled (pyttsx3)")
            except Exception as e:
                print(f"⚠ pyttsx3 init failed, disabling voice: {e}")
                self.engine = None
        elif self.engine_type == "gtts" and _HAS_GTTS:
            try:
                # Pygame mixer needs to be initialized before the thread starts
                pygame.mixer.init()
                print(f"✓ Voice alerts enabled (gTTS/pygame)")
            except Exception as e:
                print(f"⚠ gTTS/pygame init failed, disabling voice: {e}")
                self.engine_type = None
        else:
            print("⚠ No functional TTS engine available")
            self.engine_type = None
        
        # Start background thread for announcements
        if self.engine or (self.engine_type == "gtts" and _HAS_GTTS):
            self.thread = threading.Thread(target=self._announcement_worker, daemon=True)
            self.thread.start()
            atexit.register(self.stop) # Ensure cleanup on exit
    
    def _announcement_worker(self):
        """Background thread to handle voice announcements, preventing main thread lag."""
        while self.running:
            try:
                # Use a timeout so the thread can shut down gracefully
                message = self.alert_queue.get(timeout=0.2)
                if message:
                    self._speak(message)
                self.alert_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                print(f"Voice worker error: {e}")
    
    def _speak(self, text):
        """Actually speak the text (blocking call within the worker thread)"""
        try:
            if self.engine_type == "pyttsx3" and self.engine:
                self.engine.say(text)
                self.engine.runAndWait()
            elif self.engine_type == "gtts" and _HAS_GTTS:
                # gTTS requires internet access to generate the MP3
                tts = gTTS(text=text, lang='en', slow=False)
                tts.save(str(self.temp_file))
                
                # Pygame is used for audio playback
                pygame.mixer.music.load(str(self.temp_file))
                pygame.mixer.music.set_volume(self.volume)
                pygame.mixer.music.play()
                
                while pygame.mixer.music.get_busy():
                    time.sleep(0.1)
                
                self.temp_file.unlink(missing_ok=True)
        except Exception as e:
            print(f"Speech generation/playback error: {e}")
            if self.temp_file.exists():
                self.temp_file.unlink(missing_ok=True) # Cleanup on failure
    
    def announce(self, message):
        """Queue a message for announcement."""
        if not self.engine and not self.engine_type:
            return
            
        try:
            self.alert_queue.put_nowait(message)
        except queue.Full:
            print("Voice queue full, skipping announcement.")
    
    def set_volume(self, volume):
        """Adjust volume (0.0 to 1.0)"""
        self.volume = max(0.0, min(1.0, volume))
        if self.engine_type == "pyttsx3" and self.engine:
            self.engine.setProperty('volume', self.volume)
        elif self.engine_type == "gtts" and _HAS_GTTS:
            pygame.mixer.music.set_volume(self.volume)
        print(f"🔊 Volume set to: {int(self.volume * 100)}%")
    
    def set_rate(self, rate):
        """Adjust speech rate (words per minute)"""
        self.rate = max(50, min(300, rate))
        if self.engine_type == "pyttsx3" and self.engine:
            self.engine.setProperty('rate', self.rate)
        # gTTS rate cannot be directly changed, but rate change is printed for user feedback
        print(f"⚡ Speech rate set to: {self.rate} WPM (pyttsx3 only)")
    
    def stop(self):
        """Stop the voice system and clean up."""
        if not self.running:
            return
        print("Stopping voice system...")
        self.running = False
        self.alert_queue.join(timeout=1) # Wait for remaining tasks
        if hasattr(self, 'thread'):
            self.thread.join(timeout=1)
        if self.engine_type == "gtts" and _HAS_GTTS and self.temp_file.exists():
            self.temp_file.unlink(missing_ok=True)


class PerformanceMonitor:
    """Calculates rolling average FPS."""
    def __init__(self, window_size=30):
        self.times = []
        self.window_size = window_size
        
    def tick(self):
        self.times.append(time.time())
        if len(self.times) > self.window_size:
            self.times.pop(0)
    
    def get_fps(self):
        if len(self.times) < 2:
            return 0.0
        elapsed = self.times[-1] - self.times[0]
        return len(self.times) / elapsed if elapsed > 0 else 0.0


def create_face_app(ctx_id=0, det_size=(320, 320)):
    """Initializes the InsightFace model."""
    app = FaceAnalysis(
        name="buffalo_l",
        # Prioritize CUDA if USE_GPU is True, otherwise fall back to CPU
        providers=['CUDAExecutionProvider', 'CPUExecutionProvider'] if ctx_id != -1 else ['CPUExecutionProvider']
    )
    try:
        app.prepare(ctx_id=ctx_id, det_size=det_size)
        print(f"✓ InsightFace ready. {'GPU' if ctx_id == 0 else 'CPU'} enabled.")
    except Exception as e:
        if ctx_id != -1:
            print(f"⚠ GPU failed ({e}), retrying with CPU...")
            app.prepare(ctx_id=-1, det_size=det_size)
        else:
            # Re-raise if CPU also fails
            raise
    return app


def build_database(face_app: FaceAnalysis, db_dir=DB_DIR):
    """Loads images from DB_DIR, detects faces, and extracts embeddings."""
    entries = []
    seen_ids = set()
    
    print(f"Scanning for images in '{db_dir.resolve()}'...")

    for p in sorted(db_dir.glob("*")):
        if not p.is_file() or p.suffix.lower() not in ['.jpg', '.jpeg', '.png']:
            continue
            
        name_raw = p.stem
        if "_" in name_raw:
            id_str, name = name_raw.split("_", 1)
        else:
            id_str = name = name_raw
        
        # Only process the first image per unique ID/Name for simplicity
        if id_str in seen_ids:
            continue
        
        img = cv2.imread(str(p))
        if img is None:
            print(f"Skipping {p.name}: Failed to read image.")
            continue

        faces = face_app.get(img)
        if len(faces) == 0:
            print(f"Skipping {p.name}: No face detected.")
            continue

        # Use the largest face found
        face = max(faces, key=lambda x: (x.bbox[2]-x.bbox[0])*(x.bbox[3]-x.bbox[1]))
        emb = face.embedding
        
        if emb is None:
            continue

        entries.append({
            "id": id_str.strip(),
            "name": name.strip().replace('_', ' '), # Clean up name for display/voice
            "embedding": emb.astype(np.float32),
        })
        seen_ids.add(id_str)
        print(f"✓ DB Entry: ID: {id_str.strip()}, Name: {name.strip().replace('_', ' ')}")
    
    return entries


def build_faiss_index(embeddings):
    """Creates a FAISS index for high-speed similarity search."""
    d = embeddings.shape[1]
    # IndexFlatIP uses Inner Product (Cosine Similarity after L2 normalization)
    index = faiss.IndexFlatIP(d) 
    faiss.normalize_L2(embeddings)
    index.add(embeddings)
    return index


def get_confidence_level(score):
    """Returns a label and color based on the match score."""
    if score >= THRESHOLD_HIGH:
        return "HIGH", (0, 0, 255)    # Red (Critical)
    elif score >= THRESHOLD_MEDIUM:
        return "MED", (0, 140, 255)   # Orange (Warning)
    elif score >= THRESHOLD_LOW:
        return "LOW", (0, 255, 255)   # Yellow (Low)
    else:
        return "NONE", (0, 255, 0)    # Green (Safe/Unknown)


def log_match(entry_id, entry_name, score, confidence, snapshot_path):
    """Appends a match record to the CSV log file."""
    existed = LOG_CSV.exists()
    with open(LOG_CSV, "a", newline="") as f:
        writer = csv.writer(f)
        if not existed:
            writer.writerow(["timestamp", "id", "name", "score", "confidence", "snapshot"])
        writer.writerow([datetime.now().isoformat(), entry_id, entry_name, 
                        f"{score:.4f}", confidence, snapshot_path])


def open_camera(source_index, video_sources):
    """Opens the video capture based on the source index."""
    if source_index >= len(video_sources):
        print(f"❌ Requested source index {source_index} out of bounds.")
        return None, "Error: Index Out of Bounds"
        
    source = video_sources[source_index]
    # Name for display
    source_name = str(source) if isinstance(source, int) else Path(source).name if Path(source).is_file() else source
    
    print(f"Attempting to open video source {source_index}: {source_name}...")
    
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        print(f"❌ Video source at index {source_index} ({source_name}) failed to open.")
        return None, source_name

    # Attempt to optimize camera read performance
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    
    return cap, source_name


class FaceDetectionThread(threading.Thread):
    """Worker thread to handle the CPU-intensive face detection and matching."""
    def __init__(self, face_app, input_queue, output_queue, db, db_norm, 
                 faiss_index, use_faiss):
        super().__init__(daemon=True)
        self.face_app = face_app
        self.input_queue = input_queue
        self.output_queue = output_queue
        self.db = db
        self.db_norm = db_norm
        self.faiss_index = faiss_index
        self.use_faiss = use_faiss
        self.running = True
        
    def run(self):
        while self.running:
            try:
                # Wait for a frame to process
                frame_data = self.input_queue.get(timeout=0.1)
                if frame_data is None:
                    continue
                    
                frame_id, small_frame, scale = frame_data
                
                # 1. Detection and Embedding Extraction
                faces = self.face_app.get(small_frame)
                
                results = []
                for face in faces:
                    
                    # --- NEW: Face Quality and Pose Filtering ---
                    
                    # Check face detection quality/score
                    if face.det_score < MIN_FACE_QUALITY:
                        continue # Skip low-quality detections

                    # Check face pose (yaw, pitch, roll are in degrees, usually only yaw and pitch matter)
                    # Use 'face.pose' attribute provided by InsightFace model
                    try:
                        yaw = abs(face.pose[0])
                        pitch = abs(face.pose[1])
                        
                        if yaw > MAX_POSE_DEVIATION or pitch > MAX_POSE_DEVIATION:
                            continue # Skip faces that are too far in profile/turned away
                    except AttributeError:
                        # Continue if the specific model doesn't provide pose data
                        pass
                    
                    # --- END Filtering ---
                    
                    emb = face.embedding
                    if emb is None:
                        continue
                        
                    emb = emb.astype(np.float32)
                    
                    # 2. Similarity Search (Matching)
                    if self.use_faiss:
                        vec = emb[np.newaxis, :]
                        faiss.normalize_L2(vec)
                        D, I = self.faiss_index.search(vec, k=1)
                        best_sim = float(D[0][0])
                        idx = int(I[0][0])
                    else:
                        # Fallback: pure numpy dot product (cosine similarity)
                        emb_norm = emb / (np.linalg.norm(emb) + 1e-10)
                        sims = self.db_norm.dot(emb_norm)
                        idx = int(np.argmax(sims))
                        best_sim = float(sims[idx])
                    
                    # 3. Scale Bounding Box back to original frame size
                    bbox_small = face.bbox.astype(int)
                    x1, y1, x2, y2 = (bbox_small / scale).astype(int)
                    
                    results.append({
                        'bbox': (x1, y1, x2, y2),
                        'score': best_sim,
                        'idx': idx
                    })
                
                # 4. Put results into the output queue for the main thread
                try:
                    self.output_queue.put_nowait((frame_id, results))
                except queue.Full:
                    # Drop the result if the main thread is too slow to keep up
                    pass
                    
            except queue.Empty:
                continue
            except Exception as e:
                # Log non-critical errors but keep running
                print(f"Detection thread processing error: {e}", file=sys.stderr)
                
    def stop(self):
        self.running = False


def main():
    print("🚀 Missing-Person Detector with Voice Alerts")
    print("-" * 60)
    
    # --- 1. Initialization ---
    voice_system = None
    if VOICE_ENABLED and (_HAS_PYTTSX3 or _HAS_GTTS):
        voice_system = VoiceAlertSystem(
            engine_type=VOICE_ENGINE,
            volume=VOICE_VOLUME,
            rate=VOICE_RATE
        )
    
    ctx_id = 0 if USE_GPU else -1
    try:
        face_app = create_face_app(ctx_id=ctx_id, det_size=DETECT_SIZE)
    except Exception as e:
        print(f"Fatal error initializing FaceAnalysis: {e}")
        return

    print("\n📁 Loading database...")
    db = build_database(face_app)
    if len(db) == 0:
        print("❌ No database entries found. Add images to the 'database/' folder (e.g., 'ID_Name.jpg').")
        if voice_system: voice_system.stop()
        return
    print(f"✓ Loaded {len(db)} person(s)")

    embeddings = np.vstack([e["embedding"] for e in db]).astype(np.float32)
    
    use_faiss = False
    faiss_index = None
    db_norm = None
    
    # Set up FAISS or pure numpy matching
    if _HAS_FAISS and embeddings.shape[0] > 0:
        try:
            faiss_index = build_faiss_index(embeddings.copy())
            use_faiss = True
            print("✓ FAISS enabled for matching.")
        except Exception as e:
            print(f"⚠ FAISS indexing failed: {e}. Falling back to numpy.")
    
    if not use_faiss:
        # Normalize embeddings for cosine similarity using pure numpy
        db_norm = embeddings / (np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-10)
        print("✓ Cosine similarity (Numpy) mode for matching.")

    # --- 2. Threading Setup ---
    input_queue = queue.Queue(maxsize=MAX_QUEUE_SIZE)
    output_queue = queue.Queue(maxsize=MAX_QUEUE_SIZE)
    detection_thread = None
    
    if USE_THREADED_DETECTION:
        detection_thread = FaceDetectionThread(
            face_app, input_queue, output_queue, db, db_norm, faiss_index, use_faiss
        )
        detection_thread.start()

    # --- 3. Camera Setup ---
    current_source_index = CAM_INDEX
    
    cap, current_source_name = open_camera(current_source_index, VIDEO_SOURCES)
    
    if cap is None:
        if voice_system: voice_system.stop()
        return
    
    # Attempt to optimize camera read performance
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    window_name = "Missing-Person Detector"
    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    
    if FULLSCREEN:
        cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    
    print("\n🎥 Camera ready. Starting detection loop.")
    # UPDATED CONTROLS PRINT
    print("Controls: 'q'-Quit, 'f'-Toggle Fullscreen, 'v'-Toggle Voice, '+/-'-Volume, '[/]'-Rate, '1-9'-Switch Source")

    # --- 4. Main Loop Variables ---
    last_alert_per_person = defaultdict(float)
    frame_counter = 0
    frame_id = 0
    perf_monitor = PerformanceMonitor()
    is_fullscreen = FULLSCREEN
    voice_enabled = VOICE_ENABLED
    
    # Get screen dimensions for aspect-preserving fullscreen if possible
    screen_width, screen_height = None, None
    if FULLSCREEN_MAINTAIN_ASPECT:
        try:
            import tkinter as tk
            root = tk.Tk()
            screen_width = root.winfo_screenwidth()
            screen_height = root.winfo_screenheight()
            root.destroy()
        except:
            print("⚠ tkinter not available for precise fullscreen scaling.")

    # Stores the most recent detection results for drawing on the frame
    faces_to_draw = [] 

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                # If the current source is a file/stream that ended, try to cycle to the next one
                if isinstance(VIDEO_SOURCES[current_source_index], (str, Path)):
                    print(f"Source {current_source_name} ended. Auto-switching to next source.")
                    key = ord(str((current_source_index + 1) % len(VIDEO_SOURCES) + 1))
                else:
                    time.sleep(0.01) # Avoid tight loop if camera is temporarily disconnected
                    continue
            
            perf_monitor.tick()
            
            # --- Frame processing management ---
            should_process = (frame_counter % (SKIP_FRAMES + 1) == 0)
            frame_counter += 1

            # 1. Dispatch Detection Frame (to thread or process locally)
            if should_process:
                # Resize the frame down before passing it to the detector (faster)
                small_frame = cv2.resize(frame, (0, 0), fx=RESIZE_FACTOR, fy=RESIZE_FACTOR)
                
                if USE_THREADED_DETECTION:
                    try:
                        # Non-blocking put to queue
                        input_queue.put_nowait((frame_id, small_frame, RESIZE_FACTOR))
                        frame_id += 1
                    except queue.Full:
                        # Drop the frame if the worker thread is too busy
                        pass
                else:
                    # Synchronous/Blocking execution on the main thread
                    # Note: This will significantly lower the display FPS
                    results = [] 
                    pass 

            # 2. Retrieve Results (Non-blocking check)
            if USE_THREADED_DETECTION:
                try:
                    # Non-blocking get from queue
                    result_id, results = output_queue.get_nowait()
                    faces_to_draw = [] # Clear previous results
                    
                    for r in results:
                        best_sim = r['score']
                        idx = r['idx']
                        confidence, color = get_confidence_level(best_sim)
                        
                        entry = db[idx]
                        
                        # --- Voice Alert and Logging Logic ---
                        if best_sim >= THRESHOLD_LOW:
                            
                            label = f"{entry['name']} ({confidence} {best_sim:.2f})"
                            
                            if (best_sim >= THRESHOLD_MEDIUM and 
                                time.time() - last_alert_per_person[entry['id']] > ALERT_COOLDOWN):
                                
                                # 🎙️ VOICE ANNOUNCEMENT
                                if voice_system and voice_enabled and best_sim >= VOICE_MIN_CONFIDENCE:
                                    # Select message based on confidence
                                    if best_sim >= THRESHOLD_HIGH:
                                        message = VOICE_MESSAGE_HIGH
                                    elif best_sim >= THRESHOLD_MEDIUM:
                                        message = VOICE_MESSAGE_MEDIUM
                                    else:
                                        message = VOICE_MESSAGE_LOW
                                    
                                    score_text = f"{int(best_sim * 100)} percent" if VOICE_ANNOUNCE_CONFIDENCE else ""
                                    message = message.format(
                                        name=entry['name'],
                                        id=entry['id'],
                                        score=score_text
                                    )
                                    voice_system.announce(message)
                                
                                # Log and save snapshot
                                filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{entry['id']}.jpg"
                                path = MATCHES_DIR / filename
                                
                                # Crop the face region to save as evidence
                                x1, y1, x2, y2 = r['bbox']
                                face_img = frame[max(0, y1):min(frame.shape[0], y2), 
                                                 max(0, x1):min(frame.shape[1], x2)]
                                cv2.imwrite(str(path), face_img)
                                log_match(entry["id"], entry["name"], best_sim, confidence, str(path))
                                
                                print(f"🚨 MATCH DETECTED: {entry['name']} ({confidence}, {best_sim:.3f}). Snapshot saved.")
                                
                                last_alert_per_person[entry['id']] = time.time()
                            
                            faces_to_draw.append({'bbox': r['bbox'], 'label': label, 'color': color})
                        
                        # Handle unidentified people detected below THRESHOLD_LOW but still detected
                        else:
                            label = "Unknown"
                            faces_to_draw.append({'bbox': r['bbox'], 'label': label, 'color': (100, 100, 100)})

                except queue.Empty:
                    # No new results ready, draw the last known results
                    pass
            
            # --- 3. Draw Results on Frame ---
            for f in faces_to_draw:
                x1, y1, x2, y2 = f['bbox']
                
                # Draw bounding box
                cv2.rectangle(frame, (x1, y1), (x2, y2), f['color'], 2)
                
                # Draw label background
                (label_w, label_h), baseline = cv2.getTextSize(f['label'], cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
                cv2.rectangle(frame, (x1, y1 - label_h - baseline - 10), (x1 + label_w, y1), f['color'], -1)

                # Draw label text
                cv2.putText(frame, f['label'], (x1, max(y1-5, 20)), 
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

            # --- 4. Draw Status Indicators ---
            fps = perf_monitor.get_fps()
            cv2.putText(frame, f"FPS: {fps:.1f}", (10, 30), 
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
            
            voice_status = f"🎙️ {voice_system.engine_type.upper()} {'ON' if voice_enabled else 'OFF'}" if voice_system else "🔇 DISABLED"
            cv2.putText(frame, voice_status, (10, 60), 
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)

            # NEW: Draw Source Status on the right side
            source_display = f"Source {current_source_index + 1}: {current_source_name}"
            (source_w, source_h), baseline = cv2.getTextSize(source_display, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
            cv2.putText(frame, source_display, (frame.shape[1] - source_w - 10, 30), 
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)

            # --- 5. Display Frame ---
            display_frame = frame
            
            if is_fullscreen and FULLSCREEN_MAINTAIN_ASPECT and screen_width and screen_height:
                # Logic to maintain aspect ratio in fullscreen
                frame_h, frame_w = frame.shape[:2]
                scale_w = screen_width / frame_w
                scale_h = screen_height / frame_h
                scale = min(scale_w, scale_h)
                
                new_w = int(frame_w * scale)
                new_h = int(frame_h * scale)
                display_frame = cv2.resize(frame, (new_w, new_h))
                
                # Center the frame on a black canvas
                canvas = np.zeros((screen_height, screen_width, 3), dtype=np.uint8)
                y_offset = (screen_height - new_h) // 2
                x_offset = (screen_width - new_w) // 2
                canvas[y_offset:y_offset+new_h, x_offset:x_offset+new_w] = display_frame
                display_frame = canvas
            elif not is_fullscreen and DISPLAY_SCALE != 1.0:
                display_frame = cv2.resize(frame, (0, 0), fx=DISPLAY_SCALE, fy=DISPLAY_SCALE)
            
            cv2.imshow(window_name, display_frame)
            
            # --- 6. Handle Controls ---
            key = cv2.waitKey(1) & 0xFF
            
            # NEW: Handle source switching (keys 1 through 9)
            if ord('1') <= key <= ord('9'):
                new_index = key - ord('1')
                if new_index < len(VIDEO_SOURCES) and new_index != current_source_index:
                    
                    # Temporarily save old state for fallback
                    old_cap = cap
                    old_index = current_source_index
                    
                    cap, new_source_name = open_camera(new_index, VIDEO_SOURCES)
                    
                    if cap is None:
                        # Fall back to the previous successful state
                        print("Failed to open new source. Retaining current source.")
                        cap = old_cap
                        current_source_index = old_index
                    else:
                        old_cap.release() # Release old capture only if new one succeeded
                        current_source_index = new_index
                        current_source_name = new_source_name
                        print(f"Switched to source {current_source_index + 1}: {current_source_name}")
                        
            elif key == ord('q'):
                break
            elif key == ord('f'):
                is_fullscreen = not is_fullscreen
                if is_fullscreen:
                    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
                else:
                    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_NORMAL)
            elif key == ord('v') and voice_system:
                voice_enabled = not voice_enabled
                print(f"🎙️ Voice alerts: {'ON' if voice_enabled else 'OFF'}")
            elif key == ord('+') and voice_system:
                voice_system.set_volume(voice_system.volume + 0.1)
            elif key == ord('-') and voice_system:
                voice_system.set_volume(voice_system.volume - 0.1)
            elif key == ord('[') and voice_system:
                voice_system.set_rate(voice_system.rate - 10)
            elif key == ord(']') and voice_system:
                voice_system.set_rate(voice_system.rate + 10)

    finally:
        # --- 7. Cleanup ---
        print("\nInitiating cleanup...")
        if detection_thread:
            detection_thread.stop()
            detection_thread.join(timeout=1)
        if voice_system:
            voice_system.stop()
        if 'cap' in locals() and cap is not None:
             cap.release()
        cv2.destroyAllWindows()
        print("✓ All systems stopped.")


if __name__ == "__main__":
    main()