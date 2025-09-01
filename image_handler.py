#image.py

from PIL import Image as PILImage
from PIL import ImageTk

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
    
    def invert_colors():
        return None