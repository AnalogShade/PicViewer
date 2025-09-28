#ui.py
import tkinter as tk

class UI:
    def __init__(self, root):
        self.root = root
        self.fullscreen = False 
        self.hint_id = None
        self._configurer_fenetre()
        self._creer_canvas()
        self._afficher_texte_hint()
        self.root.after(50, self._center_hint)

    def _configurer_fenetre(self):
        self.root.title("PicViewer — glisse une image ici 🖼️")
        self.root.minsize(500, 350)
        self.root.configure(bg="#000")     
        

    def _creer_canvas(self):
        self.canvas = tk.Canvas(self.root, bg="#000", highlightthickness=0, cursor="none")
        self.canvas.pack(fill="both", expand=True)

    def _afficher_texte_hint(self):
        self.hint_id = self.canvas.create_text(
            0, 0,
            text="Glisse une image ici",
            fill="#888",
            font=("Segoe UI", 18),
            anchor="center"
        )

    def _center_hint(self):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        self.canvas.coords(self.hint_id, w / 2, h / 2)

    def toggle_fullscreen(self, event=None):
        if event and event.keysym == "Escape":
            if self.fullscreen:
                self.fullscreen = False
                self.root.attributes("-fullscreen", False)
            return
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def render_fit(self):
        self.canvas.delete(self.image_id)
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        tk_image = self.ih.redimensionner(cw, ch)

        self.image_id = self.canvas.create_image(
            cw // 2, ch // 2,
            image=tk_image,
            anchor="center"
        )