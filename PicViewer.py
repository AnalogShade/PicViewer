#PicViewer.py

from tkinterdnd2 import TkinterDnD, DND_FILES
import tkinter as tk
from liste import Liste

from pathlib import Path
from image_handler import ImageHandler

class PicViewer(TkinterDnD.Tk):
    def __init__(self):
        super().__init__()
        self.configurer_fenetre()
        self.creer_canvas()
        self.afficher_texte_hint()
        self.configurer_drag_and_drop()
        self.initialiser_variables()
        self.configurer_raccourcis()

    def configurer_fenetre(self):
        self.title("PicViewer — glisse une image ici 🖼️")
        self.minsize(500, 350)
        self.configure(bg="#000")      

    def creer_canvas(self):
        self.canvas = tk.Canvas(self, bg="#000", highlightthickness=0, cursor="none")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.on_resize)

    def afficher_texte_hint(self):
        self.hint_id = self.canvas.create_text(
            0, 0,
            text="Glisse une image ici",
            fill="#888",
            font=("Segoe UI", 18),
            anchor="center"
        )

    def center_hint(self, *_):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        self.canvas.coords(self.hint_id, w / 2, h / 2)
        
    def configurer_drag_and_drop(self):
        self.canvas.drop_target_register(DND_FILES)
        self.canvas.dnd_bind("<<Drop>>", self.on_drop)
        self.after(50, self.center_hint)

    def initialiser_variables(self):
        self.delai_min = 100
        self.fullscreen = False
        self.image_id = None
        self.liste = Liste()
        self.image = ImageHandler()
        self.inversion_colors_active = False

    def configurer_raccourcis(self):
        self.bind("<Return>", self.toggle_fullscreen)
        self.bind("<Left>", self.afficher_image_précédente)
        self.bind("<Right>", self.afficher_image_suivante)
        self.bind("<space>", self.toggle_play_mode)
        self.bind("<Key>", self.changer_vitesse_diaporama)
        self.canvas.bind("<Double-Button-1>", self.toggle_fullscreen)
        self.bind("<Escape>", self.toggle_fullscreen)
        self.bind("<plus>", self.accelerer)
        self.bind("<minus>", self.ralentir)

        #gérer les lettres du clavier
        self.bind("r", self.toggle_random_play)
        self.bind("R", self.toggle_random_play)
        self.bind("a", self.add_current_to_sublist)
        self.bind("A", self.add_current_to_sublist)
        self.bind("l", self.toggle_sublist_playback)
        self.bind("L", self.toggle_sublist_playback)
        self.bind("i", self.touche_inverser)
        self.bind("I", self.touche_inverser)

    def on_drop(self, event):
        if not self.liste.set_path(event.data):
            self.title("PicViewer — fichier introuvable")
            return

        path = self.liste.path

        try:
            self.image.charger(path)
        except Exception as e:
            self.title(f"PicViewer — Erreur: {e}")
            return

        self.title(f"PicViewer — {path.name}")

        if self.hint_id is not None:
            self.canvas.delete(self.hint_id)
            self.hint_id = None

        folder = path.parent
        extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
        self.liste.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
        self.liste.current_index = self.liste.image_list.index(path)
        self.liste.previous_index = (self.liste.current_index - 1) % len(self.liste.image_list)

        self.render_fit()

    def on_resize(self, event):
        if self.hint_id is not None:
            self.center_hint()
        if self.image.original is not None:
            self.render_fit()

    def render_fit(self):
        self.canvas.delete(self.image_id)
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        tk_image = self.image.redimensionner(cw, ch)

        self.image_id = self.canvas.create_image(
            cw // 2, ch // 2,
            image=tk_image,
            anchor="center"
        )

    def toggle_fullscreen(self, event=None):
        if event and event.keysym == "Escape":
            if self.fullscreen:
                self.fullscreen = False
                self.attributes("-fullscreen", False)
            return
        self.fullscreen = not self.fullscreen
        self.attributes("-fullscreen", self.fullscreen)

    def charger_image_depuis_index(self):
        path = self.liste.image_list[self.liste.current_index]
        try:
            self.image.charger(path)
            self.title(f"PicViewer — {path.name}")
            self.render_fit()
        except Exception as e:
            self.title(f"Erreur : {e}")

    #Méthodes de classe        
    def afficher_image_suivante(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.previous_index = self.liste.current_index
        self.liste.current_index = self.liste.get_next_index()
        self.charger_image_courante()
        

    def afficher_image_précédente(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.current_index = self.liste.get_previous_index()
        self.charger_image_courante()

    def toggle_play_mode(self, event=None):
        self.liste.play_mode = not self.liste.play_mode
        if self.liste.play_mode:
            self.title("PicViewer — Lecture en cours ▶️")
            self.play_next_image()
        else:
            self.title("PicViewer — Lecture arrêtée ⏹️")

    def play_next_image(self):
        if not self.liste.play_mode or not self.liste.image_list:
            return
        self.afficher_image_suivante()
        self.after(self.liste.diaporama_intervalle, self.play_next_image)

    def accelerer(self, event=None):
        if self.liste.diaporama_intervalle > self.delai_min:
            self.liste.diaporama_intervalle -= 100
            print(f"Vitesse augmentée. Nouveau délai : {self.liste.diaporama_intervalle} ms")

    def ralentir(self, event=None):
        self.liste.diaporama_intervalle += 100
        print(f"Vitesse diminuée. Nouveau délai : {self.liste.diaporama_intervalle} ms")

    def changer_vitesse_diaporama(self, event):
        if event.char.isdigit():
            chiffre = int(event.char)
            if 1 <= chiffre <= 9:
                self.liste.diaporama_intervalle = chiffre * 1000
                self.title(f"PicViewer — Vitesse : {chiffre} seconde(s) par image")

    def toggle_random_play(self, event=None):
        self.liste.random_play = not self.liste.random_play
        mode = "aléatoire" if self.liste.random_play else "séquentiel"
        self.title(f"PicViewer — Mode {mode}")

    def add_current_to_sublist(self, event=None):
        if not self.liste.image_list or self.liste.current_index == -1:
            return
        current_path = self.liste.image_list[self.liste.current_index]
        if current_path not in self.liste.sub_list:
            self.liste.sub_list.append(current_path)
            self.title(f"PicViewer — Ajouté à la sublist ({len(self.liste.sub_list)} image(s))")

    def toggle_sublist_playback(self, event=None):
        if not self.liste.sub_list:
            self.title("PicViewer — Sublist vide")
            return

        self.liste.sub_list_playback = not self.liste.sub_list_playback

        if self.liste.sub_list_playback:
            self.liste.image_list = self.liste.sub_list
            self.liste.current_index = 0
            self.title("PicViewer — Mode sublist activé 🌟")
            self.charger_image_courante()
        else:
            # Recharger les images du dossier actuel
            path = self.liste.get_current_path()
            if path:
                folder = Path(path).parent
                extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
                self.liste.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
                self.liste.current_index = self.liste.image_list.index(path)
                self.title("PicViewer — Mode normal restauré 📂")
                self.charger_image_courante()
                
    def charger_image_courante(self):
        path = self.liste.get_current_path()
        if not path:
            return
        try:
            self.image.charger(path)
            if self.inversion_colors_active:
                self.image.invert_colors()
            self.title(f"PicViewer — {path.name}")
            self.render_fit()
        except Exception as e:
            self.title(f"Erreur : {e}")

    def touche_inverser(self, event=None):
        self.inversion_colors_active = not self.inversion_colors_active
        self.image.invert_colors()
        self.render_fit()

if __name__ == "__main__":
    app = PicViewer()
    app.mainloop()