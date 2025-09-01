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
        if self.original is not None:
            img = self.original

            # S'assurer que l'image est en mode RGB (sinon ça crash)
            if img.mode != "RGB":
                img = img.convert("RGB")

            img_inversee = ImageOps.invert(img)
            self.original = img_inversee
            