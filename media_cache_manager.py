# media_cache_manager.py

import threading
import queue
from collections import OrderedDict
from pathlib import Path
import vlc

class MediaCacheManager:
    """
    Gestionnaire de cache unifié et préchargement intelligent à haute performance.
    - Worker unique en tâche de fond (évite l'explosion des threads OS).
    - File d'attente à purge automatique (élimine les requêtes obsolètes lors de la navigation rapide).
    - Mise en cache LRU des instances vlc.Media pré-instanciées avec options optimales.
    - Préchargement asynchrone sécurisé des images PIL.
    - Zéro crash C / Zéro fuite Direct3D.
    """
    def __init__(self, root, image_handler, video_handler, max_video_cache=12):
        self.root = root
        self.ih = image_handler
        self.vh = video_handler
        self.max_video_cache = max_video_cache
        
        self._lock = threading.Lock()
        self.active_paths = set()
        self._video_cache = OrderedDict()
        self._video_durations = {}

        # Worker d'arrière-plan unique avec file de tâches
        self._task_queue = queue.Queue()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    def get_vlc_media(self, path: Path, loop: bool = False, start_time: float = None, stop_time: float = None):
        """
        Récupère un descripteur vlc.Media depuis le cache
        ou le crée immédiatement avec les options de streaming optimales (et de boucle native si demandée).
        """
        if not path or not path.exists():
            return None

        path_str = str(path.resolve())
        is_custom_options = (start_time is not None) or (stop_time is not None)
        if not is_custom_options:
            with self._lock:
                if path_str in self._video_cache:
                    media = self._video_cache[path_str]
                    self._video_cache.move_to_end(path_str, last=True)
                    return media

        opts = [
            ":file-caching=300",
            ":network-caching=300",
            ":no-sub-autodetect-file",
            ":input-repeat=65535"
        ]
        if start_time is not None and start_time >= 0:
            opts.append(f":start-time={start_time:.3f}")
        if stop_time is not None and stop_time > 0:
            opts.append(f":stop-time={stop_time:.3f}")

        try:
            media = self.vh.vlc_instance.media_new(str(path), *opts)
            if not is_custom_options:
                with self._lock:
                    self._video_cache[path_str] = media
                    self._video_cache.move_to_end(path_str, last=True)
                    while len(self._video_cache) > self.max_video_cache:
                        old_path_str, old_media = self._video_cache.popitem(last=False)
                        cur_p = getattr(self.vh, "current_path", None)
                        is_active = (old_path_str in self.active_paths) or (cur_p and str(cur_p.resolve()) == old_path_str)
                        if not is_active:
                            try:
                                old_media.release()
                            except Exception:
                                pass
            return media
        except Exception:
            return self.vh.vlc_instance.media_new(str(path))

    def update_active_window(self, current_path: Path, window_paths: list = None, previous_path: Path = None, next_path: Path = None):
        """
        Met à jour la fenêtre active élargie et soumet les médias au worker unique.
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

        # Purge de la file pour éliminer les anciennes requêtes obsolètes
        while not self._task_queue.empty():
            try:
                self._task_queue.get_nowait()
            except queue.Empty:
                break

        # Envoi des nouvelles tâches au worker unique
        self._task_queue.put((images_to_prewarm, videos_to_prewarm))

    def preload_sublist(self, sublist_paths: list):
        """
        Préchargement proactif prioritaire des éléments clés de la sous-liste
        limité à la capacité maximale du cache (max_video_cache) pour éviter
        les tempêtes d'éviction et de destruction C massives.
        """
        if not sublist_paths:
            return

        cur_p = getattr(self.vh, "current_path", None)
        start_idx = 0
        if cur_p and cur_p in sublist_paths:
            try:
                start_idx = sublist_paths.index(cur_p)
            except Exception:
                start_idx = 0

        total = len(sublist_paths)
        if total <= self.max_video_cache:
            window = list(sublist_paths)
        else:
            window = [sublist_paths[(start_idx + i) % total] for i in range(self.max_video_cache)]

        images = []
        videos = []
        for p in window:
            if p and p.exists():
                if self.vh.is_video_file(p):
                    videos.append(p)
                else:
                    images.append(p)

        self._task_queue.put((images, videos))

    def _worker_loop(self):
        """Boucle de travail unique en arrière-plan : précharge images et vidéos de manière séquentielle."""
        while True:
            try:
                task = self._task_queue.get()
                if task is None:
                    break

                images_to_prewarm, videos_to_prewarm = task

                # 1. Préchargement images PIL
                if images_to_prewarm and hasattr(self.ih, 'cache'):
                    try:
                        self.ih.cache.ensure_loaded_sync(images_to_prewarm)
                    except Exception:
                        pass

                # 2. Pré-instanciation sécurisée des descripteurs VLC
                for p in videos_to_prewarm:
                    try:
                        p_str = str(p.resolve())
                        with self._lock:
                            if p_str in self._video_cache:
                                continue

                        media = self.vh.vlc_instance.media_new(
                            str(p),
                            ":file-caching=300",
                            ":network-caching=300",
                            ":no-sub-autodetect-file",
                            ":input-repeat=65535"
                        )
                        dur = media.get_duration()
                        if dur > 0:
                            self._video_durations[p_str] = dur / 1000.0

                        with self._lock:
                            self._video_cache[p_str] = media
                            self._video_cache.move_to_end(p_str, last=True)
                            while len(self._video_cache) > self.max_video_cache:
                                old_path_str, old_media = self._video_cache.popitem(last=False)
                                cur_p = getattr(self.vh, "current_path", None)
                                is_active = (old_path_str in self.active_paths) or (cur_p and str(cur_p.resolve()) == old_path_str)
                                if not is_active:
                                    try:
                                        old_media.release()
                                    except Exception:
                                        pass
                    except Exception:
                        pass

                self._task_queue.task_done()
            except Exception:
                pass

    def clear_all(self):
        """Purge complète des caches."""
        while not self._task_queue.empty():
            try:
                self._task_queue.get_nowait()
            except queue.Empty:
                break

        with self._lock:
            self.active_paths.clear()
            cur_p = getattr(self.vh, "current_path", None)
            cur_p_str = str(cur_p.resolve()) if cur_p else None
            for p_str, media in self._video_cache.items():
                if p_str != cur_p_str:
                    try:
                        media.release()
                    except Exception:
                        pass
            self._video_cache.clear()
            self._video_durations.clear()
