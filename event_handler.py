
from tkinterdnd2 import DND_FILES
import time
from image_cache import ImageCache

class EventHandler:
    def __init__(self, root, ui, image_handler, liste):
        self.root = root
        self.ui = ui
        self.ih = image_handler
        self.liste = liste
        self.play_after_id = None
        self.play_elapsed = 0        # temps écoulé (ms) depuis le début du compteur
        self.play_start_time = None  # timestamp du début du cycle courant
        self.sync_press_ns = None         # timestamp haute résolution quand S est enfoncée
        self.sync_title_after_id = None   # id du after pour l'affichage live
        self.interrupt_play = False
        self._main_backup = None
        self._main_backup_current = None
        self.ping_pong_active = False   # mode Ping-Pong (toggle avec KP_Divide)
        # --- cache d'images en mémoire ---
        self.cache = ImageCache(max_items=100000)  # ajuste si tu as beaucoup de RAM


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
        self.root.bind("a", self.on_press_a)
        self.root.bind("A", self.on_press_a)
        self.root.bind("l", self.toggle_sublist_playback)
        self.root.bind("L", self.toggle_sublist_playback)
        self.root.bind("i", self.touche_inverser)
        self.root.bind("I", self.touche_inverser)
        self.root.bind("x", self.vider_liste)
        self.root.bind("X", self.vider_liste)
        self.root.bind("h", self.toggle_keyboard_shortcuts)
        self.root.bind("H", self.toggle_keyboard_shortcuts)
        self.root.bind("<KeyRelease-Shift_L>", self.toggle_reverse_flag)
        self.root.bind("<KeyRelease-Shift_R>", self.toggle_reverse_flag)
        # --- Ping-Pong (touche Slash du pavé numérique + fallback) ---
        self.root.bind("<KP_Divide>", self.toggle_ping_pong)  # cas standard
        self.root.bind("/", self.toggle_ping_pong)            # au cas où le keypad renvoie "/"
        self.root.bind_all("<KeyPress>", self._global_key_router)  # filet de sécurité

        # Tap-tempo / sync sur la touche S
        self.root.bind("<KeyPress-s>", self._sync_start)
        self.root.bind("<KeyRelease-s>", self._sync_stop)
        self.root.bind("<KeyPress-S>", self._sync_start)
        self.root.bind("<KeyRelease-S>", self._sync_stop)

        # support molette souris (Windows/macOS via MouseWheel, Linux via Button-4/5)
        try:
            # lier la molette seulement au canvas pour éviter les doublons
            self.ui.canvas.bind("<MouseWheel>", self.on_mouse_wheel)
        except Exception:
            pass

        try:
            # Linux X11
            self.ui.canvas.bind("<Button-4>", self.on_mouse_wheel)
            self.ui.canvas.bind("<Button-5>", self.on_mouse_wheel)
        except Exception:
            pass

    def toggle_keyboard_shortcuts(self, event=None):
        """
        Dispatcher : demande à l'UI de basculer l'overlay des raccourcis clavier.
        """
        try:
            self.ui.toggle_shortcuts_overlay()
        except Exception:
            pass
        

    def _configurer_drag_and_drop(self):
        self.ui.canvas.drop_target_register(DND_FILES)
        self.ui.canvas.dnd_bind("<<Drop>>", self.on_drop)
        self.ui.canvas.after(50, self.ui._center_hint)

    def toggle_ping_pong(self, event=None):
        self.ping_pong_active = not self.ping_pong_active
        state = "activé 🔁" if self.ping_pong_active else "désactivé"
        self.root.title(f"PicDj — Ping-pong {state}")
        if getattr(self.liste, "play_mode", False):
            self._reset_play_timer()
        return "break"



    def on_press_a(self, event=None):
        """
        Dispatcher pour la touche A :
        - si on est en lecture de la sublist -> supprimer l'élément courant de la sublist
        - sinon -> ajouter l'élément courant à la sublist
        """
        if getattr(self.liste, "sub_list_playback", False):
            self.remove_current_from_sublist()
        else:
            self.add_current_to_sublist()

    def remove_current_from_sublist(self, event=None):
        """
        Supprime l'image courante de la sublist (sans toucher au disque),
        puis affiche immédiatement la suivante dans la sublist. Si la sublist devient vide,
        on restaure la liste principale et on se positionne sur l'élément *suivant* dans la liste principale.
        """
        # sécurité : rien à faire si pas d'images ou index invalide
        if not getattr(self.liste, "image_list", None) or self.liste.current_index == -1:
            return

        # snapshot de l'index et du chemin courant (stable même si on modifie les listes)
        idx = int(self.liste.current_index)
        try:
            current_path = self.liste.image_list[idx]
        except Exception:
            # fallback si l'index est invalide
            try:
                current_path = self.liste.image_list[0]
                idx = 0
            except Exception:
                return

        # retirer du modèle sub_list si présent
        if getattr(self.liste, "sub_list", None):
            try:
                if current_path in self.liste.sub_list:
                    self.liste.sub_list.remove(current_path)
            except Exception:
                pass

        # retirer aussi de la vue image_list (qui, en playback sublist, reflète sub_list)
        try:
            if 0 <= idx < len(self.liste.image_list) and self.liste.image_list[idx] == current_path:
                del self.liste.image_list[idx]
            else:
                # tentative défensive : retirer par valeur si présent
                if current_path in self.liste.image_list:
                    self.liste.image_list.remove(current_path)
        except Exception:
            # si suppression échoue, on tente un nettoyage par valeur
            try:
                if current_path in self.liste.image_list:
                    self.liste.image_list.remove(current_path)
            except Exception:
                pass

        # Annuler tout timer courant (évite callbacks sur état obsolète)
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # Si la sublist est maintenant vide -> restaurer la liste principale sauvegardée
        if not getattr(self.liste, "sub_list", None):
            self.liste.sub_list_playback = False

            # Annuler tout timer courant (évite callbacks sur état obsolète)
            if getattr(self, "play_after_id", None) is not None:
                try:
                    self.root.after_cancel(self.play_after_id)
                except Exception:
                    pass
                self.play_after_id = None

            # Restaurer exactement la liste principale sauvegardée
            restored = self._main_backup if self._main_backup is not None else []
            self.liste.image_list = list(restored)

            # Choisir comme nouvel index l’élément *suivant* dans la liste principale (si possible)
            # 1) cible préférée = l’élément après current_path dans la main list
            # 2) sinon = l’ancienne image principale sauvegardée
            # 3) sinon = début de liste
            target_next = None
            if current_path and self.liste.image_list and current_path in self.liste.image_list:
                idx_in_main = self.liste.image_list.index(current_path)
                target_next = self.liste.image_list[(idx_in_main + 1) % len(self.liste.image_list)]

            candidate = target_next or self._main_backup_current
            if candidate in self.liste.image_list:
                self.liste.current_index = self.liste.image_list.index(candidate)
            else:
                self.liste.current_index = 0 if self.liste.image_list else -1

            # cleanup du backup
            self._main_backup = None
            self._main_backup_current = None

            # previous_index cohérent
            if self.liste.image_list and self.liste.current_index != -1:
                self.liste.previous_index = (self.liste.current_index - 1) % len(self.liste.image_list)
            else:
                self.liste.previous_index = -1

            # afficher immédiatement
            if self.liste.current_index != -1:
                self.root.charger_image_courante()
                if getattr(self.liste, "play_mode", False):
                    try:
                        self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
                    except Exception:
                        self.play_after_id = None
            else:
                self.ui.render_fit()

            self.root.title("PicDj — Mode normal restauré 📂")
            return


        # --- Sinon, il reste des éléments dans la sublist : afficher la suivante immédiatement
        if self.liste.image_list:
            try:
                new_idx = idx if idx < len(self.liste.image_list) else 0
            except Exception:
                new_idx = 0
            self.liste.current_index = new_idx
            # previous_index cohérent
            try:
                self.liste.previous_index = (self.liste.current_index - 1) % len(self.liste.image_list)
            except Exception:
                self.liste.previous_index = -1

            # afficher l'image suivante immédiatement
            self.root.charger_image_courante()
            self.root.title(f"PicDj — Sublist ({len(self.liste.sub_list)} image(s))")

            # si on est en lecture, re-planifier depuis zéro (compteur réinitialisé)
            if getattr(self.liste, "play_mode", False):
                try:
                    self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
                except Exception:
                    self.play_after_id = None
        else:
            # Sécurité : si image_list vide mais sub_list non vide (rare), resynchroniser
            if getattr(self.liste, "sub_list", None):
                self.liste.image_list = list(self.liste.sub_list)
                self.liste.current_index = 0
                self.liste.previous_index = -1
                self.root.charger_image_courante()
                self.root.title(f"PicDj — Sublist ({len(self.liste.sub_list)} image(s))")
            else:
                # état de défaillance pris en charge
                self.root.title("PicDj — Sublist vide")
                self.ui.render_fit()

    def _global_key_router(self, event):
        """
        Filet de sécurité pour capter la touche Slash du pavé numérique,
        même si le layout/OS renvoie un keysym inattendu.
        """
        try:
            ks = getattr(event, "keysym", "") or ""
            ch = getattr(event, "char", "") or ""
            kc = int(getattr(event, "keycode", 0) or 0)

            # Variantes usuelles :
            # - Windows: keysym "KP_Divide", keycode 111 (VK_DIVIDE)
            # - Linux/X11: keysym "KP_Divide", parfois keycode 106
            # - Certains layouts renvoient simplement "/" (slash)
            if ks in ("KP_Divide", "KP_Slash", "slash") or ch == "/" or kc in (111, 106):
                return self.toggle_ping_pong(event)
        except Exception:
            pass
        # Laisser passer pour les autres touches
        return None


    def _focus_app(self):
        """
        Forcer la fenêtre de l'application à prendre le focus / remonter devant.
        Méthode défensive : compatible Windows / Linux / macOS autant que possible.
        """
        try:
            self.root.lift()
        except Exception:
            pass

        # petit hack topmost temporaire (utile sur Windows)
        try:
            self.root.attributes('-topmost', True)
            # retirer le topmost après un court délai
            self.root.after(50, lambda: self.root.attributes('-topmost', False))
        except Exception:
            pass

        # forcer le focus (défensif)
        try:
            self.root.focus_force()
        except Exception:
            pass

        try:
            self.ui.canvas.focus_set()
        except Exception:
            pass

    def _reset_play_timer(self):
        """
        Si la lecture est active, annule le timer courant et le re-planifie
        à partir de zéro (diaporama_intervalle).
        """
        if not self.liste.play_mode:
            return
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None
        try:
            self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
        except Exception:
            self.play_after_id = None

    def touche_inverser(self, event=None):
        self.root.inversion_colors_active = not self.root.inversion_colors_active
        self.ih.invert_colors()
        self.ui.render_fit()

    def on_mouse_wheel(self, event):
        """
        Change d'image avec la molette :
        - molette vers le bas  -> image suivante
        - molette vers le haut -> image précédente
        Fonctionne sur Windows, macOS et Linux (X11).
        """
        try:
            # 1) Windows / macOS : event.delta (souvent ±120 multiples)
            delta = getattr(event, "delta", None)
            if delta is not None and delta != 0:
                # Normaliser : sur Windows delta positif => wheel up
                if delta < 0:
                    self.afficher_image_suivante()
                else:
                    self.afficher_image_précédente()
                return

            # 2) Linux X11 : event.num == 4 (up) / 5 (down)
            num = getattr(event, "num", None)
            if num is not None:
                if num == 5:
                    self.afficher_image_suivante()
                elif num == 4:
                    self.afficher_image_précédente()
                return

            # 3) Fallback défensif : si on tombe ici, essayer delta signé
            if delta is not None:
                if delta < 0:
                    self.afficher_image_suivante()
                elif delta > 0:
                    self.afficher_image_précédente()
        except Exception:
            # ne pas faire planter l'application pour un événement inattendu
            pass


    def afficher_image_suivante(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.previous_index = self.liste.current_index
        self.liste.current_index = self.liste.get_next_index()
        self.root.charger_image_courante()
        self._reset_play_timer()

    def afficher_image_précédente(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.current_index = self.liste.get_previous_index()
        self.root.charger_image_courante()
        self._reset_play_timer()

    def toggle_play_mode(self, event=None):
        self.liste.play_mode = not self.liste.play_mode
        if self.liste.play_mode:
            self.root.title("PicDj — Lecture en cours ▶️")
            # remettre le compteur à zéro et mémoriser le timestamp de départ
            self.play_elapsed = 0
            self.play_start_time = time.time()

            # annuler un timer précédent (défensif)
            if getattr(self, "play_after_id", None) is not None:
                try:
                    self.root.after_cancel(self.play_after_id)
                except Exception:
                    pass
                self.play_after_id = None

            # planifier la première transition après un intervalle complet
            try:
                self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
            except Exception:
                self.play_after_id = None
        else:
            self.root.title("PicDj — Lecture arrêtée ⏹️")
            if self.play_after_id is not None:
                try:
                    self.root.after_cancel(self.play_after_id)
                except Exception:
                    pass
                self.play_after_id = None

    def toggle_reverse_flag(self, event=None):
        """
        Shift (seul) : bascule le sens de lecture auto.
        Ne démarre/arrête rien : si ça joue, on redémarre juste le timer pour
        prendre en compte le nouveau sens au prochain tick.
        """
        try:
            self.liste.reverse_play = not getattr(self.liste, "reverse_play", False)
            if self.liste.reverse_play:
                self.root.title("PicDj — Lecture inversée ◀️")
            else:
                self.root.title("PicDj — Lecture normale ▶️")
            # si on est en lecture, on repart le timer proprement
            if getattr(self.liste, "play_mode", False):
                self._reset_play_timer()
        except Exception:
            pass
        return "break"



    def play_next_image(self):
        # Annuler tout timer existant (défensif)
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # Si pas de lecture ou pas d'images, rien à faire
        if not self.liste.play_mode or not self.liste.image_list:
            return

        n = len(self.liste.image_list)
        if n == 0:
            return

        try:
            cur = int(self.liste.current_index)
        except Exception:
            cur = 0

        if self.ping_pong_active:
            # Rebond aux bornes sans wrap %
            if not getattr(self.liste, "reverse_play", False) and cur >= n - 1 and n > 1:
                self.liste.reverse_play = True
            elif getattr(self.liste, "reverse_play", False) and cur <= 0 and n > 1:
                self.liste.reverse_play = False

            step = -1 if getattr(self.liste, "reverse_play", False) else 1
            nxt = cur + step
            if nxt < 0:
                nxt = 0
            elif nxt >= n:
                nxt = n - 1
        else:
            # Comportement existant
            if getattr(self.liste, "reverse_play", False):
                nxt = (cur - 1) % n
            else:
                self.liste.previous_index = self.liste.current_index
                nxt = self.liste.get_next_index()

        self.liste.previous_index = self.liste.current_index
        self.liste.current_index = nxt
        self.root.charger_image_courante()

        try:
            self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
        except Exception:
            self.play_after_id = None




    def accelerer(self, event=None):
        """
        Accélérer (réduire l’intervalle).
        - Si on est en dessous de 200 ms, on divise par 2.
        - Sinon, on garde le pas fixe de 100 ms (comportement existant).
        Toujours borné à >= 1 ms pour éviter le 0 / négatif.
        """
        cur = int(self.liste.diaporama_intervalle or 0)
        if cur <= 0:
            cur = 1  # sécurité

        if cur < 200:
            new_val = max(1, cur // 2)      # division par 2, jamais < 1
        else:
            new_val = max(1, cur - 100)     # ton pas actuel de 100 ms au-dessus de 200

        # appliquer seulement si ça change
        if new_val != cur:
            self.liste.diaporama_intervalle = new_val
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
        """
        Bascule la lecture de la sublist :
        - si on entre : on remplace image_list par sub_list et on affiche immédiatement ;
        - si on sort  : on annule tout timer, RESTAURE la liste principale sauvegardée et on affiche immédiatement.
        """
        # Si la sublist est vide, on avertit et on s'en va
        if not self.liste.sub_list:
            self.root.title("PicDj — Sublist vide")
            return

        # Inverser l'état de lecture de la sublist
        self.liste.sub_list_playback = not self.liste.sub_list_playback

        # --- Entrer dans la sublist
        if self.liste.sub_list_playback:
            # sauvegarder la liste principale et l’image courante pour restauration exacte
            self._main_backup = list(self.liste.image_list)
            self._main_backup_current = self.liste.get_current_path()

            # copie de sécurité de la sublist
            self.liste.image_list = list(self.liste.sub_list)

            # essayer de conserver la même image affichée si elle est dans la sublist
            current = self.liste.get_current_path()
            if current and current in self.liste.image_list:
                self.liste.current_index = self.liste.image_list.index(current)
            else:
                self.liste.current_index = 0

            self.root.title("PicDj — Mode sublist activé 🌟")
            # afficher tout de suite
            self.root.charger_image_courante()

            # si en lecture, annuler ancien timer puis re-planifier proprement
            if self.liste.play_mode:
                if getattr(self, "play_after_id", None) is not None:
                    try:
                        self.root.after_cancel(self.play_after_id)
                    except Exception:
                        pass
                    self.play_after_id = None
                self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)

            return

        # --- Sortir de la sublist : RESTAURER la liste principale immédiatement
        # annuler tout timer planifié (évite callbacks résiduels)
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # Restaurer exactement la liste principale sauvegardée (append-only friendly)
        restored = self._main_backup if self._main_backup is not None else []
        self.liste.image_list = list(restored)

        # Retrouver l’image où on était (celle affichée dans la sublist si elle existe dans la principale),
        # sinon revenir à l’ancienne image principale sauvegardée, sinon début de liste
        cur = self.liste.get_current_path()
        target = cur if (cur in self.liste.image_list) else self._main_backup_current
        if target in self.liste.image_list:
            self.liste.current_index = self.liste.image_list.index(target)
        else:
            self.liste.current_index = 0 if self.liste.image_list else -1

        # nettoyage du backup
        self._main_backup = None
        self._main_backup_current = None

        # Afficher immédiatement la bonne image principale (si elle existe)
        if self.liste.current_index != -1:
            self.root.charger_image_courante()
        else:
            self.root.title("PicDj — Mode normal restauré 📂")
            return

        # Si on est en lecture, re-planifier depuis zéro (compteur réinitialisé)
        if self.liste.play_mode:
            self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)

        self.root.title("PicDj — Mode normal restauré 📂")




    def on_drop(self, event):
        self._focus_app()
        # tenter d'extraire le path via la logique existante de Liste
        if not self.liste.set_path(event.data):
            self.root.title("PicDj — fichier introuvable")
            return

        path = self.liste.path

        # charger l'image via l'ImageHandler (doit remplir self.ih.original)
        try:
            self.ih.charger(path)
        except Exception as e:
            self.root.title(f"PicDj — Erreur: {e}")
            return

        # afficher le nom dans le titre
        self.root.title(f"PicDj — {path.name}")

        # supprimer le hint si présent
        if self.ui.hint_id is not None:
            try:
                self.ui.canvas.delete(self.ui.hint_id)
            except Exception:
                pass
            self.ui.hint_id = None

        # APPEND-ONLY : ajouter le dossier complet à la fin de la liste principale (sans doublons)
        folder = path.parent
        extensions = [".jpg", ".jpeg", ".png", ".bmp", ".gif"]

        # images triées du dossier déposé
        new_images = sorted([p for p in folder.iterdir() if p.suffix.lower() in extensions], key=lambda x: x.name.lower())

        # set pour éviter les doublons (Path est hashable)
        existing = set(self.liste.image_list)
        to_add = [p for p in new_images if p not in existing]
        self.liste.image_list.extend(to_add)

        # positionner current_index sur le fichier déposé:
        #  - s'il était déjà présent, on pointe vers son index existant
        #  - sinon, il vient d'être ajouté: on retrouve son index dans la liste
        try:
            self.liste.current_index = self.liste.image_list.index(path)
        except ValueError:
            # ultra improbable si le fichier n’est pas listable (garde-fou)
            self.liste.current_index = (len(self.liste.image_list) - 1) if self.liste.image_list else -1

        # 🔧 RESYNC: très important pour éviter le saut bizarre au premier "Précédent"
        self.liste.previous_index = self.liste.current_index

        # Annuler tout timer en cours (éventuel diaporama existant)
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # afficher immédiatement l'image courante (celle que tu as déposée)
        # (PicDj.charger_image_courante / UI.render_fit gèrent l'affichage proprement)
        try:
            # si tu veux utiliser la méthode centrale du root (PicDj) :
            self.root.charger_image_courante()
        except Exception:
            # fallback : faire comme avant (charger via ih + render_fit)
            try:
                self.ih.charger(path)
                self.ui.render_fit()
            except Exception:
                pass

        # si on est en mode lecture, re-planifier la suite à partir de cette image
        if self.liste.play_mode:
            # on planifie un nouveau timer démarrant à zéro (compteur réinitialisé)
            try:
                self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
            except Exception:
                self.play_after_id = None



    def on_resize(self, event):
        if self.ui.hint_id is not None:
            self.ui._center_hint()
        if self.ih.original is not None:
            self.ui.render_fit()

    def vider_liste(self, event=None):
        """
        Vider complètement la liste d'images et réinitialiser l'état
        pour que le prochain glisser-déposer parte d'une base propre.
        """
        # Annuler tout timer en cours
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # Vider la liste principale et la sublist
        try:
            self.liste.image_list = []
        except Exception:
            self.liste.image_list = []

        try:
            self.liste.sub_list = []
        except Exception:
            # si l'attribut n'existe pas, on l'ajoute juste au cas où
            setattr(self.liste, "sub_list", [])

        # Réinitialiser les indices et le path courant
        try:
            self.liste.current_index = -1
        except Exception:
            setattr(self.liste, "current_index", -1)

        try:
            self.liste.previous_index = -1
        except Exception:
            setattr(self.liste, "previous_index", -1)

        # Réinitialiser l'objet path (si présent)
        try:
            self.liste.path = None
        except Exception:
            setattr(self.liste, "path", None)

        # Vider l'image chargée dans l'ImageHandler pour forcer un rendu "vide"
        try:
            self.ih.original = None
        except Exception:
            pass
        try:
            self.ih.tk = None
        except Exception:
            pass

        # Mettre le titre et faire le rendu (UI affichera le hint)
        self.root.title("PicDj — Liste vidée")
        try:
            self.ui.render_fit()
        except Exception:
            # fallback décent : centrer le hint si disponible
            try:
                if getattr(self.ui, "hint_id", None) is not None:
                    self.ui._center_hint()
            except Exception:
                pass

    def _sync_start(self, event=None):
        """
        Démarre la mesure quand S est enfoncée.
        Affiche en direct la durée dans le titre tant que la touche est tenue.
        """
        try:
            import time as _t
            # ignorer auto-repeat : on ne prend que le premier press tant qu'on n'a pas vu de release
            if self.sync_press_ns is None:
                self.sync_press_ns = _t.perf_counter_ns()
                # lancer un petit ticker pour le feedback visuel
                self._tick_sync_title()
        except Exception:
            pass

    def _tick_sync_title(self):
        """
        Met à jour le titre avec la durée courante pendant que S est tenue.
        """
        if self.sync_press_ns is None:
            # plus rien à afficher
            self.sync_title_after_id = None
            return
        try:
            import time as _t
            elapsed_ms = int((_t.perf_counter_ns() - self.sync_press_ns) / 1_000_000)
            self.root.title(f"PicDj — Sync S… {elapsed_ms} ms")
        except Exception:
            pass
        # replanifier un tick
        try:
            self.sync_title_after_id = self.root.after(50, self._tick_sync_title)
        except Exception:
            self.sync_title_after_id = None

    def _cancel_sync_title(self):
        """Annule le ticker d'affichage si présent."""
        if getattr(self, "sync_title_after_id", None) is not None:
            try:
                self.root.after_cancel(self.sync_title_after_id)
            except Exception:
                pass
            self.sync_title_after_id = None

    def _sync_stop(self, event=None):
        """
        À la relâche de S : calcule la durée tenue et applique
        cette valeur (en ms) à la vitesse du diaporama.
        """
        if self.sync_press_ns is None:
            return
        try:
            import time as _t
            dur_ms = int((_t.perf_counter_ns() - self.sync_press_ns) / 1_000_000)
        except Exception:
            dur_ms = self.liste.diaporama_intervalle
        finally:
            self.sync_press_ns = None
            self._cancel_sync_title()

        # bornes raisonnables
        try:
            min_ms = max(1, int(getattr(self.root, "delai_min", 100)))
        except Exception:
            min_ms = 100
        # tu peux ajouter un plafond si tu veux (ex.: 120000 ms = 2 min)
        max_ms = 600000  # 10 minutes, pour éviter les accidents
        dur_ms = max(min_ms, min(dur_ms, max_ms))

        # appliquer la nouvelle vitesse
        try:
            self.liste.diaporama_intervalle = dur_ms
            self.root.title(f"PicDj — Vitesse : {dur_ms} ms par image")
            # si la lecture est active, repartir le timer à zéro proprement
            self._reset_play_timer()
        except Exception:
            pass

    