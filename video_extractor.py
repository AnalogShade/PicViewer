import subprocess
import threading
import re
import os
from pathlib import Path

class VideoExtractor:
    def __init__(self, root, ui, liste):
        self.root = root
        self.ui = ui
        self.liste = liste
        self.extraction_process = None
        self.extraction_active = False
        self.video_exts = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v"}

    def handle_drop(self, video_path: Path):
        """Initialise l'extraction d'une vidéo."""
        if self.extraction_active:
            self.root.title("PicDj — Une extraction est déjà en cours")
            return

        # Création du dossier
        folder_name = f"{video_path.stem}_image_strip"
        dest_folder = video_path.parent / folder_name
        dest_folder.mkdir(exist_ok=True)

        self.extraction_active = True
        self.root.title(f"PicDj — Préparation de l'extraction : {video_path.name}")

        # Lancement de l'extraction en arrière-plan
        thread = threading.Thread(target=self._extract_video_frames, args=(video_path, dest_folder), daemon=True)
        thread.start()

        # Lancement du polling pour ajouter les images
        self.root.after(1000, lambda: self._poll_extraction(dest_folder))

    def _get_total_frames(self, video_path: Path) -> int:
        """Récupère le nombre total de frames via ffprobe."""
        try:
            cmd = [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=nb_frames",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path)
            ]
            out = subprocess.check_output(cmd, stderr=subprocess.STDOUT).decode().strip()
            if out.isdigit():
                return int(out)
            
            # Fallback si nb_frames n'est pas dispo : duration * fps
            cmd_dur = [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "format=duration,stream=avg_frame_rate",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path)
            ]
            out_dur = subprocess.check_output(cmd_dur, stderr=subprocess.STDOUT).decode().splitlines()
            if len(out_dur) >= 2:
                duration = float(out_dur[0])
                fps_parts = out_dur[1].split('/')
                if len(fps_parts) == 2:
                    fps = float(fps_parts[0]) / float(fps_parts[1])
                else:
                    fps = float(fps_parts[0])
                return int(duration * fps)
        except Exception:
            pass
        return 0

    def _extract_video_frames(self, video_path: Path, dest_folder: Path):
        """Exécute FFmpeg pour extraire les frames."""
        total_frames = self._get_total_frames(video_path)
        
        # Commande FFmpeg
        cmd = [
            "ffmpeg", "-i", str(video_path),
            "-vf", "fps=24",
            "-q:v", "2",
            str(dest_folder / "frame_%05d.jpg"),
            "-y" # Overwrite
        ]

        try:
            self.extraction_process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
                universal_newlines=True, encoding='utf-8', errors='ignore'
            )

            frame_pattern = re.compile(r"frame=\s*(\d+)")
            
            while self.extraction_active:
                line = self.extraction_process.stderr.readline()
                if not line:
                    break
                
                match = frame_pattern.search(line)
                if match and total_frames > 0:
                    current_frame = int(match.group(1))
                    percent = min(100, int((current_frame / total_frames) * 100))
                    self.root.title(f"PicDj — Extraction : {percent}% ({video_path.name})")

            self.extraction_process.wait()
        except Exception as e:
            print(f"Erreur extraction: {e}")
        finally:
            self.extraction_active = False
            self.extraction_process = None
            # On force un dernier poll pour être sûr de ne rien rater
            self.root.after(500, lambda: self._poll_extraction(dest_folder, final=True))

    def stop_extraction(self, event=None):
        """Arrête l'extraction en cours."""
        if self.extraction_active and self.extraction_process:
            self.extraction_process.terminate()
            self.extraction_active = False
            self.root.title("PicDj — Extraction arrêtée par l'utilisateur")
        return "break"

    def _poll_extraction(self, folder_path: Path, final=False):
        """Scrutage du dossier pour ajouter les nouvelles images."""
        if not folder_path.exists():
            return

        extensions = [".jpg", ".jpeg", ".png"]
        new_files = sorted(
            [p for p in folder_path.iterdir() if p.suffix.lower() in extensions],
            key=lambda x: x.name.lower()
        )

        existing = set(self.liste.image_list)
        to_add = [p for p in new_files if p not in existing]

        if to_add:
            is_first_batch = (len(self.liste.image_list) == 0)
            self.liste.image_list.extend(to_add)
            
            if is_first_batch:
                self.liste.current_index = 0
                self.root.charger_image_courante()

        # Si l'extraction est encore active, on continue de poller
        if self.extraction_active:
            self.root.after(1000, lambda: self._poll_extraction(folder_path))
        elif final:
            # Fin de l'opération : on prévient l'EventHandler pour synchroniser la navigation
            if hasattr(self.root, "eh"):
                self.root.eh.finaliser_extraction_video(folder_path)
            self.root.title(f"PicDj — {folder_path.stem} prêt ✅")
