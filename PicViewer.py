# PicViewer.py
# Fenêtre Tkinter avec drag-and-drop: affiche l'image centrée, ratio conservé,
# bandes noires autour (letterboxing), et ajustement dynamique au redimensionnement.

from tkinterdnd2 import TkinterDnD, DND_FILES
import random
import tkinter as tk
from PIL import Image, ImageTk
from pathlib import Path
from liste import Liste

class PicViewer(TkinterDnD.Tk):
    def __init__(self):
        super().__init__()
        self.title("PicViewer — glisse une image ici 🖼️")
        self.minsize(500, 350)
        self.configure(bg="#000")

        # Canvas noir pour le letterboxing
        self.canvas = tk.Canvas(self, bg="#000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        # Texte d'invite au centre (disparaîtra après le drop)
        self.hint_id = self.canvas.create_text(
            0, 0,
            text="Glisse une image ici",
            fill="#888",
            font=("Segoe UI", 18),
            anchor="center"
        )

        # Drag & drop activé sur le canvas
        self.canvas.drop_target_register(DND_FILES)
        self.canvas.dnd_bind("<<Drop>>", self.on_drop)

        # Garder en mémoire l'image PIL originale et l'image affichée
        self.original_image = None
        self.tk_image = None
        self.image_id = None

        # Recentrer/adapter au redimensionnement
        self.canvas.bind("<Configure>", self.on_resize)

        # Centrer le texte d'invite au démarrage
        self.after(50, self.center_hint)

        # Gérer le mode plein écran
        self.fullscreen = False
        

        self.image_list = []
        self.current_index = -1
        self.previous_index = -1
        self.play_mode = False
        self.diaporama_intervalle = 2000
        self.random_play = False
        self.sub_list = []
        self.sub_list_playback = False

        

        #raccourcis clavier
        self.bind("<Return>", self.toggle_fullscreen)
        self.bind("<Left>", self.afficher_image_précédente)
        self.bind("<Right>", self.afficher_image_suivante)
        self.bind("<space>", self.toggle_play_mode)
        self.bind("<Key>", self.changer_vitesse_diaporama)
        self.bind("r", self.toggle_random_play)
        self.bind("a", self.add_current_to_sublist)
        self.bind("l", self.toggle_sublist_playback)


    # Centre le texte d’invite
    def center_hint(self, *_):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        self.canvas.coords(self.hint_id, w/2, h/2)

    def on_drop(self, event):
        # Windows entoure parfois le path de {}
        raw = event.data.strip()
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1]
        # Si plusieurs fichiers, prends le premier
        # Si plusieurs fichiers, prends le premier
        if "}" in raw:
            path = Path(raw.split("}")[0])
        else:
            path = Path(raw.split()[0])

        # Correction simple si plusieurs chemins séparés par espace sans accolades
        if not path.exists():
            parts = raw.split()
            if parts:
                path = Path(parts[0])

        if not path.exists():
            self.title("PicViewer — fichier introuvable")
            return

        # Charger l'image avec Pillow
        try:
            img = Image.open(path).convert("RGBA")
        except Exception as e:
            self.title(f"PicViewer — Erreur: {e}")
            return

        self.original_image = img
        self.title(f"PicViewer — {path.name}")
        # Supprimer le texte d'invite
        if self.hint_id is not None:
            self.canvas.delete(self.hint_id)
            self.hint_id = None
                # Créer la liste des images du dossier
        folder = path.parent
        extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
        self.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
        self.current_index = self.image_list.index(path)
        self.previous_index = (self.current_index - 1) % len(self.image_list)


        # Afficher/redimensionner en fonction de la taille actuelle
        self.render_fit()

    def on_resize(self, event):
        # Recentrer le hint si présent
        if self.hint_id is not None:
            self.center_hint()
        # Réadapter l'image si on en a une
        if self.original_image is not None:
            self.render_fit()

    def render_fit(self):
        """Adapte l'image à la taille du canvas, en conservant le ratio
        et en ajoutant des bandes noires (le canvas est noir)."""
        if self.original_image is None:
            return

        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        iw, ih = self.original_image.size

        # Calcul du scale pour rentrer dans le canvas (letterbox)
        scale = min(cw / iw, ch / ih)
        # Empêcher le scale 0
        scale = max(scale, 1e-6)

        # Nouvelle taille, ratio conservé
        new_w = max(1, int(iw * scale))
        new_h = max(1, int(ih * scale))

        # Redimensionnement haute qualité
        resized = self.original_image.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Convertir pour Tkinter
        self.tk_image = ImageTk.PhotoImage(resized)

        # Effacer image précédente
        if self.image_id is not None:
            self.canvas.delete(self.image_id)

        # Afficher centrée; les bords restants restent noirs (letterboxing)
        self.image_id = self.canvas.create_image(
            cw // 2, ch // 2,
            image=self.tk_image,
            anchor="center"
        )

    def toggle_fullscreen(self, event=None):
        self.fullscreen = not self.fullscreen
        self.attributes("-fullscreen", self.fullscreen)

    def afficher_image_suivante(self, event=None):
        if not self.image_list:
            return
        self.previous_index = self.current_index
        self.current_index = self.get_next_index()
        self.charger_image_depuis_index()

    def afficher_image_précédente(self, event=None):
        if not self.image_list:
            return
        self.current_index = self.get_previous_index()
        self.charger_image_depuis_index()

    def get_next_index(self):
        if not self.image_list:
            return 0
        if self.random_play:
            return random.randint(0, len(self.image_list) - 1)
        else:
            return (self.current_index + 1) % len(self.image_list)
        
    def get_previous_index(self):
        if not self.image_list:
            return 0
        if self.previous_index != self.current_index:
            result = self.previous_index
        else:
            result = (self.current_index - 1) % len(self.image_list)

        self.previous_index = result
        return result
           

    def charger_image_depuis_index(self):

        path = self.image_list[self.current_index]
        try:
            img = Image.open(path).convert("RGBA")
            self.original_image = img
            self.title(f"PicViewer — {path.name}")
            self.render_fit()
        except Exception as e:
            self.title(f"Erreur : {e}")

    def toggle_play_mode(self, event=None):
        self.play_mode = not self.play_mode
        if self.play_mode:
            self.title("PicViewer — Lecture en cours ▶️")
            self.play_next_image()
        else:
            self.title("PicViewer — Lecture arrêtée ⏹️")

    def play_next_image(self):
        if not self.play_mode or not self.image_list:
            return
        self.afficher_image_suivante()
        self.after(self.diaporama_intervalle, self.play_next_image)


    def changer_vitesse_diaporama(self, event):
        if event.char.isdigit():
            chiffre = int(event.char)
            if 1 <= chiffre <= 9:
                self.diaporama_intervalle = chiffre * 1000
                self.title(f"PicViewer — Vitesse : {chiffre} seconde(s) par image")

    def toggle_random_play(self, event=None):
        self.random_play = not self.random_play
        mode = "aléatoire" if self.random_play else "séquentiel"
        self.title(f"PicViewer — Mode {mode}")

    def add_current_to_sublist(self, event=None):
        if not self.image_list or self.current_index == -1:
            return
        current_path = self.image_list[self.current_index]
        if current_path not in self.sub_list:
            self.sub_list.append(current_path)
            self.title(f"PicViewer — Ajouté à la sublist ({len(self.sub_list)} image(s))")

    def toggle_sublist_playback(self, event=None):
        if not self.sub_list:
            self.title("PicViewer — Sublist vide")
            return

        self.sub_list_playback = not self.sub_list_playback

        if self.sub_list_playback:
            self.image_list = self.sub_list
            self.current_index = 0
            self.title("PicViewer — Mode sublist activé 🌟")
        else:
            # Recharger les images du dossier actuel
            if self.original_image:
                folder = Path(self.image_list[0]).parent
                extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
                self.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
                current_path = self.image_list[0]
                self.current_index = self.image_list.index(current_path)
                self.title("PicViewer — Mode normal restauré 📂")
        
        self.charger_image_depuis_index()



    


if __name__ == "__main__":
    app = PicViewer()
    app.mainloop()
