import cv2
import time
import os
import sys
import numpy as np
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import queue
import json
import gc

# --- Global Config ---
# Lowered to 720p for i3 stability. 1080p is too heavy for older dual-core CPUs.
RESOLUTION = (1280, 720) 
SESSION_FILE = "recorder_session.json"

def speak(text):
    """Voice alerts: Minimal impact Windows TTS."""
    try:
        if sys.platform == "win32":
            ps_command = f'Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak("{text}")'
            subprocess.Popen(["powershell", "-Command", ps_command], creationflags=0x08000000)
    except: pass

def log_event(msg):
    with open("recorder_log.txt", "a") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")

class RecorderToolbox:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Autonex AI - LITE Mode")
        self.root.geometry("450x650")
        self.root.configure(bg="#121212")
        self.result = None
        last = self.load_session()
        
        style = ttk.Style()
        style.theme_use('clam')
        style.configure("TFrame", background="#121212")
        style.configure("TLabel", background="#121212", foreground="#e0e0e0")
        
        main_frame = ttk.Frame(self.root, padding="30")
        main_frame.pack(fill="both", expand=True)
        
        ttk.Label(main_frame, text="LOW-RESOURCE MODE (720p)", font=("Helvetica", 14, "bold"), foreground="#ff4757").pack(pady=(0, 20))
        
        self.path_var = tk.StringVar(value=last.get("save_dir", os.path.join(os.getcwd(), "recordings")))
        self.label_var = tk.StringVar(value=last.get("task_label", "lite_task"))
        self.start_at_var = tk.StringVar(value=str(last.get("start_at", 1)))
        self.dur_var = tk.StringVar(value="40") 
        self.gap_var = tk.StringVar(value=str(last.get("gap", 5)))
        self.target_var = tk.StringVar(value=str(last.get("target", 60)))

        self.create_input(main_frame, "Save Directory:", self.path_var, browse=True)
        self.create_input(main_frame, "Task Label:", self.label_var)
        self.create_input(main_frame, "Start At #:", self.start_at_var)
        self.create_input(main_frame, "Record Time (s):", self.dur_var)
        self.create_input(main_frame, "Gap Time (s):", self.gap_var)
        self.create_input(main_frame, "Target Count:", self.target_var)

        tk.Button(main_frame, text="START LITE SESSION", bg="#2ed573", fg="white", 
                  font=("Helvetica", 12, "bold"), height=2, command=self.on_submit).pack(fill="x", pady=20)
        
    def create_input(self, parent, label, var, browse=False):
        container = ttk.Frame(parent)
        container.pack(fill="x", pady=5)
        ttk.Label(container, text=label).pack(anchor="w")
        row = ttk.Frame(container)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
        if browse:
            tk.Button(row, text="...", command=self.browse_folder).pack(side="right")

    def browse_folder(self):
        path = filedialog.askdirectory()
        if path: self.path_var.set(path)

    def load_session(self):
        try:
            if os.path.exists(SESSION_FILE):
                with open(SESSION_FILE, "r") as f: return json.load(f)
        except: pass
        return {}

    def on_submit(self):
        self.result = {
            "save_dir": self.path_var.get(),
            "task_label": self.label_var.get(),
            "start_at": int(self.start_at_var.get()),
            "work_duration": float(self.dur_var.get()),
            "gap": int(self.gap_var.get()),
            "target": int(self.target_var.get())
        }
        if not os.path.exists(self.result["save_dir"]): os.makedirs(self.result["save_dir"])
        self.root.withdraw()
        self.root.quit()

    def show(self):
        self.root.mainloop()
        return self.result, self.root

def get_camera(index):
    """Robustly try to open camera with multiple Windows backends."""
    # Try Default/Any first
    cap = cv2.VideoCapture(index, cv2.CAP_ANY)
    if cap is not None and cap.isOpened(): return cap
    
    # Try MSMF (Modern Windows)
    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if cap is not None and cap.isOpened(): return cap
    
    # Try DSHOW (Older compatibility)
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if cap is not None and cap.isOpened(): return cap
    
    return cap

def start_recording_session():
    config, tk_root = RecorderToolbox().show()
    if not config: return

    # 3. Search for any working camera index (0-5)
    cap = None
    cam_index = 0
    print("\n--- CAMERA INITIALIZATION ---")
    for idx in range(6):
        cap = get_camera(idx)
        if cap is not None and cap.isOpened():
            cam_index = idx
            print(f"Connected to Camera {idx}")
            break
    
    if not cap or not cap.isOpened():
        messagebox.showerror("Error", "No camera found. Ensure Irium is open on your phone.")
        return

    # Force 720p for i3 stability
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, RESOLUTION[0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, RESOLUTION[1])

    video_count = config["start_at"]
    is_running = False
    is_recording = False
    is_gap = False
    start_time = 0
    
    writer = None

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print(f"Lost connection to Cam {cam_index}. Reconnecting...")
                cap.release()
                time.sleep(1)
                cap = get_camera(cam_index)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, RESOLUTION[0])
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, RESOLUTION[1])
                continue
            
            display_frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            status = "READY"
            timer_text = "0.0"

            if is_running:
                elapsed = time.time() - start_time
                if is_recording:
                    status = "RECORDING"
                    timer_text = f"{elapsed:.1f}"
                    
                    if writer:
                        writer.write(frame)
                    
                    if elapsed >= config['work_duration']:
                        if writer:
                            writer.release()
                            writer = None
                        
                        speak(f"Video {video_count} done")
                        log_event(f"Saved {video_count}")
                        
                        if video_count >= config['target']:
                            is_running = False
                            speak("Target reached")
                            is_recording = False
                            is_gap = False
                            continue

                        is_recording = False
                        is_gap = True
                        start_time = time.time()
                
                elif is_gap:
                    status = "GAP"
                    rem = config["gap"] - elapsed
                    timer_text = f"GAP: {max(0, rem):.1f}"
                    if rem <= 0:
                        video_count += 1
                        is_gap = False
                        is_recording = True
                        start_time = time.time()
                        
                        filename = os.path.join(config['save_dir'], f"{config['task_label']}_{video_count}.avi")
                        fourcc = cv2.VideoWriter_fourcc(*'XVID')
                        writer = cv2.VideoWriter(filename, fourcc, 20.0, (w, h))
                        speak(f"Recording {video_count}")

            # Minimal HUD
            cv2.rectangle(display_frame, (0,0), (400, 100), (0,0,0), -1)
            cv2.putText(display_frame, f"STATUS: {status} (CAM {cam_index})", (15, 35), 1, 1.5, (0,255,0), 2)
            cv2.putText(display_frame, f"TIME: {timer_text}s | VID #{video_count}", (15, 75), 1, 1.5, (255,255,255), 2)
            
            cv2.imshow('Autonex LITE - Press C to Switch Cam', display_frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'): break
            elif key == ord(' '):
                is_running = not is_running
                if is_running:
                    is_recording = True
                    start_time = time.time()
                    filename = os.path.join(config['save_dir'], f"{config['task_label']}_{video_count}.avi")
                    fourcc = cv2.VideoWriter_fourcc(*'XVID')
                    writer = cv2.VideoWriter(filename, fourcc, 20.0, (w, h))
                    speak("Started")
                else:
                    if writer: writer.release()
                    speak("Paused")
            elif key == ord('c'):
                # Cycle cameras (0-5)
                cam_index = (cam_index + 1) % 6
                print(f"Switching to Camera {cam_index}...")
                cap.release()
                cap = get_camera(cam_index)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, RESOLUTION[0])
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, RESOLUTION[1])
                speak(f"Camera {cam_index}")

    finally:
        if writer: writer.release()
        cap.release()
        cv2.destroyAllWindows()
        try: tk_root.destroy()
        except: pass

if __name__ == "__main__":
    start_recording_session()
