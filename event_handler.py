
from tkinterdnd2 import DND_FILES
from pathlib import Path

class EventHandler:
    def __init__(self, root, ui, image_handler, liste):
        self.root = root
        self.ui = ui
        self.ih = image_handler
        self.liste = liste
        self._configurer_drag_and_drop()

    def connect_events(self):
        self.root.bind("<Return>", self.ui.toggle_fullscreen)
        self.root.bind("<Double-Button-1>", self.ui.toggle_fullscreen)
        self.root.bind("<Escape>", self.ui.toggle_fullscreen)

        self.root.bind("<Left>", self.afficher_image_précédente)
        self.root.bind("<Right>", self.afficher_image_suivante)
        self.root.bind("<space>", self.toggle_play_mode)
        self.root.bind("<Key>", self.changer_vitesse_diaporama)
        
        
        self.root.bind("<plus>", self.accelerer)
        self.root.bind("<minus>", self.ralentir)
        self.ui.canvas.bind("<Configure>", self.on_resize)

        #gérer les lettres du clavier
        self.root.bind("r", self.toggle_random_play)
        self.root.bind("R", self.toggle_random_play)
        self.root.bind("a", self.add_current_to_sublist)
        self.root.bind("A", self.add_current_to_sublist)
        self.root.bind("l", self.toggle_sublist_playback)
        self.root.bind("L", self.toggle_sublist_playback)
        self.root.bind("i", self.touche_inverser)
        self.root.bind("I", self.touche_inverser)
        

    def _configurer_drag_and_drop(self):
        self.ui.canvas.drop_target_register(DND_FILES)
        self.ui.canvas.dnd_bind("<<Drop>>", self.on_drop)
        self.ui.canvas.after(50, self.ui._center_hint)

    def touche_inverser(self, event=None):
        self.root.inversion_colors_active = not self.root.inversion_colors_active
        self.ih.invert_colors()
        self.ui.render_fit()

    def afficher_image_suivante(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.previous_index = self.liste.current_index
        self.liste.current_index = self.liste.get_next_index()
        self.root.charger_image_courante()
        

    def afficher_image_précédente(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.current_index = self.liste.get_previous_index()
        self.root.charger_image_courante()

    def toggle_play_mode(self, event=None):
        self.liste.play_mode = not self.liste.play_mode
        if self.liste.play_mode:
            self.root.title("PicDj — Lecture en cours ▶️")
            self.play_next_image()
        else:
            self.root.title("PicDj — Lecture arrêtée ⏹️")

    def play_next_image(self):
        if not self.liste.play_mode or not self.liste.image_list:
            return
        self.afficher_image_suivante()
        self.root.after(self.liste.diaporama_intervalle, self.play_next_image)

    def accelerer(self, event=None):
        if self.liste.diaporama_intervalle > self.root.delai_min:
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
                self.root.title(f"PicDj — Vitesse : {chiffre} seconde(s) par image")

    def toggle_random_play(self, event=None):
        self.liste.random_play = not self.liste.random_play
        mode = "aléatoire" if self.liste.random_play else "séquentiel"
        self.root.title(f"PicDj — Mode {mode}")

    def add_current_to_sublist(self, event=None):
        if not self.liste.image_list or self.liste.current_index == -1:
            return
        current_path = self.liste.image_list[self.liste.current_index]
        if current_path not in self.liste.sub_list:
            self.liste.sub_list.append(current_path)
            self.root.title(f"PicDj — Ajouté à la sublist ({len(self.liste.sub_list)} image(s))")

    def toggle_sublist_playback(self, event=None):
        if not self.liste.sub_list:
            self.root.title("PicDj — Sublist vide")
            return

        self.liste.sub_list_playback = not self.liste.sub_list_playback

        if self.liste.sub_list_playback:
            self.liste.image_list = self.liste.sub_list
            self.liste.current_index = 0
            self.root.title("PicDj — Mode sublist activé 🌟")
            self.root.charger_image_courante()
        else:
            # Recharger les images du dossier actuel
            path = self.liste.get_current_path()
            if path:
                folder = Path(path).parent
                extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
                self.liste.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
                self.liste.current_index = self.liste.image_list.index(path)
                self.root.title("PicDj — Mode normal restauré 📂")
                self.root.charger_image_courante()

    def on_drop(self, event):
        if not self.liste.set_path(event.data):
            self.root.title("PicDj — fichier introuvable")
            return

        path = self.liste.path

        try:
            self.ih.charger(path)
        except Exception as e:
            self.root.title(f"PicDj — Erreur: {e}")
            return

        self.root.title(f"PicDj — {path.name}")

        if self.ui.hint_id is not None:
            self.ui.canvas.delete(self.ui.hint_id)
            self.ui.hint_id = None

        folder = path.parent
        extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]
        self.liste.image_list = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions])
        self.liste.current_index = self.liste.image_list.index(path)
        self.liste.previous_index = (self.liste.current_index - 1) % len(self.liste.image_list)

        self.ui.render_fit()

    def on_resize(self, event):
        if self.ui.hint_id is not None:
            self.ui._center_hint()
        if self.ih.original is not None:
            self.ui.render_fit()

    