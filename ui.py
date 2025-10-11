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
        # overlay pour raccourcis (Toplevel) — None si fermé
        self.shortcuts_overlay = None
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

    def toggle_shortcuts_overlay(self):
        """
        Affiche/masque un overlay semi-transparent au-dessus de l'app.
        Il contient pour l'instant un Canvas vide — on remplira plus tard
        avec les illustrations des touches.
        """
        if getattr(self, "shortcuts_overlay", None) is None:
            self._create_shortcuts_overlay()
        else:
            self._destroy_shortcuts_overlay()

    def _create_shortcuts_overlay(self):
        """
        Crée un Toplevel sans décor qui couvre la fenêtre et contient un Canvas vide.
        """
        try:
            # créer une fenêtre toplevel sans bordures
            overlay = tk.Toplevel(self.root)
            overlay.overrideredirect(True)  # pas de barre de titre
            # positionner et dimensionner pour couvrir la racine
            geom = self.root.winfo_geometry()  # format "WxH+X+Y"
            overlay.geometry(geom)
            # rendre totalement opaque et fond noir
            try:
                overlay.attributes("-alpha", 1.0)
            except Exception:
                pass

            try:
                overlay.attributes("-topmost", True)
            except Exception:
                pass

            try:
                overlay.configure(bg="#000000")
            except Exception:
                pass

            # canvas vide pour dessiner plus tard
            canvas = tk.Canvas(overlay, highlightthickness=0, bg="#000000", bd=0)
            canvas.pack(fill="both", expand=True)
            # --- minimal text inside overlay (centered multiline)
            shortcuts_text = (
                "Keyboard shortcuts\n\n"
                "H : Toggle keyboard shortcuts overlay\n"
                "Left / Right : Previous / Next image\n"
                "Mouse wheel : Previous / Next image\n"
                "Space : Play / Pause slideshow\n"
                "Shift : toggle reverse play\n"
                "Enter / Double-click / Esc : Toggle fullscreen\n"
                "1-9 : Set slideshow speed (seconds per image)\n"
                "+ / - : Faster / Slower\n"
                "R : Toggle random play\n"
                "A : Add/remove from sublist (when in sublist playback)\n"
                "S (hold): set playback speed based on how long you hold the key\n"
                "L : Toggle sublist playback\n"
                "I : Invert colors\n"
                "X : Clear image list\n\n"
                "Press H to close\n"

                "Press / to toggle ping pong loop\n"
            )

            # position initial au centre et créer le texte
            w = max(1, canvas.winfo_width())
            h = max(1, canvas.winfo_height())
            text_id = canvas.create_text(
                w // 2, h // 2,
                text=shortcuts_text,
                anchor="center",
                justify="center",
                font=("Segoe UI", 13),
                fill="white",
                width=int(w * 0.7)  # limite la largeur pour que ça wrap proprement
            )

            # stocker l'id pour pouvoir le repositionner ou supprimer si besoin
            self.shortcuts_overlay_text_id = text_id

            # repositionner automatiquement quand la taille change (simple)
            def _recenter_text(evt):
                try:
                    canvas.coords(self.shortcuts_overlay_text_id, evt.width // 2, evt.height // 2)
                except Exception:
                    pass

            canvas.bind("<Configure>", _recenter_text)

            # stocker références utiles
            self.shortcuts_overlay = overlay
            self.shortcuts_overlay_canvas = canvas

            # petit bind pour fermer aussi avec Escape (optionnel)
            overlay.bind("<Escape>", lambda e: self.toggle_shortcuts_overlay())

            # empêcher les événements de tomber sur la fenêtre parent (optionnel)
            try:
                overlay.grab_set()  # focus interactions onto overlay
            except Exception:
                pass

        except Exception:
            # si création échoue, assurer l'état coherent
            self.shortcuts_overlay = None
            self.shortcuts_overlay_canvas = None

    def _destroy_shortcuts_overlay(self):
        """
        Détruit proprement l'overlay si présent.
        """
        try:
            if getattr(self, "shortcuts_overlay", None) is not None:
                try:
                    # relâcher le grab si on l'avait pris
                    self.shortcuts_overlay.grab_release()
                except Exception:
                    pass
                try:
                    self.shortcuts_overlay.destroy()
                except Exception:
                    pass
        finally:
            self.shortcuts_overlay = None
            self.shortcuts_overlay_canvas = None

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
