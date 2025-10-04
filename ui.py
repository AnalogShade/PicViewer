import tkinter as tk

class UI:
    def __init__(self, root):
        self.root = root
        self.fullscreen = False
        self.hint_id = None

        # initialisations pour éviter les AttributeError
        self.image_id = None
        self.tk_image = None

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
        """
        Affiche un texte centré, sur deux lignes, et centré horizontalement.
        """
        canvas = self.canvas

        # supprimer ancien hint si présent
        try:
            if getattr(self, "hint_id", None) is not None:
                canvas.delete(self.hint_id)
                self.hint_id = None
        except Exception:
            pass

        # texte principal + sous-texte (séparés par \n)
        text = "Drag & drop an image here\nPress H to show keyboard shortcuts"

        # coordonnées centrales
        w = max(1, canvas.winfo_width())
        h = max(1, canvas.winfo_height())
        x = w // 2
        y = h // 2

        # créer le texte centré ; justify="center" permet d'aligner chaque ligne au centre
        # width optionnel : si tu veux limiter la largeur et forcer un wrap, donne une valeur (ex: int(w*0.6))
        try:
            self.hint_id = canvas.create_text(
                x, y,
                text=text,
                anchor="center",
                justify="center",
                font=("Segoe UI", 18),
                fill="#888"
                # , width=int(w * 0.6)
            )
        except Exception:
            # fallback simple
            try:
                self.hint_id = canvas.create_text(10, 10, text=text)
            except Exception:
                pass

    def _center_hint(self):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if self.hint_id is not None:
            self.canvas.coords(self.hint_id, w / 2, h / 2)

    def toggle_fullscreen(self, event=None):
        if event and getattr(event, "keysym", None) == "Escape":
            if self.fullscreen:
                self.fullscreen = False
                self.root.attributes("-fullscreen", False)
            return
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def render_fit(self):
        # Supprimer l'ancienne image si elle existe
        if self.image_id is not None:
            try:
                self.canvas.delete(self.image_id)
            except Exception:
                pass
            self.image_id = None
            self.tk_image = None

        # Protection : s'assurer que le ImageHandler est disponible
        ih = getattr(self.root, "ih", None)
        if ih is None or getattr(ih, "original", None) is None:
            # Rien à afficher — on garde le hint centré
            self._center_hint()
            return

        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        # redimensionner via le ImageHandler du root
        tk_image = ih.redimensionner(cw, ch)
        if tk_image is None:
            self._center_hint()
            return

        # garder une référence pour éviter que l'image soit garbage-collected
        self.tk_image = tk_image

        # afficher l'image centrée
        self.image_id = self.canvas.create_image(
            cw // 2, ch // 2,
            image=self.tk_image,
            anchor="center"
        )
