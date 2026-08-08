# media_cache_manager.py

import threading
from pathlib import Path

class MediaCacheManager:
    """
    Gestionnaire de cache unifié à fenêtre glissante pour Images et Vidéos.
    - Maintient une fenêtre active stricte de 3 éléments [précédent, courant, suivant].
    - Prise en charge transparente de la lecture séquentielle et aléatoire (R).
    - Libération déterministe immédiate (media.release() pour les vidéos VLC, purge PIL pour les images)
      dès qu'un média sort de la fenêtre active.
    """
    def __init__(self, root, image_handler, video_handler):
        self.root = root
        self.ih = image_handler
        self.vh = video_handler
        
        self._lock = threading.Lock()
        self.active_paths = set()
        self.vlc_media_cache = {}  # dict[str, vlc.Media]

    def update_active_window(self, current_path: Path, previous_path: Path = None, next_path: Path = None):
        """
        Met à jour la fenêtre glissante [Précédent, Courant, Suivant].
        Libère immédiatement tout média vidéo ou image qui n'est plus dans cette fenêtre.
        """
        if not current_path:
            self.clear_all()
            return

        new_active = set()
        for p in (previous_path, current_path, next_path):
            if p:
                new_active.add(str(p.resolve()))

        with self._lock:
            # 1. Identifier les éléments qui sortent de la fenêtre active
            to_evict = self.active_paths - new_active
            self.active_paths = new_active

            # 2. Purger immédiatement les vidéos expulsées (Libération C & GPU VRAM)
            for path_str in to_evict:
                if path_str in self.vlc_media_cache:
                    try:
                        media = self.vlc_media_cache.pop(path_str)
                        if media:
                            media.release()
                    except Exception as e:
                        print(f"[MediaCacheManager] Erreur release video {path_str}: {e}")

                # Purge de l'image du cache PIL si présente
                try:
                    if hasattr(self.ih, 'cache'):
                        p_obj = Path(path_str)
                        with self.ih.cache._lock:
                            if path_str in self.ih.cache._store:
                                del self.ih.cache._store[path_str]
                except Exception:
                    pass

            # 3. Précharger les éléments de la nouvelle fenêtre active
            for path_str in new_active:
                p_obj = Path(path_str)
                if self.vh.is_video_file(p_obj):
                    if path_str not in self.vlc_media_cache:
                        try:
                            if hasattr(self.vh, 'vlc_instance') and self.vh.vlc_instance:
                                media = self.vh.vlc_instance.media_new(path_str)
                                self.vlc_media_cache[path_str] = media
                        except Exception:
                            pass
                else:
                    # Préchargement asynchrone des images
                    try:
                        if hasattr(self.ih, 'cache'):
                            self.ih.cache.start_prewarm_async([p_obj])
                    except Exception:
                        pass

    def get_vlc_media(self, path: Path):
        """Récupère l'objet vlc.Media préchargé s'il existe dans le cache."""
        if not path:
            return None
        p_str = str(path.resolve())
        with self._lock:
            return self.vlc_media_cache.get(p_str)

    def clear_all(self):
        """Purge complète de tous les médias en mémoire."""
        with self._lock:
            for path_str, media in list(self.vlc_media_cache.items()):
                try:
                    if media:
                        media.release()
                except Exception:
                    pass
            self.vlc_media_cache.clear()
            self.active_paths.clear()
