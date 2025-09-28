#image.py

from PIL import Image as PILImage
from PIL import ImageTk
from PIL import ImageOps

class ImageHandler:
    def __init__(self):
        self.original = None
        self.tk = None

    def charger(self, path):
        self.original = PILImage.open(path).convert("RGBA")

    def redimensionner(self, largeur, hauteur):
        if self.original:
            copie = self.original.copy()
            copie.thumbnail((largeur, hauteur), PILImage.LANCZOS)
            self.tk = ImageTk.PhotoImage(copie)
            return self.tk
        return None
    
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


            