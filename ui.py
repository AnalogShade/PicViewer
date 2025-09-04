#ui.py
import tkinter as tk
from tkinterdnd2 import DND_FILES

class UI:
    def __init__(self, root):
        self.root = root
        self._configurer_fenetre()
        self._creer_canvas()
        self._afficher_texte_hint()
        self._center_hint()
        self._configurer_drag_and_drop()

    def _configurer_fenetre(self):
        self.root.title("PicViewer — glisse une image ici 🖼️")
        self.root.minsize(500, 350)
        self.root.configure(bg="#000")      

    def _creer_canvas(self):
        self.canvas = tk.Canvas(self.root, bg="#000", highlightthickness=0, cursor="none")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.root.on_resize)

    def _afficher_texte_hint(self):
        self.hint_id = self.canvas.create_text(
            0, 0,
            text="Glisse une image ici",
            fill="#888",
            font=("Segoe UI", 18),
            anchor="center"
        )

    def _configurer_drag_and_drop(self):
        self.canvas.drop_target_register(DND_FILES)
        self.canvas.dnd_bind("<<Drop>>", self.on_drop)
        self.after(50, self.center_hint)

    def _center_hint(self, *_):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        self.canvas.coords(self.hint_id, w / 2, h / 2)