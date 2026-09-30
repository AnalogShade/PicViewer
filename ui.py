import tkinter as tk
from pathlib import Path
from PIL import Image as PILImage, ImageTk
import sys
import os

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return Path(base_path) / relative_path

class UI:
    def __init__(self, root):
        self.root = root
        self.fullscreen = False
        self.hint_id = None
        self.logo_id = None
        self.logo_tk_image = None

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
        self.root.configure(bg="#000", cursor="none")

    def _creer_canvas(self):
        self.canvas = tk.Canvas(self.root, bg="#000", highlightthickness=0, cursor="none")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Enter>", self._on_canvas_enter)

    def _on_canvas_enter(self, event=None):
        """Force immédiatement le curseur Windows à 0 lors du survol de la zone d'affichage."""
        try:
            import ctypes
            from ctypes import wintypes
            ctypes.windll.user32.SetCursor.argtypes = [wintypes.HCURSOR]
            ctypes.windll.user32.SetCursor.restype = wintypes.HCURSOR
            ctypes.windll.user32.SetCursor(0)
        except Exception:
            pass

    def masquer_logo_et_hint(self):
        """Supprime le logo et le texte d'aide du canvas pour ne laisser qu'un fond noir pur."""
        if getattr(self, "hint_id", None) is not None:
            try:
                self.canvas.delete(self.hint_id)
            except Exception:
                pass
            self.hint_id = None

        if getattr(self, "logo_id", None) is not None:
            try:
                self.canvas.delete(self.logo_id)
            except Exception:
                pass
            self.logo_id = None
            self.logo_tk_image = None

    def _afficher_texte_hint(self):
        """
        Affiche un texte centré, sur deux lignes, et centré horizontalement.
        """
        canvas = self.canvas

        # supprimer ancien hint et logo si présent
        try:
            if getattr(self, "hint_id", None) is not None:
                canvas.delete(self.hint_id)
                self.hint_id = None
            if getattr(self, "logo_id", None) is not None:
                canvas.delete(self.logo_id)
                self.logo_id = None
                self.logo_tk_image = None
        except Exception:
            pass

        # coordonnées centrales
        w = max(1, canvas.winfo_width())
        h = max(1, canvas.winfo_height())
        x = w // 2
        y = h // 2

        # Charger et afficher le logo en arrière-plan
        logo_path = resource_path("assets/PicDJ.png")
        if logo_path.exists():
            try:
                pil_logo = PILImage.open(logo_path).convert("RGBA")
                self.logo_tk_image = ImageTk.PhotoImage(pil_logo)
                self.logo_id = canvas.create_image(
                    x, y,
                    image=self.logo_tk_image,
                    anchor="center"
                )
            except Exception:
                pass

        # texte principal + sous-texte (séparés par \n)
        text = "Drag & drop an image here\nPress H to show keyboard shortcuts"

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
        if getattr(self, "logo_id", None) is not None:
            self.canvas.coords(self.logo_id, w / 2, h / 2)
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

            # container text widget avec scrollbar au lieu d'un canvas
            container = tk.Frame(overlay, bg="#000000")
            container.pack(fill="both", expand=True, padx=40, pady=40)
            
            scrollbar = tk.Scrollbar(container)
            scrollbar.pack(side="right", fill="y")
            
            text_widget = tk.Text(
                container, 
                bg="#000000", 
                fg="white", 
                font=("Segoe UI", 13), 
                wrap="word", 
                bd=0, 
                highlightthickness=0, 
                yscrollcommand=scrollbar.set
            )
            text_widget.pack(side="left", fill="both", expand=True)
            scrollbar.config(command=text_widget.yview)

            shortcuts_text = self.shortcut_text()

            text_widget.insert("1.0", shortcuts_text)
            
            # Centrer le texte
            text_widget.tag_configure("center", justify="center")
            text_widget.tag_configure("title", font=("Segoe UI", 16, "bold"), justify="center")
            text_widget.tag_add("center", "1.0", "end")
            text_widget.tag_add("title", "1.0", "1.end") # Première ligne en gras
            
            # Désactiver l'édition
            text_widget.configure(state="disabled")

            # stocker références utiles
            self.shortcuts_overlay = overlay
            self.shortcuts_overlay_canvas = container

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

    def shortcut_text(self):
        """
        Retourne la liste des raccourcis clavier pour l'affichage et la documentation.
        """
        return (
            "Keyboard Shortcuts\n\n"
            
            "=== Navigation & Display ===\n"
            "Left / Right (or Tab) : Previous / Next Media (Image / Video)\n"
            "Home / End : First / Last Media\n"
            "Mouse wheel : Previous / Next Media\n"
            "Enter / Double-click / Esc : Toggle Fullscreen\n"
            "X : Clear media list\n"
            "Backspace : Discard current media (move to 'rebus' folder)\n"
            "Drag & Drop : Add media (Images / Videos) to playlist\n"
            "Ctrl + Drag & Drop : Extract video frames into image folder (_image_strip)\n\n"
            
            "=== Audio (Background Music & Video Sound) ===\n"
            "M : Mute / Unmute Background Music\n"
            "Up / Down Arrow : Increase / Decrease Background Music volume (10%)\n"
            "Ctrl + M : Mute / Unmute Video Audio\n"
            "Ctrl + Up / Down Arrow : Increase / Decrease Video Audio volume (10%)\n"
            "Page Up / Page Down : Previous / Next Background Music Track\n"
            "Ctrl + X : Clear music playlist\n"
            "Ctrl + Backspace : Remove current track from playlist\n\n"
            
            "=== Slideshow (Auto Play) ===\n"
            "Space : Play / Pause\n"
            "1 to 9 (Top Row) : Set duration per media (1 to 9 seconds)\n"
            "Numpad + / - : Accelerate / Decelerate slideshow speed\n"
            "Shift (release) : Toggle reverse play\n"
            "R : Toggle random play\n"
            "/ (or Numpad Divide) : Toggle Ping-Pong loop mode (Images & Videos)\n"
            "S (hold and release) : Tap-tempo (set speed based on hold duration)\n"
            "T : Toggle Real-Time Audio Tempo Sync (Auto BPM from system audio)\n\n"
            
            "=== Sublist ===\n"
            "A : Add/remove current media from sublist\n"
            "L : Toggle sublist playback\n\n"
            
            "=== Media Loops (Numpad) ===\n"
            "0 (Top Row) : Toggle infinite loop playback for videos (repeats video; persists across video changes)\n"
            "Numpad 0 (or Insert) : Arm a loop recording (Image Range or Video Sub-segment).\n"
            "   (1. For Video: Go to start position, press Numpad 0,\n"
            "    2. Go to end position, press Numpad 1 to 9 to save in-point & out-point)\n"
            "Numpad 1 to 9 : Play or navigate within a saved loop.\n"
            "Numpad * : Toggle All Loops mode (sequential playback of loops 1-9).\n"
            "Numpad . (or Delete) : Exit active loop and resume normal playback.\n\n"
            
            "=== Misc ===\n"
            "I : Invert image colors (negative)\n"
            "H : Show / Hide this help screen\n"
            "Ctrl + S : Save current session to Desktop\n"
            "Ctrl + L : LouisCo Numérique Account & License (change account)\n\n"
            
            "Press H or Esc to close this screen."
        )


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
            # Rien à afficher — on affiche le hint d'accueil et on le centre
            if getattr(self, "hint_id", None) is None:
                self._afficher_texte_hint()
            self._center_hint()
            return

        # S'il y a une image à afficher, on supprime le hint et le logo pour éviter qu'il ne transparaisse
        self.masquer_logo_et_hint()

        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        # redimensionner via le ImageHandler du root
        tk_image = ih.redimensionner(cw, ch)
        if tk_image is None:
            if getattr(self, "hint_id", None) is None:
                self._afficher_texte_hint()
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
