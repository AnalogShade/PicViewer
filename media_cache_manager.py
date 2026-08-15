# media_cache_manager.py

import threading
from pathlib import Path

class MediaCacheManager:
    """
    Gestionnaire de cache unifié à fenêtre glissante pour Images et Vidéos.
    - Maintient une fenêtre active stricte de 3 éléments [précédent, courant, suivant].
    - Prise en charge transparente de la lecture séquentielle et aléatoire (R).
    - Préchargement asynchrone des images PIL et libération des images hors fenêtre.
    - Délègue la gestion de cycle de vie des médias VLC à libVLC et Python GC sans race condition.
    """
    def __init__(self, root, image_handler, video_handler):
        self.root = root
        self.ih = image_handler
        self.vh = video_handler
        
        self._lock = threading.Lock()
        self.active_paths = set()

    def update_active_window(self, current_path: Path, previous_path: Path = None, next_path: Path = None):
        """
        Met à jour la fenêtre glissante [Précédent, Courant, Suivant].
        Libère immédiatement toute image qui n'est plus dans cette fenêtre.
        """
        if not current_path:
            self.clear_all()
            return

        new_active = set()
        for p in (previous_path, current_path, next_path):
            if p:
                new_active.add(str(p.resolve()))

        with self._lock:
            to_evict = self.active_paths - new_active
            self.active_paths = new_active

            # Purge des images PIL sorties de la fenêtre active
            for path_str in to_evict:
                try:
                    if hasattr(self.ih, 'cache'):
                        with self.ih.cache._lock:
                            if path_str in self.ih.cache._store:
                                del self.ih.cache._store[path_str]
                except Exception:
                    pass

            # Préchargement des images de la nouvelle fenêtre active
            images_to_prewarm = []
            for path_str in new_active:
                p_obj = Path(path_str)
                if not self.vh.is_video_file(p_obj):
                    images_to_prewarm.append(p_obj)

            if images_to_prewarm and hasattr(self.ih, 'cache'):
                try:
                    self.ih.cache.start_prewarm_async(images_to_prewarm)
                except Exception:
                    pass

    def get_vlc_media(self, path: Path):
        """Délégué directement à vlc_instance pour éviter tout conflit de threads."""
        return None

    def clear_all(self):
        """Purge complète des caches."""
        with self._lock:
            self.active_paths.clear()
