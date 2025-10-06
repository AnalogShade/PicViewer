# video_playlist.py
from pathlib import Path
from liste import Liste

class VideoPlaylist(Liste):
    """
    Playlist de vidéos séparée, parallèle à la liste d'images.
    Hérite de Liste pour réutiliser la navigation (current_index, previous_index, play_mode, etc.).
    """
    VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".mpg", ".mpeg"}

    def __init__(self):
        super().__init__()

    def _is_video(self, p: Path) -> bool:
        try:
            return p.suffix.lower() in self.VIDEO_EXTS
        except Exception:
            return False

    def build_from_file_or_dir(self, path: Path):
        """
        Remplace entièrement la playlist vidéo à partir d'un fichier OU d'un dossier.
        - Si 'path' est un fichier vidéo: on prend tout le dossier parent (tri alphabétique).
        - Si 'path' est un dossier: on prend toutes les vidéos du dossier (non récursif).
        """
        try:
            base = path.parent if path.is_file() else path
            vids = [p for p in base.iterdir() if p.is_file() and self._is_video(p)]
            vids.sort(key=lambda x: x.name.lower())
            self.image_list = vids
            self.current_index = 0 if vids else -1
            self.previous_index = -1
        except Exception:
            self.image_list = []
            self.current_index = -1
            self.previous_index = -1

    def is_empty(self) -> bool:
        try:
            return not self.image_list
        except Exception:
            return True
