# --- AJOUTS POUR LE CACHE ---
from collections import OrderedDict
import threading
from PIL import Image

class ImageCache:
    """
    Cache LRU de PIL.Image (originaux décodés). Thread-safe.
    - Clé: pathlib.Path (ou str)
    - Valeur: PIL.Image (RGBA)
    """
    def __init__(self, max_items=800):
        self.max_items = max_items
        self._lock = threading.Lock()
        self._store = OrderedDict()

    def get(self, path):
        p = str(path)
        with self._lock:
            img = self._store.get(p)
            if img is not None:
                # LRU: move to end
                self._store.move_to_end(p, last=True)
            return img

    def put(self, path, pil_image):
        p = str(path)
        with self._lock:
            self._store[p] = pil_image
            self._store.move_to_end(p, last=True)
            # éjection LRU
            while len(self._store) > self.max_items:
                self._store.popitem(last=False)

    def ensure_loaded_sync(self, paths):
        """Charge synchronement une liste de paths (petits lots)."""
        for p in paths:
            if self.get(p) is None:
                try:
                    im = Image.open(p).convert("RGBA")
                    self.put(p, im)
                except Exception:
                    pass

    def start_prewarm_async(self, paths):
        """Précharge en arrière-plan (ne crée PAS de PhotoImage ici)."""
        t = threading.Thread(target=self.ensure_loaded_sync, args=(paths,), daemon=True)
        t.start()
