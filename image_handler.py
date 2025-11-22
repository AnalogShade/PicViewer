from PIL import Image as PILImage
from PIL import ImageTk
from PIL import ImageOps
from pathlib import Path

# 👇 ajoute cet import (cache dans un fichier séparé, p.ex. image_cache.py)
from image_cache import ImageCache


class ImageHandler:
    def __init__(self):
        self.original = None
        self.tk = None
        # 👇 instancie le cache (ajuste la taille selon ta RAM)
        self.cache = ImageCache(max_items=800)

    def charger(self, path):
        """
        Charge l'image pointée par `path` dans self.original (PILImage en RGBA),
        en utilisant le cache pour éviter de relire/décoder le fichier à chaque frame.
        Ne crée PAS self.tk ici : on garde ton flux existant (PhotoImage via redimensionner).
        """
        if path is None:
            self.original = None
            self.tk = None
            return

        # 1) Essayer le cache
        pil = self.cache.get(path)

        # 2) Sinon, ouvrir depuis le disque et mémoriser
        if pil is None:
            pil = PILImage.open(path).convert("RGBA")
            self.cache.put(path, pil)

        # 3) Mémoriser dans l'handler
        self.original = pil
        # On invalide l'ancienne PhotoImage : elle sera régénérée au prochain render
        self.tk = None

    def redimensionner(self, largeur, hauteur):
        if not self.original:
            return None

        img = self.original
        w, h = img.size

        # Si l'image est plus grande que le canvas dans au moins une dimension :
        # on garde ton comportement actuel avec thumbnail
        if w > largeur or h > hauteur:
            copie = img.copy()
            copie.thumbnail((largeur, hauteur), PILImage.LANCZOS)
        else:
            # Ici l'image est plus petite que le canvas dans les deux sens
            # On l'AGRANDIT en respectant le ratio
            scale = min(largeur / w, hauteur / h)
            new_w = int(w * scale)
            new_h = int(h * scale)
            copie = img.resize((new_w, new_h), PILImage.LANCZOS)

        self.tk = ImageTk.PhotoImage(copie)
        return self.tk

    def invert_colors(self, event=None):
        # Pas d'image -> rien à faire
        if self.original is None:
            return

        img = self.original

        # Obtenir une image RGBA (pour conserver l'alpha)
        if img.mode != "RGBA":
            rgba = img.convert("RGBA")
        else:
            rgba = img

        # Séparer les canaux
        r, g, b, a = rgba.split()

        # Inverser uniquement les canaux RGB
        rgb = PILImage.merge("RGB", (r, g, b))
        inverted_rgb = ImageOps.invert(rgb)
        r2, g2, b2 = inverted_rgb.split()

        # Remonter en RGBA en réutilisant l'alpha original
        img_inversee = PILImage.merge("RGBA", (r2, g2, b2, a))

        # Sauvegarder et forcer la régénération de la PhotoImage
        self.original = img_inversee
        self.tk = None
