
import os
import sys
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import time
import csv
import sys
import argparse
from datetime import datetime
from pathlib import Path
from collections import defaultdict
import threading
import queue
import atexit
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass
import json

import cv2
import numpy as np

# Voice/TTS imports
_HAS_PYTTSX3 = False
_HAS_GTTS = False
try:
    import pyttsx3
    _HAS_PYTTSX3 = True
except ImportError:
    pass

try:
    from gtts import gTTS
    import pygame
    _HAS_GTTS = True
except ImportError:
    pass

try:
    import faiss
    _HAS_FAISS = True
except ImportError:
    _HAS_FAISS = False

try:
    from insightface.app import FaceAnalysis
except ImportError:
    print("ERROR: insightface not found. Install: pip install insightface")
    sys.exit(1)


# ---------- CONFIGURATION ----------
@dataclass
class Config:
    """Centralized configuration"""
    # Directories
    db_dir: Path = Path("database")
    matches_dir: Path = Path("matches")
    frames_dir: Path = Path("frames")  # For live feed
    log_csv: Path = Path("matches_log.csv")
    config_file: Path = Path("config.json")
    
    # Video Sources - ADD YOUR RTSP CAMERAS HERE
    video_sources: List = None
    cam_index: int = 0
    
    # Detection Parameters
    detect_size: Tuple[int, int] = (320, 320)
    skip_frames: int = 15
    resize_factor: float = 0.4
    display_scale: float = 0.7
    
    # Face Quality Filters
    max_pose_deviation: int = 40
    min_face_quality: float = 0.50
    min_face_size: int = 30
    
    # Matching Thresholds
    threshold_high: float = 0.60
    threshold_medium: float = 0.50
    threshold_low: float = 0.40
    
    # System Settings
    use_gpu: bool = True
    alert_cooldown: float = 10.0
    
    # Display Settings
    fullscreen: bool = True
    fullscreen_maintain_aspect: bool = True
    show_fps: bool = True
    show_debug_info: bool = False
    headless_mode: bool = False  # Run without display windows
    save_frames_for_dashboard: bool = True
    frame_save_interval: int = 30  # Save frame every N frames
    
    # Voice Settings
    voice_enabled: bool = True
    voice_engine: str = "pyttsx3"
    voice_volume: float = 0.8
    voice_rate: int = 150
    voice_announce_confidence: bool = True
    voice_min_confidence: float = 0.50
    
    # Voice Messages
    voice_message_high: str = "Alert! {name} detected with high confidence."
    voice_message_medium: str = "Attention. Possible match for {name}."
    voice_message_low: str = "Low confidence detection of {name}."
    
    # Threading
    use_threaded_detection: bool = True
    max_queue_size: int = 2
    
    # Camera Settings
    camera_reconnect_attempts: int = 3
    camera_reconnect_delay: float = 2.0
    camera_warmup_frames: int = 10
    
    # Logging
    enable_detailed_logging: bool = True
    log_all_detections: bool = False
    
    def __post_init__(self):
        """Initialize default video sources if not provided"""
        if self.video_sources is None:
            self.video_sources = [
                "rtsp://admin:Admin123@192.168.0.102:554/cam/realmonitor?channel=1&subtype=0",
                "rtsp://admin:Admin1234@192.168.0.103:554/cam/realmonitor?channel=1&subtype=0",
            ]
        
        # Create directories
        self.db_dir.mkdir(exist_ok=True)
        self.matches_dir.mkdir(exist_ok=True)
        self.frames_dir.mkdir(exist_ok=True)
    
    def save_to_file(self):
        """Save current configuration to JSON file"""
        config_dict = {
            'threshold_high': self.threshold_high,
            'threshold_medium': self.threshold_medium,
            'threshold_low': self.threshold_low,
            'voice_enabled': self.voice_enabled,
            'voice_volume': self.voice_volume,
            'voice_rate': self.voice_rate,
            'fullscreen': self.fullscreen,
            'skip_frames': self.skip_frames,
            'resize_factor': self.resize_factor,
        }
        with open(self.config_file, 'w') as f:
            json.dump(config_dict, f, indent=2)
    
    def load_from_file(self):
        """Load configuration from JSON file"""
        if not self.config_file.exists():
            return
        
        try:
            with open(self.config_file, 'r') as f:
                config_dict = json.load(f)
            
            for key, value in config_dict.items():
                if hasattr(self, key):
                    setattr(self, key, value)
        except Exception as e:
            print(f"⚠ Failed to load config: {e}")


config = Config()


class VoiceAlertSystem:
    """Enhanced voice alert system"""
    
    def __init__(self, config: Config):
        self.config = config
        self.engine = None
        self.alert_queue = queue.Queue()
        self.running = True
        self.temp_file = Path("temp_voice.mp3")
        self.announcement_count = 0
        
        if config.voice_engine == "pyttsx3" and _HAS_PYTTSX3:
            try:
                self.engine = pyttsx3.init()
                self.engine.setProperty('volume', config.voice_volume)
                self.engine.setProperty('rate', config.voice_rate)
                print(f"✓ Voice alerts enabled (pyttsx3)")
            except Exception as e:
                print(f"⚠ pyttsx3 init failed: {e}")
                self.engine = None
        elif config.voice_engine == "gtts" and _HAS_GTTS:
            try:
                pygame.mixer.init()
                print(f"✓ Voice alerts enabled (gTTS/pygame)")
            except Exception as e:
                print(f"⚠ gTTS/pygame init failed: {e}")
                config.voice_engine = None
        
        if self.engine or (config.voice_engine == "gtts" and _HAS_GTTS):
            self.thread = threading.Thread(target=self._announcement_worker, daemon=True)
            self.thread.start()
            atexit.register(self.stop)
    
    def _announcement_worker(self):
        """Background thread for voice announcements"""
        while self.running:
            try:
                message = self.alert_queue.get(timeout=0.2)
                if message:
                    self._speak(message)
                    self.announcement_count += 1
                self.alert_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                print(f"Voice worker error: {e}")
    
    def _speak(self, text: str):
        """Speak the text"""
        try:
            if self.config.voice_engine == "pyttsx3" and self.engine:
                self.engine.say(text)
                self.engine.runAndWait()
            elif self.config.voice_engine == "gtts" and _HAS_GTTS:
                tts = gTTS(text=text, lang='en', slow=False)
                tts.save(str(self.temp_file))
                
                pygame.mixer.music.load(str(self.temp_file))
                pygame.mixer.music.set_volume(self.config.voice_volume)
                pygame.mixer.music.play()
                
                while pygame.mixer.music.get_busy():
                    time.sleep(0.1)
                
                self.temp_file.unlink(missing_ok=True)
        except Exception as e:
            print(f"Speech error: {e}")
            if self.temp_file.exists():
                self.temp_file.unlink(missing_ok=True)
    
    def announce(self, message: str):
        """Queue a message for announcement"""
        if not self.engine and not self.config.voice_engine:
            return
        
        try:
            self.alert_queue.put_nowait(message)
        except queue.Full:
            print("Voice queue full, skipping announcement.")
    
    def set_volume(self, volume: float):
        """Adjust volume (0.0 to 1.0)"""
        self.config.voice_volume = max(0.0, min(1.0, volume))
        if self.config.voice_engine == "pyttsx3" and self.engine:
            self.engine.setProperty('volume', self.config.voice_volume)
        print(f"🔊 Volume: {int(self.config.voice_volume * 100)}%")
    
    def set_rate(self, rate: int):
        """Adjust speech rate"""
        self.config.voice_rate = max(50, min(300, rate))
        if self.config.voice_engine == "pyttsx3" and self.engine:
            self.engine.setProperty('rate', self.config.voice_rate)
        print(f"⚡ Speech rate: {self.config.voice_rate} WPM")
    
    def stop(self):
        """Stop the voice system"""
        if not self.running:
            return
        self.running = False
        try:
            self.alert_queue.join()
        except:
            pass
        if hasattr(self, 'thread'):
            self.thread.join(timeout=1)
        if self.temp_file.exists():
            self.temp_file.unlink(missing_ok=True)


class PerformanceMonitor:
    """Performance monitoring"""
    
    def __init__(self, window_size: int = 30):
        self.times = []
        self.window_size = window_size
        self.total_frames = 0
        self.dropped_frames = 0
        self.start_time = time.time()
    
    def tick(self):
        """Record a frame timestamp"""
        self.times.append(time.time())
        self.total_frames += 1
        if len(self.times) > self.window_size:
            self.times.pop(0)
    
    def drop_frame(self):
        """Record a dropped frame"""
        self.dropped_frames += 1
    
    def get_fps(self) -> float:
        """Calculate current FPS"""
        if len(self.times) < 2:
            return 0.0
        elapsed = self.times[-1] - self.times[0]
        return len(self.times) / elapsed if elapsed > 0 else 0.0
    
    def get_avg_fps(self) -> float:
        """Calculate average FPS since start"""
        elapsed = time.time() - self.start_time
        return self.total_frames / elapsed if elapsed > 0 else 0.0
    
    def get_stats(self) -> Dict:
        """Get performance statistics"""
        return {
            'current_fps': self.get_fps(),
            'avg_fps': self.get_avg_fps(),
            'total_frames': self.total_frames,
            'dropped_frames': self.dropped_frames,
            'uptime': time.time() - self.start_time
        }


class DatabaseManager:
    """Database management"""
    
    def __init__(self, face_app: FaceAnalysis, config: Config):
        self.face_app = face_app
        self.config = config
        self.entries = []
        self.embeddings = None
        self.faiss_index = None
        self.db_norm = None
        self.use_faiss = False
    
    def load_database(self) -> bool:
        """Load and process database images"""
        print(f"Scanning for images in '{self.config.db_dir.resolve()}'...")
        
        entries = []
        seen_ids = set()
        
        image_extensions = {'.jpg', '.jpeg', '.png', '.bmp'}
        image_files = [p for p in sorted(self.config.db_dir.glob("*")) 
                      if p.is_file() and p.suffix.lower() in image_extensions]
        
        if not image_files:
            print(f"❌ No images found in {self.config.db_dir}")
            return False
        
        print(f"Found {len(image_files)} image(s) to process...")
        
        for p in image_files:
            name_raw = p.stem
            if "_" in name_raw:
                id_str, name = name_raw.split("_", 1)
            else:
                id_str = name = name_raw
            
            if id_str in seen_ids:
                print(f"Skipping {p.name}: Duplicate ID")
                continue
            
            img = cv2.imread(str(p))
            if img is None:
                print(f"Skipping {p.name}: Failed to read")
                continue
            
            try:
                faces = self.face_app.get(img)
            except Exception as e:
                print(f"Skipping {p.name}: Detection error - {e}")
                continue
            
            if len(faces) == 0:
                print(f"Skipping {p.name}: No face detected")
                continue
            
            face = max(faces, key=lambda x: (x.bbox[2]-x.bbox[0])*(x.bbox[3]-x.bbox[1]))
            emb = face.embedding
            
            if emb is None:
                print(f"Skipping {p.name}: No embedding")
                continue
            
            entries.append({
                "id": id_str.strip(),
                "name": name.strip().replace('_', ' '),
                "embedding": emb.astype(np.float32),
                "image_path": str(p)
            })
            seen_ids.add(id_str)
            print(f"✓ DB Entry: ID={id_str.strip()}, Name={name.strip().replace('_', ' ')}")
        
        if not entries:
            print("❌ No valid database entries created")
            return False
        
        self.entries = entries
        self._build_index()
        
        print(f"✓ Database loaded: {len(self.entries)} person(s)")
        return True
    
    def _build_index(self):
        """Build FAISS or numpy index"""
        self.embeddings = np.vstack([e["embedding"] for e in self.entries]).astype(np.float32)
        
        if _HAS_FAISS and self.embeddings.shape[0] > 0:
            try:
                d = self.embeddings.shape[1]
                self.faiss_index = faiss.IndexFlatIP(d)
                embeddings_copy = self.embeddings.copy()
                faiss.normalize_L2(embeddings_copy)
                self.faiss_index.add(embeddings_copy)
                self.use_faiss = True
                print("✓ FAISS index built")
            except Exception as e:
                print(f"⚠ FAISS failed: {e}. Using numpy.")
                self.use_faiss = False
        
        if not self.use_faiss:
            self.db_norm = self.embeddings / (np.linalg.norm(self.embeddings, axis=1, keepdims=True) + 1e-10)
            print("✓ Numpy cosine similarity ready")
    
    def match_embedding(self, embedding: np.ndarray) -> Tuple[int, float]:
        """Match an embedding against the database"""
        emb = embedding.astype(np.float32)
        
        if self.use_faiss:
            vec = emb[np.newaxis, :]
            faiss.normalize_L2(vec)
            D, I = self.faiss_index.search(vec, k=1)
            return int(I[0][0]), float(D[0][0])
        else:
            emb_norm = emb / (np.linalg.norm(emb) + 1e-10)
            sims = self.db_norm.dot(emb_norm)
            idx = int(np.argmax(sims))
            return idx, float(sims[idx])


class CameraManager:
    """Camera management with auto-reconnect"""
    
    def __init__(self, config: Config):
        self.config = config
        self.cap = None
        self.current_source_index = config.cam_index
        self.current_source_name = ""
        self.reconnect_count = 0
        self.frame_count = 0
    
    def open_camera(self, source_index: int) -> bool:
        """Open camera at specified index"""
        if source_index >= len(self.config.video_sources):
            print(f"❌ Source index {source_index} out of bounds")
            return False
        
        source = self.config.video_sources[source_index]
        self.current_source_name = self._get_source_name(source)
        
        print(f"Opening source {source_index + 1}: {self.current_source_name}...")
        
        for attempt in range(self.config.camera_reconnect_attempts):
            try:
                cap = cv2.VideoCapture(source)
                if cap.isOpened():
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    
                    for _ in range(self.config.camera_warmup_frames):
                        cap.read()
                    
                    if self.cap is not None:
                        self.cap.release()
                    
                    self.cap = cap
                    self.current_source_index = source_index
                    self.frame_count = 0
                    self.reconnect_count = 0
                    print(f"✓ Camera {source_index + 1} ready")
                    return True
                
                cap.release()
            except Exception as e:
                print(f"Attempt {attempt + 1} failed: {e}")
            
            if attempt < self.config.camera_reconnect_attempts - 1:
                time.sleep(self.config.camera_reconnect_delay)
        
        print(f"❌ Failed to open source {source_index + 1}")
        return False
    
    def _get_source_name(self, source) -> str:
        """Get display name for source"""
        if isinstance(source, int):
            return f"Camera {source}"
        elif Path(source).is_file():
            return Path(source).name
        else:
            if "rtsp://" in str(source):
                try:
                    import re
                    match = re.search(r'@([\d.]+):', str(source))
                    if match:
                        return f"RTSP {match.group(1)}"
                except:
                    pass
            return str(source)[:30] + "..." if len(str(source)) > 30 else str(source)
    
    def read_frame(self) -> Tuple[bool, Optional[np.ndarray]]:
        """Read a frame with automatic reconnection"""
        if self.cap is None:
            return False, None
        
        ret, frame = self.cap.read()
        
        if not ret:
            self.reconnect_count += 1
            if self.reconnect_count >= 3:
                print(f"⚠ Camera {self.current_source_index + 1} disconnected. Reconnecting...")
                if self.open_camera(self.current_source_index):
                    return self.cap.read()
            return False, None
        
        self.frame_count += 1
        self.reconnect_count = 0
        return True, frame
    
    def switch_camera(self, source_index: int) -> bool:
        """Switch to a different camera"""
        if source_index == self.current_source_index:
            return True
        return self.open_camera(source_index)
    
    def release(self):
        """Release camera resources"""
        if self.cap is not None:
            self.cap.release()
            self.cap = None


class FaceDetectionThread(threading.Thread):
    """Detection thread with error handling"""
    
    def __init__(self, face_app: FaceAnalysis, input_queue: queue.Queue, 
                 output_queue: queue.Queue, db_manager: DatabaseManager, config: Config):
        super().__init__(daemon=True)
        self.face_app = face_app
        self.input_queue = input_queue
        self.output_queue = output_queue
        self.db_manager = db_manager
        self.config = config
        self.running = True
        self.frames_processed = 0
        self.faces_detected = 0
    
    def run(self):
        """Main detection loop"""
        while self.running:
            try:
                frame_data = self.input_queue.get(timeout=0.1)
                if frame_data is None:
                    continue
                
                frame_id, small_frame, scale = frame_data
                
                faces = self.face_app.get(small_frame)
                self.frames_processed += 1
                
                results = []
                for face in faces:
                    if face.det_score < self.config.min_face_quality:
                        continue
                    
                    try:
                        yaw = abs(face.pose[0])
                        pitch = abs(face.pose[1])
                        if yaw > self.config.max_pose_deviation or pitch > self.config.max_pose_deviation:
                            continue
                    except (AttributeError, IndexError):
                        pass
                    
                    bbox = face.bbox.astype(int)
                    face_width = bbox[2] - bbox[0]
                    face_height = bbox[3] - bbox[1]
                    if min(face_width, face_height) < self.config.min_face_size:
                        continue
                    
                    emb = face.embedding
                    if emb is None:
                        continue
                    
                    self.faces_detected += 1
                    
                    idx, best_sim = self.db_manager.match_embedding(emb)
                    
                    x1, y1, x2, y2 = (bbox / scale).astype(int)
                    
                    results.append({
                        'bbox': (x1, y1, x2, y2),
                        'score': best_sim,
                        'idx': idx,
                        'det_score': face.det_score
                    })
                
                try:
                    self.output_queue.put_nowait((frame_id, results))
                except queue.Full:
                    pass
                
            except queue.Empty:
                continue
            except Exception as e:
                print(f"Detection thread error: {e}", file=sys.stderr)
    
    def stop(self):
        """Stop the detection thread"""
        self.running = False
    
    def get_stats(self) -> Dict:
        """Get detection statistics"""
        return {
            'frames_processed': self.frames_processed,
            'faces_detected': self.faces_detected
        }


class MatchLogger:
    """Enhanced logging system"""
    
    def __init__(self, config: Config):
        self.config = config
        self._ensure_log_exists()
    
    def _ensure_log_exists(self):
        """Create log file with headers"""
        if not self.config.log_csv.exists():
            with open(self.config.log_csv, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["timestamp", "id", "name", "score", "confidence", 
                               "det_score", "snapshot", "camera"])
    
    def log_match(self, entry_id: str, entry_name: str, score: float, 
                  confidence: str, det_score: float, snapshot_path: str, 
                  camera_index: int):
        """Log a match to CSV"""
        with open(self.config.log_csv, "a", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                datetime.now().isoformat(),
                entry_id,
                entry_name,
                f"{score:.4f}",
                confidence,
                f"{det_score:.4f}",
                snapshot_path,
                f"Cam{camera_index + 1}"
            ])
    
    def log_detection(self, detection_type: str, details: str):
        """Log general detection events"""
        if not self.config.enable_detailed_logging:
            return
        
        log_file = Path("detection_log.txt")
        with open(log_file, "a") as f:
            f.write(f"[{datetime.now().isoformat()}] {detection_type}: {details}\n")


def get_confidence_level(score: float, config: Config) -> Tuple[str, Tuple[int, int, int]]:
    """Returns confidence label and color"""
    if score >= config.threshold_high:
        return "HIGH", (0, 0, 255)
    elif score >= config.threshold_medium:
        return "MED", (0, 140, 255)
    elif score >= config.threshold_low:
        return "LOW", (0, 255, 255)
    else:
        return "NONE", (0, 255, 0)


def create_face_app(config: Config) -> FaceAnalysis:
    """Initialize InsightFace model"""
    ctx_id = 0 if config.use_gpu else -1
    
    app = FaceAnalysis(
        name="buffalo_l",
        providers=['CUDAExecutionProvider', 'CPUExecutionProvider'] if ctx_id != -1 else ['CPUExecutionProvider']
    )
    
    try:
        app.prepare(ctx_id=ctx_id, det_size=config.detect_size)
        print(f"✓ InsightFace ready ({'GPU' if ctx_id == 0 else 'CPU'})")
    except Exception as e:
        if ctx_id != -1:
            print(f"⚠ GPU failed ({e}), retrying CPU...")
            app.prepare(ctx_id=-1, det_size=config.detect_size)
        else:
            raise
    
    return app


def draw_ui(frame: np.ndarray, faces_to_draw: List[Dict], perf_monitor: PerformanceMonitor,
            voice_system: Optional[VoiceAlertSystem], camera_manager: CameraManager,
            config: Config, detection_thread: Optional[FaceDetectionThread] = None) -> np.ndarray:
    """Draw all UI elements"""
    
    for f in faces_to_draw:
        x1, y1, x2, y2 = f['bbox']
        
        cv2.rectangle(frame, (x1, y1), (x2, y2), f['color'], 2)
        
        (label_w, label_h), baseline = cv2.getTextSize(f['label'], cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.rectangle(frame, (x1, y1 - label_h - baseline - 10), 
                     (x1 + label_w, y1), f['color'], -1)
        
        cv2.putText(frame, f['label'], (x1, max(y1-5, 20)),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    
    if config.show_fps:
        fps = perf_monitor.get_fps()
        cv2.putText(frame, f"FPS: {fps:.1f}", (10, 30),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    
    if voice_system:
        voice_status = f"Voice {'ON' if config.voice_enabled else 'OFF'}"
        cv2.putText(frame, voice_status, (10, 60),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
    
    source_display = f"Source {camera_manager.current_source_index + 1}: {camera_manager.current_source_name}"
    (source_w, _), _ = cv2.getTextSize(source_display, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
    cv2.putText(frame, source_display, (frame.shape[1] - source_w - 10, 30),
               cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
    
    if config.show_debug_info and detection_thread:
        stats = detection_thread.get_stats()
        debug_text = f"Processed: {stats['frames_processed']} | Faces: {stats['faces_detected']}"
        cv2.putText(frame, debug_text, (10, 90),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
    
    return frame


def main(headless=False):
    """Main application loop"""
    print("🚀 Missing-Person Detector - IMPROVED VERSION")
    if headless:
        print("📡 Running in HEADLESS MODE (no display windows)")
    print("-" * 60)
    
    config.headless_mode = headless
    config.load_from_file()
    
    print("\n📦 Initializing components...")
    
    voice_system = None
    if config.voice_enabled and (_HAS_PYTTSX3 or _HAS_GTTS):
        voice_system = VoiceAlertSystem(config)
    
    try:
        face_app = create_face_app(config)
    except Exception as e:
        print(f"❌ Fatal error initializing FaceAnalysis: {e}")
        return
    
    print("\n📁 Loading database...")
    db_manager = DatabaseManager(face_app, config)
    if not db_manager.load_database():
        print("❌ Database loading failed")
        if voice_system:
            voice_system.stop()
        return
    
    camera_manager = CameraManager(config)
    if not camera_manager.open_camera(config.cam_index):
        print("❌ Camera initialization failed")
        if voice_system:
            voice_system.stop()
        return
    
    input_queue = queue.Queue(maxsize=config.max_queue_size)
    output_queue = queue.Queue(maxsize=config.max_queue_size)
    detection_thread = None
    
    if config.use_threaded_detection:
        detection_thread = FaceDetectionThread(
            face_app, input_queue, output_queue, db_manager, config
        )
        detection_thread.start()
    
    logger = MatchLogger(config)
    perf_monitor = PerformanceMonitor()
    
    window_name = "Missing-Person Detector - IMPROVED"
    if not config.headless_mode:
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        if config.fullscreen:
            cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    
    screen_width, screen_height = None, None
    if config.fullscreen_maintain_aspect:
        try:
            import tkinter as tk
            root = tk.Tk()
            screen_width = root.winfo_screenwidth()
            screen_height = root.winfo_screenheight()
            root.destroy()
        except:
            pass
    
    print("\n🎥 Starting detection loop...")
    print("Controls: 'q'-Quit | 'f'-Fullscreen | 'v'-Voice | '+/-'-Volume | '[/]'-Rate | 's'-Save Config | 'd'-Debug | '1-9'-Switch Camera")
    
    last_alert_per_person = defaultdict(float)
    frame_counter = 0
    frame_id = 0
    faces_to_draw = []
    is_fullscreen = config.fullscreen
    
    try:
        while True:
            ret, frame = camera_manager.read_frame()
            if not ret:
                time.sleep(0.01)
                continue
            
            perf_monitor.tick()
            
            should_process = (frame_counter % (config.skip_frames + 1) == 0)
            frame_counter += 1
            
            if should_process and config.use_threaded_detection:
                small_frame = cv2.resize(frame, (0, 0), fx=config.resize_factor, fy=config.resize_factor)
                try:
                    input_queue.put_nowait((frame_id, small_frame, config.resize_factor))
                    frame_id += 1
                except queue.Full:
                    perf_monitor.drop_frame()
            
            if config.use_threaded_detection:
                try:
                    result_id, results = output_queue.get_nowait()
                    faces_to_draw = []
                    
                    for r in results:
                        best_sim = r['score']
                        idx = r['idx']
                        det_score = r['det_score']
                        confidence, color = get_confidence_level(best_sim, config)
                        
                        entry = db_manager.entries[idx]
                        
                        if best_sim >= config.threshold_low:
                            label = f"{entry['name']} ({confidence} {best_sim:.2f})"
                            
                            if (best_sim >= config.threshold_medium and
                                time.time() - last_alert_per_person[entry['id']] > config.alert_cooldown):
                                
                                if voice_system and config.voice_enabled and best_sim >= config.voice_min_confidence:
                                    if best_sim >= config.threshold_high:
                                        message = config.voice_message_high
                                    elif best_sim >= config.threshold_medium:
                                        message = config.voice_message_medium
                                    else:
                                        message = config.voice_message_low
                                    
                                    score_text = f"{int(best_sim * 100)} percent" if config.voice_announce_confidence else ""
                                    message = message.format(name=entry['name'], id=entry['id'], score=score_text)
                                    voice_system.announce(message)
                                
                                filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{entry['id']}.jpg"
                                path = config.matches_dir / filename
                                
                                x1, y1, x2, y2 = r['bbox']
                                face_img = frame[max(0, y1):min(frame.shape[0], y2),
                                               max(0, x1):min(frame.shape[1], x2)]
                                cv2.imwrite(str(path), face_img)
                                
                                logger.log_match(entry["id"], entry["name"], best_sim, confidence,
                                               det_score, str(path), camera_manager.current_source_index)
                                
                                print(f"🚨 MATCH: {entry['name']} ({confidence}, {best_sim:.3f})")
                                
                                last_alert_per_person[entry['id']] = time.time()
                            
                            faces_to_draw.append({'bbox': r['bbox'], 'label': label, 'color': color})
                        else:
                            if config.log_all_detections:
                                logger.log_detection("Unknown", f"Score: {best_sim:.3f}")
                            faces_to_draw.append({'bbox': r['bbox'], 'label': "Unknown", 'color': (100, 100, 100)})
                
                except queue.Empty:
                    pass
            
            frame = draw_ui(frame, faces_to_draw, perf_monitor, voice_system,
                          camera_manager, config, detection_thread)
            
            # Save frame for dashboard live feed every N frames
            if config.save_frames_for_dashboard and (frame_counter % config.frame_save_interval) == 0:
                try:
                    frame_filename = f"camera_{camera_manager.current_source_index}.jpg"
                    frame_path = config.frames_dir / frame_filename
                    cv2.imwrite(str(frame_path), frame)
                except Exception as e:
                    pass  # Silent fail for frame saving
            
            # Display frame if not in headless mode
            if not config.headless_mode:
                display_frame = frame
                if is_fullscreen and config.fullscreen_maintain_aspect and screen_width and screen_height:
                    frame_h, frame_w = frame.shape[:2]
                    scale_w = screen_width / frame_w
                    scale_h = screen_height / frame_h
                    scale = min(scale_w, scale_h)
                    
                    new_w = int(frame_w * scale)
                    new_h = int(frame_h * scale)
                    display_frame = cv2.resize(frame, (new_w, new_h))
                    
                    canvas = np.zeros((screen_height, screen_width, 3), dtype=np.uint8)
                    y_offset = (screen_height - new_h) // 2
                    x_offset = (screen_width - new_w) // 2
                    canvas[y_offset:y_offset+new_h, x_offset:x_offset+new_w] = display_frame
                    display_frame = canvas
                elif not is_fullscreen and config.display_scale != 1.0:
                    display_frame = cv2.resize(frame, (0, 0), fx=config.display_scale, fy=config.display_scale)
                
                cv2.imshow(window_name, display_frame)
                
                key = cv2.waitKey(1) & 0xFF
                if key == ord('q'):
                    break
                elif ord('1') <= key <= ord('9'):
                    new_index = key - ord('1')
                    if new_index < len(config.video_sources):
                        camera_manager.switch_camera(new_index)
                elif key == ord('f'):
                    is_fullscreen = not is_fullscreen
                    if is_fullscreen:
                        cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
                    else:
                        cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_NORMAL)
                elif key == ord('v') and voice_system:
                    config.voice_enabled = not config.voice_enabled
                    print(f"🎙️ Voice: {'ON' if config.voice_enabled else 'OFF'}")
                elif key == ord('+') and voice_system:
                    voice_system.set_volume(voice_system.config.voice_volume + 0.1)
                elif key == ord('-') and voice_system:
                    voice_system.set_volume(voice_system.config.voice_volume - 0.1)
                elif key == ord('[') and voice_system:
                    voice_system.set_rate(voice_system.config.voice_rate - 10)
                elif key == ord(']') and voice_system:
                    voice_system.set_rate(voice_system.config.voice_rate + 10)
                elif key == ord('s'):
                    config.save_to_file()
                    print("💾 Config saved")
                elif key == ord('d'):
                    config.show_debug_info = not config.show_debug_info
                    print(f"🐛 Debug: {'ON' if config.show_debug_info else 'OFF'}")
            else:
                # In headless mode, add minimal delay to prevent busy-waiting
                time.sleep(0.01)
    
    finally:
        print("\n🛑 Shutting down...")
        if detection_thread:
            detection_thread.stop()
            detection_thread.join(timeout=1)
            stats = detection_thread.get_stats()
            print(f"Detection stats: {stats}")
        
        perf_stats = perf_monitor.get_stats()
        print(f"Performance: Avg FPS={perf_stats['avg_fps']:.1f}, Total frames={perf_stats['total_frames']}")
        
        if voice_system:
            voice_system.stop()
            print(f"Voice announcements made: {voice_system.announcement_count}")
        
        camera_manager.release()
        if not config.headless_mode:
            cv2.destroyAllWindows()
        config.save_to_file()
        print("✓ Shutdown complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Missing-Person Detector System")
    parser.add_argument("--headless", action="store_true", help="Run in headless mode (no display windows)")
    args = parser.parse_args()
    main(headless=args.headless)