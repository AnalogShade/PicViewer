# media_cache_manager.py

import threading
from collections import OrderedDict
from pathlib import Path
import vlc

class MediaCacheManager:
    """
    Gestionnaire de cache unifié à fenêtre glissante et préchargement intelligent.
    - Préchargement asynchrone des descripteurs vlc.Media avec pré-parsing (parse_with_options).
    - Mise en cache LRU des instances vlc.Media pré-analysées pour une lecture instantanée.
    - Fenêtre glissante étendue multi-médias (2-3 vidéos en avance, 2 en arrière).
    - Optimisation prioritaire pour la sous-liste (Sublist) avec préchargement continu.
    - Préchargement asynchrone des images PIL sans destruction agressive du cache LRU.
    """
    def __init__(self, root, image_handler, video_handler, max_video_cache=40):
        self.root = root
        self.ih = image_handler
        self.vh = video_handler
        self.max_video_cache = max_video_cache
        
        self._lock = threading.Lock()
        self.active_paths = set()
        self._video_cache = OrderedDict()
        self._video_durations = {}

    def get_vlc_media(self, path: Path):
        """
        Récupère un descripteur vlc.Media déjà pré-analysé depuis le cache
        ou le crée et le pré-analyse immédiatement de façon sécurisée.
        """
        if not path or not path.exists():
            return None

        path_str = str(path.resolve())
        with self._lock:
            if path_str in self._video_cache:
                media = self._video_cache[path_str]
                self._video_cache.move_to_end(path_str, last=True)
                return media

        # Si absent du cache, création et pré-analyse synchrone rapide avec options de mise en mémoire tampon
        try:
            media = self.vh.vlc_instance.media_new(str(path), ":file-caching=300")
            media.parse_with_options(vlc.MediaParseFlag.local, 0)
            with self._lock:
                self._video_cache[path_str] = media
                self._video_cache.move_to_end(path_str, last=True)
                while len(self._video_cache) > self.max_video_cache:
                    _, old_media = self._video_cache.popitem(last=False)
                    try:
                        old_media.release()
                    except Exception:
                        pass
            return media
        except Exception:
            return self.vh.vlc_instance.media_new(str(path))

    def update_active_window(self, current_path: Path, window_paths: list = None, previous_path: Path = None, next_path: Path = None):
        """
        Met à jour la fenêtre active élargie et lance le préchargement asynchrone
        des images et des vidéos à venir.
        """
        if not current_path:
            self.clear_all()
            return

        if window_paths:
            all_paths = list(window_paths)
        else:
            all_paths = [p for p in (previous_path, current_path, next_path) if p]

        new_active = set()
        for p in all_paths:
            if p and p.exists():
                try:
                    new_active.add(str(p.resolve()))
                except Exception:
                    pass

        with self._lock:
            self.active_paths = new_active

        # Séparation Images et Vidéos à préchauffer
        images_to_prewarm = []
        videos_to_prewarm = []

        for p_str in new_active:
            p_obj = Path(p_str)
            if self.vh.is_video_file(p_obj):
                videos_to_prewarm.append(p_obj)
            else:
                images_to_prewarm.append(p_obj)

        # 1. Préchargement asynchrone des images PIL
        if images_to_prewarm and hasattr(self.ih, 'cache'):
            try:
                self.ih.cache.start_prewarm_async(images_to_prewarm)
            except Exception:
                pass

        # 2. Préchargement et pré-parsing asynchrone des vidéos VLC
        if videos_to_prewarm:
            self._start_prewarm_videos_async(videos_to_prewarm)

    def preload_sublist(self, sublist_paths: list):
        """
        Préchargement proactif prioritaire de l'ensemble des éléments de la sous-liste.
        """
        if not sublist_paths:
            return

        images = []
        videos = []
        for p in sublist_paths:
            if p and p.exists():
                if self.vh.is_video_file(p):
                    videos.append(p)
                else:
                    images.append(p)

        if images and hasattr(self.ih, 'cache'):
            try:
                self.ih.cache.start_prewarm_async(images)
            except Exception:
                pass

        if videos:
            self._start_prewarm_videos_async(videos)

    def _start_prewarm_videos_async(self, video_paths: list):
        """Lance un thread en arrière-plan pour créer et pré-analyser les descripteurs vlc.Media."""
        t = threading.Thread(target=self._prewarm_videos_worker, args=(video_paths,), daemon=True)
        t.start()

    def _prewarm_videos_worker(self, video_paths: list):
        """Tâche d'arrière-plan analysant les métadonnées et flux vidéo."""
        for p in video_paths:
            try:
                p_str = str(p.resolve())
                with self._lock:
                    if p_str in self._video_cache:
                        continue

                media = self.vh.vlc_instance.media_new(str(p), ":file-caching=300")
                # Pré-analyse asynchrone des en-têtes et pistes
                media.parse_with_options(vlc.MediaParseFlag.local, 0)
                dur = media.get_duration()
                if dur > 0:
                    self._video_durations[p_str] = dur / 1000.0

                with self._lock:
                    self._video_cache[p_str] = media
                    self._video_cache.move_to_end(p_str, last=True)
                    while len(self._video_cache) > self.max_video_cache:
                        _, old_media = self._video_cache.popitem(last=False)
                        try:
                            old_media.release()
                        except Exception:
                            pass
            except Exception:
                pass

    def clear_all(self):
        """Purge complète des caches."""
        with self._lock:
            self.active_paths.clear()
            for media in self._video_cache.values():
                try:
                    media.release()
                except Exception:
                    pass
            self._video_cache.clear()
            self._video_durations.clear()
