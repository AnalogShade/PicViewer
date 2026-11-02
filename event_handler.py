
import sys
import threading
from tkinterdnd2 import DND_FILES
import time
import json
import os
from datetime import datetime
from urllib.parse import unquote
from pathlib import Path
import shutil
from video_extractor import VideoExtractor
try:
    from audio_bpm_listener import AudioBpmListener
    HAS_AUDIO_BPM = True
except ImportError:
    HAS_AUDIO_BPM = False

class EventHandler:
    def __init__(self, root, ui, image_handler, liste, music_manager=None, vh=None):
        self.root = root
        self.ui = ui
        self.ih = image_handler
        self.liste = liste
        self.music_manager = music_manager
        self.vh = vh
        self.play_after_id = None
        self.play_elapsed = 0        # temps écoulé (ms) depuis le début du compteur
        self.play_start_time = None  # timestamp du début du cycle courant
        self.sync_press_ns = None         # timestamp haute résolution quand S est enfoncée
        self.sync_title_after_id = None   # id du after pour l'affichage live
        self.interrupt_play = False
        self._main_backup = None
        self._main_backup_current = None
        self.ping_pong_active = False   # mode Ping-Pong (toggle avec KP_Divide)
        self._pre_ping_pong_reverse = None # sauvegarde du sens avant Ping-Pong
        self._last_wheel_time = 0.0

        # --- Sync Audio Tempo ---
        self.audio_sync_active = False
        self.audio_sync_multiplier = 1.0
        self.last_audio_bpm = 0.0
        self.last_audio_base_interval = 0
        self.audio_bpm_listener = None
        if HAS_AUDIO_BPM:
            try:
                self.audio_bpm_listener = AudioBpmListener(callback_on_bpm_update=self._on_audio_bpm_update)
            except Exception as e:
                print(f"[EventHandler] Erreur lors de l'initialisation d'AudioBpmListener: {e}")

        # --- Boucles vidéo (pavé num) ---
        self.loop_recording = False          # armé par KP_0
        self.loop_record_key = None          # touche 1..9 en cours d’enreg
        self.loop_start_index = None         # index début (images)
        self.video_loop_start_time = None    # timestamp début (vidéos)
        # 1..9 -> dict(...)
        self.loop_bindings = {}
        self.active_loop_key = None          # touche active (1..9) si une boucle joue
        self._interval_backup = None         # pour restaurer la vitesse globale
        self._main_interval_ms = int(getattr(self.liste, "diaporama_intervalle", 2000) or 2000)
        self.all_loops_active = False       # mode "Toutes les boucles" (toggle avec *)

        # --- Extraction vidéo ---
        # --- Collections persistantes (Photoshoots d'images uniquement) ---
        self.collection_recording = False    # armé par Ctrl + KP_0 (ou Ctrl + 0)
        self.collection_start_index = None   # index de la 1re image lors de la création
        self.collections_db = {}             # col_id -> {"id": col_id, "paths": [...], "interval_ms": int, "created_at": str}
        self.image_to_collection = {}        # norm_path -> col_id
        self.prefix_to_collection = {}       # photoshoot_prefix -> {"col_id": col_id, "count": int}
        self._last_kp_action_ts = 0.0        # anti-rebond pour éviter un double déclenchement Tkinter
        self._load_collections_from_disk()

        self.video_extractor = VideoExtractor(self.root, self.ui, self.liste)

        self._configurer_drag_and_drop()

    def connect_events(self):
        self.root.bind("<Return>", self.ui.toggle_fullscreen)
        self.root.bind("<Double-Button-1>", self.ui.toggle_fullscreen)
        self.root.bind("<Escape>", self.ui.toggle_fullscreen)

        self.root.bind("<Left>", self.afficher_image_précédente)
        self.root.bind("<Right>", self.afficher_image_suivante)
        self.root.bind("<Tab>", self.afficher_image_suivante)
        self.root.bind_all("<Tab>", self.afficher_image_suivante)
        self.root.bind_all("<Shift-Tab>", self.afficher_image_précédente)
        self.root.bind_all("<ISO_Left_Tab>", self.afficher_image_précédente)
        self.root.bind("<space>", self.toggle_play_mode)
        self.root.bind("<Up>", self.monter_volume)
        self.root.bind("<Down>", self.baisser_volume)
        self.root.bind("<Control-Up>", self.monter_volume_video)
        self.root.bind("<Control-Down>", self.baisser_volume_video)
        self.root.bind("<Prior>", lambda e: self.music_manager.play_previous() if getattr(self, "music_manager", None) else None)
        self.root.bind("<Next>", lambda e: self.music_manager.play_next() if getattr(self, "music_manager", None) else None)
        self.root.bind("<Home>", self.aller_au_debut)
        self.root.bind("<End>", self.aller_a_la_fin)
        self.root.bind("<Key>", self.changer_vitesse_diaporama)
        
        
        self.root.bind("<plus>", self.accelerer)
        self.root.bind("<KP_Add>", self.accelerer)
        self.root.bind("+", self.accelerer)
        self.root.bind("=", self.accelerer)
        self.root.bind("<equal>", self.accelerer)

        self.root.bind("<minus>", self.ralentir)
        self.root.bind("<KP_Subtract>", self.ralentir)
        self.root.bind("-", self.ralentir)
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
        self.root.bind("m", self.toggle_mute_musique)
        self.root.bind("M", self.toggle_mute_musique)
        self.root.bind("<Control-m>", self.toggle_mute_video)
        self.root.bind("<Control-M>", self.toggle_mute_video)
        self.root.bind("x", self.vider_liste)
        self.root.bind("X", self.vider_liste)
        self.root.bind("<Control-x>", self.vider_musique)
        self.root.bind("<Control-X>", self.vider_musique)
        self.root.bind("<Control-e>", self.extraire_frames_video_courante)
        self.root.bind("<Control-E>", self.extraire_frames_video_courante)
        self.root.bind("<BackSpace>", self.remove_and_discard_image)
        self.root.bind("<Control-BackSpace>", self.enlever_musique_courante)
        self.root.bind("h", self.toggle_keyboard_shortcuts)
        self.root.bind("H", self.toggle_keyboard_shortcuts)
        self.root.bind("<KeyRelease-Shift_L>", self.toggle_reverse_flag)
        self.root.bind("<KeyRelease-Shift_R>", self.toggle_reverse_flag)

        # --- Ping-Pong (touche Slash du pavé numérique + fallback) ---
        self.root.bind("<KP_Divide>", self.toggle_ping_pong)  # cas standard pavé num
        self.root.bind("<slash>", self.toggle_ping_pong)
        self.root.bind("/", self.toggle_ping_pong)
        self.ui.canvas.bind("<KP_Divide>", self.toggle_ping_pong)
        self.ui.canvas.bind("<slash>", self.toggle_ping_pong)
        self.ui.canvas.bind("/", self.toggle_ping_pong)
        self.root.bind_all("<KeyPress>", self._global_key_router)  # filet de sécurité

        self.root.bind("<Control-s>", self.save_session)
        self.root.bind("<Control-S>", self.save_session)
        self.root.bind("<Control-l>", self.ouvrir_dialogue_compte)
        self.root.bind("<Control-L>", self.ouvrir_dialogue_compte)
        self.root.bind("<Control-Shift-X>", self.vider_musique)
        self.root.bind("<Control-Shift-x>", self.vider_musique)
        # Tap-tempo / sync sur la touche S
        self.root.bind("<KeyPress-s>", self._sync_start)
        self.root.bind("<KeyRelease-s>", self._sync_stop)
        self.root.bind("<KeyPress-S>", self._sync_start)
        self.root.bind("<KeyRelease-S>", self._sync_stop)

        # Sync Audio Tempo (détection automatique du tempo via touche T)
        self.root.bind("t", self.toggle_audio_sync)
        self.root.bind("T", self.toggle_audio_sync)

        # Arrêt de l'extraction vidéo
        self.root.bind("<Control-q>", self.video_extractor.stop_extraction)
        self.root.bind("<Control-Q>", self.video_extractor.stop_extraction)

        # --- Boucles vidéo (KP_0, KP_1..9, KP_Decimal) ---
        self._bind_keypad_video_loops()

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

    def _bind_keypad_video_loops(self):
        # KP_0 : armer enregistrement (NumLock ON/OFF)
        for name in ("<KP_0>", "<KP_Insert>"):
            self.root.bind(name, self._on_kp0_start_record)

        # Ctrl + KP_0 (ou Ctrl + 0) : armer l'enregistrement d'une Collection persistante (images)
        for name in ("<Control-KP_0>", "<Control-KP_Insert>", "<Control-0>", "<Control-KeyPress-0>"):
            self.root.bind(name, self._on_ctrl_kp0_start_collection)

        # KP_1..9 (+ alias NumLock OFF) -> handler commun avec param
        mapping = {
            1: ("<KP_1>", "<KP_End>"),
            2: ("<KP_2>", "<KP_Down>"),
            3: ("<KP_3>", "<KP_Next>"),   # PageDown
            4: ("<KP_4>", "<KP_Left>"),
            5: ("<KP_5>", "<KP_Begin>"),
            6: ("<KP_6>", "<KP_Right>"),
            7: ("<KP_7>", "<KP_Home>"),
            8: ("<KP_8>", "<KP_Up>"),
            9: ("<KP_9>", "<KP_Prior>"),  # PageUp
        }
        for num, names in mapping.items():
            for n in names:
                self.root.bind(n, lambda e, k=num: self._on_kp_digit(k, e))
                ctrl_n = f"<Control-{n.strip('<>')}>"
                self.root.bind(ctrl_n, lambda e, k=num: self._on_ctrl_kp_digit(k, e))
            self.root.bind(f"<Control-KeyPress-{num}>", lambda e, k=num: self._on_ctrl_kp_digit(k, e))

        for name in ("<KP_Decimal>", "<KP_Delete>", "<Control-KP_Decimal>", "<Control-KP_Delete>"):
            self.root.bind(name, self._on_kp_decimal_exit)

        # KP "*" : mode "Toutes les boucles"
        for name in ("<KP_Multiply>", "*"):
            self.root.bind(name, self.toggle_all_loops)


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
        is_vid = self.liste.is_current_video()
        if is_vid and getattr(self, "vh", None):
            is_loop = getattr(self.vh, "loop_entire_video", False) or (self.active_loop_key is not None)
            if not is_loop:
                self.root.title("PicDj — Activez d'abord la boucle vidéo (Touche 0 ou 1..9)")
                return "break"

            new_state = not getattr(self.vh, "ping_pong_active", False)
            self.vh.set_ping_pong(new_state)
            self.ping_pong_active = new_state
            
            state_str = "activé 🔁🏓" if new_state else "désactivé ⏹️"
            self.root.title(f"PicDj — Ping-pong vidéo {state_str}")
            return "break"

        if not self.ping_pong_active:
            # On active : on sauvegarde le sens actuel
            self._pre_ping_pong_reverse = getattr(self.liste, "reverse_play", False)
        else:
            # On désactive : on restaure le sens sauvegardé
            if self._pre_ping_pong_reverse is not None:
                self.liste.reverse_play = self._pre_ping_pong_reverse
                self._pre_ping_pong_reverse = None

        self.ping_pong_active = not self.ping_pong_active
        if getattr(self, "vh", None):
            self.vh.set_ping_pong(self.ping_pong_active)
        
        # Titre dynamique pour refléter l'état
        if self.ping_pong_active:
            state_str = "activé 🔁"
        else:
            direction = "inversée ◀️" if getattr(self.liste, "reverse_play", False) else "normale ▶️"
            state_str = f"désactivé (retour lecture {direction})"
            
        self.root.title(f"PicDj — Ping-pong {state_str}")
        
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
                    self._reset_play_timer()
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
                self._reset_play_timer()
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
        Filet de sécurité global :
        - KP_Divide  -> ping-pong
        - KP_0..9    -> enregistrement/lancement de boucles
        - Ctrl+KP_0..9 -> enregistrement/lancement de collections persistantes
        - KP_Decimal -> quitter la boucle/collection active
        - (fallback) si une boucle/collection est active, '.' ou ',' quittent aussi
        """
        try:
            ks = getattr(event, "keysym", "") or ""
            ch = getattr(event, "char", "") or ""
            kc = int(getattr(event, "keycode", 0) or 0)
            state = int(getattr(event, "state", 0) or 0)
            is_ctrl = bool(state & 0x0004)

            # --- Navigation Tabulation (Tab -> Suivant / Shift+Tab -> Précédent) ---
            if ks == "Tab" or kc == 9:
                return self.afficher_image_suivante(event)
            if ks in ("ISO_Left_Tab", "BackTab"):
                return self.afficher_image_précédente(event)

            # --- Touches Plus / Moins (+ / -) du pavé numérique et clavier principal ---
            if ks in ("KP_Add", "plus", "equal") or ch in ("+", "=") or kc in (107, 187, 61):
                return self.accelerer(event)
            if ks in ("KP_Subtract", "minus", "underscore") or ch in ("-", "_") or kc in (109, 189, 54):
                return self.ralentir(event)

            # --- Slash du pavé numérique ---
            if ks in ("KP_Divide", "KP_Slash", "slash", "division") or ch == "/" or kc in (111, 106, 191):
                return self.toggle_ping_pong(event)

            # --- Sortie boucle/collection via '.' du pavé numérique ---
            # Variantes courantes:
            #  - keysym: KP_Decimal (NumLock ON), KP_Delete (NumLock OFF), KP_Separator (certaines locales ,)
            #  - Windows keycode: 110 (VK_DECIMAL)
            if ks in ("KP_Decimal", "KP_Delete", "KP_Separator") or kc in (110,):
                return self._on_kp_decimal_exit(event)

            # --- Chiffres du pavé num sous forme "KP_1".. "KP_9" OU "KP_0" (+ alias NumLock OFF) ---
            if ks.startswith("KP_"):
                suffix = ks[3:]
                if suffix in ("0", "Insert"):
                    if is_ctrl:
                        return self._on_ctrl_kp0_start_collection(event)
                    return self._on_kp0_start_record(event)
                if suffix.isdigit():
                    d = int(suffix)
                    if 1 <= d <= 9:
                        if is_ctrl:
                            return self._on_ctrl_kp_digit(d, event)
                        return self._on_kp_digit(d, event)
                kp_nav_map = {
                    "End": 1, "Down": 2, "Next": 3,
                    "Left": 4, "Begin": 5, "Clear": 5, "Right": 6,
                    "Home": 7, "Up": 8, "Prior": 9
                }
                if suffix in kp_nav_map:
                    d = kp_nav_map[suffix]
                    if is_ctrl:
                        return self._on_ctrl_kp_digit(d, event)
                    return self._on_kp_digit(d, event)

            # --- Windows: VK_NUMPAD0..9 => 96..105 ---
            if 96 <= kc <= 105:
                d = kc - 96  # 0..9
                if d == 0:
                    if is_ctrl:
                        return self._on_ctrl_kp0_start_collection(event)
                    return self._on_kp0_start_record(event)
                else:
                    if is_ctrl:
                        return self._on_ctrl_kp_digit(d, event)
                    return self._on_kp_digit(d, event)

            # --- Ctrl + Chiffres 0..9 (rangée du haut) -> Collections ---
            if is_ctrl and (48 <= kc <= 57 or (ks.isdigit() and len(ks) == 1)):
                d = (kc - 48) if (48 <= kc <= 57) else int(ks)
                if d == 0:
                    return self._on_ctrl_kp0_start_collection(event)
                elif 1 <= d <= 9:
                    return self._on_ctrl_kp_digit(d, event)

            # --- Touche 0 de la rangée du haut ---
            if (ks == "0" or ch == "0" or kc == 48) and not ks.startswith("KP_") and kc != 96:
                if getattr(self, "collection_recording", False):
                    if not self._check_kp_debounce():
                        return self._finish_collection_recording()
                    return "break"
                return self.toggle_video_loop(event)

            # --- Multiplication (asterisque) : mode "Toutes les boucles" ---
            if ks in ("KP_Multiply", "asterisk") or ch == "*" or kc in (106,):
                return self.toggle_all_loops(event)

            # --- Fallback: si une boucle/collection est active (ou enreg. en cours), '.' ou ',' quittent aussi ---
            if (self.active_loop_key is not None or self.collection_recording or self.loop_recording) and ch in (".", ","):
                return self._on_kp_decimal_exit(event)

            return None
        except Exception:
            return None

    def toggle_video_loop(self, event=None):
        """Touche 0 (rangée du haut) : bascule la répétition en boucle des vidéos (ou finalise une collection en cours)."""
        if getattr(self, "collection_recording", False):
            if not self._check_kp_debounce():
                return self._finish_collection_recording()
            return "break"

        if getattr(self, "vh", None):
            # Réinitialiser le mode ping-pong sans collision de rechargement
            self.ping_pong_active = False
            self.vh.set_ping_pong(False, reload_if_needed=False)

            is_loop = self.vh.toggle_entire_video_loop()
            self.liste.play_mode = True
            if getattr(self, "audio_sync_active", False) and self.liste.is_current_video():
                self._reset_play_timer()
            if not self.liste.is_current_video():
                state_str = "ACTIVÉE 🔁" if is_loop else "DÉSACTIVÉE ⏹️"
                self.root.title(f"PicDj — Boucle vidéo {state_str}")
        return "break"




    def toggle_all_loops(self, event=None):
        """Bascule le mode lecture séquentielle de toutes les boucles."""
        if self.active_loop_key is None or self.active_loop_key not in self.loop_bindings:
            self.root.title("PicDj — Activez d'abord une boucle (1..9)")
            return "break"

        self.all_loops_active = not self.all_loops_active
        state = "ACTIVÉ 🔄" if self.all_loops_active else "DÉSACTIVÉ ⏹️"
        self.root.title(f"PicDj — Mode toutes les boucles {state}")
        return "break"

    def _get_next_loop_key(self, current_key):
        """Trouve la prochaine boucle définie dans 1..9 (wrap)."""
        if not self.loop_bindings or not isinstance(current_key, int):
            return current_key
        # On cherche de current_key+1 à 9, puis de 1 à current_key
        for i in range(1, 10):
            nxt = ((current_key + i - 1) % 9) + 1
            if nxt in self.loop_bindings:
                return nxt
        return current_key

    def _get_loop_indices(self, key=None):
        """
        Retourne la liste ordonnée (sans doublons) des index d'images valides :
        - Si all_loops_active est vrai et key est None : union de toutes les boucles d'images définies.
        - Sinon : pour la boucle key spécifiée (ou active_loop_key par défaut).
        Prend en compte les collections persistantes, les segments standards (start <= end) et les segments avec wrap (start > end).
        """
        if not getattr(self.liste, "image_list", None):
            return []
        n = len(self.liste.image_list)
        if n == 0:
            return []

        def _extract_from_data(data):
            if not isinstance(data, dict) or data.get("type") == "video_subloop":
                return []
            if data.get("type") == "collection" and data.get("indices"):
                return [
                    int(i) for i in data["indices"]
                    if 0 <= int(i) < n and not self.liste.is_video_path(self.liste.image_list[int(i)])
                ]
            try:
                start = max(0, min(int(data.get("start", 0)), n - 1))
                end = max(0, min(int(data.get("end", 0)), n - 1))
            except Exception:
                return []
            if start <= end:
                return list(range(start, end + 1))
            else:
                return list(range(start, n)) + list(range(0, end + 1))

        if key is None and getattr(self, "all_loops_active", False):
            all_idx = []
            seen = set()
            for k in sorted(k for k in self.loop_bindings.keys() if isinstance(k, int)):
                for idx in _extract_from_data(self.loop_bindings[k]):
                    if idx not in seen:
                        seen.add(idx)
                        all_idx.append(idx)
            return all_idx

        target_key = key if key is not None else self.active_loop_key
        if target_key is not None and target_key in self.loop_bindings:
            return _extract_from_data(self.loop_bindings[target_key])

        return []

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
        Pour les vidéos hors Sync Audio, c'est l'événement de fin de vidéo VLC qui gère la transition.
        En mode Sync Audio (touche T), les vidéos changent également au tempo détecté.
        """
        if not self.liste.play_mode:
            return
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        if self.liste.is_current_video() and not getattr(self, "audio_sync_active", False):
            return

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
        Change de média (image / vidéo) avec la molette :
        - molette vers le bas  -> média suivant
        - molette vers le haut -> média précédent
        Fonctionne sur Windows, macOS et Linux (X11).
        """
        now = time.time()
        if (now - self._last_wheel_time) < 0.08:
            return
        self._last_wheel_time = now

        try:
            delta = getattr(event, "delta", None)
            if delta is not None and delta != 0:
                if delta < 0:
                    self.afficher_image_suivante()
                else:
                    self.afficher_image_précédente()
                return

            num = getattr(event, "num", None)
            if num is not None:
                if num == 5:
                    self.afficher_image_suivante()
                elif num == 4:
                    self.afficher_image_précédente()
                return
        except Exception:
            pass


    def _ensure_random_lookahead(self, count=4):
        """Maintient une file d'index aléatoires d'avance pour préchauffer les prochains médias en mode R."""
        if not hasattr(self, "_random_lookahead") or self._random_lookahead is None:
            self._random_lookahead = []
        
        if not self.liste.image_list:
            self._random_lookahead.clear()
            return

        import random
        total = len(self.liste.image_list)
        cur_idx = self.liste.current_index

        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            pool = self._get_loop_indices()
            if not pool:
                pool = [cur_idx]
            while len(self._random_lookahead) < count:
                excluded = set(self._random_lookahead)
                if cur_idx is not None and cur_idx >= 0:
                    excluded.add(cur_idx)
                candidates = [i for i in pool if i not in excluded] if len(pool) > len(excluded) else [i for i in pool if i != (self._random_lookahead[-1] if self._random_lookahead else cur_idx)]
                nxt = random.choice(candidates) if candidates else pool[0]
                self._random_lookahead.append(nxt)
        elif total > 1:
            while len(self._random_lookahead) < count:
                excluded = set(self._random_lookahead)
                if cur_idx is not None and cur_idx >= 0:
                    excluded.add(cur_idx)
                candidates = [i for i in range(total) if i not in excluded] if total > len(excluded) else [i for i in range(total) if i != cur_idx]
                nxt = random.choice(candidates) if candidates else (cur_idx + 1) % total
                self._random_lookahead.append(nxt)
        else:
            self._random_lookahead = [0] * count

    def obtenir_chemins_fenetre_active(self):
        """
        Calcule les chemins du média précédent et du média suivant pour le MediaCacheManager.
        Prend en compte la lecture séquentielle et la lecture aléatoire (R).
        """
        if not self.liste.image_list or self.liste.current_index < 0:
            return None, None

        total = len(self.liste.image_list)
        cur_idx = self.liste.current_index

        prev_idx = getattr(self.liste, "previous_index", -1)
        if prev_idx < 0 or prev_idx >= total:
            prev_idx = (cur_idx - 1) % total

        prev_path = self.liste.image_list[prev_idx] if 0 <= prev_idx < total else None

        if getattr(self.liste, "random_play", False):
            self._ensure_random_lookahead(4)
            next_idx = self._random_lookahead[0] if self._random_lookahead else (cur_idx + 1) % total
            self._next_random_index = next_idx
        else:
            next_idx = (cur_idx + 1) % total

        next_path = self.liste.image_list[next_idx] if 0 <= next_idx < total else None
        return prev_path, next_path

    def obtenir_fenetre_prechargement_elargie(self, lookahead=4, lookbehind=2):
        """
        Calcule une liste ordonnée de chemins à précharger (avant et arrière)
        en prenant en compte :
        - Le mode sous-liste (tous les éléments de la sous-liste sont inclus)
        - Le mode aléatoire (R) via la file de prédiction
        - Le sens de lecture inversé (Shift / Ping-Pong)
        - La lecture normale séquentielle
        """
        if not self.liste.image_list or self.liste.current_index < 0:
            return []

        total = len(self.liste.image_list)
        cur_idx = self.liste.current_index
        paths = []

        # Si on est en sous-liste active, précharger tous les éléments (jusqu'à 30)
        if getattr(self.liste, "sub_list_playback", False):
            if total <= 30:
                return list(self.liste.image_list)
            lookahead = 8
            lookbehind = 4

        reverse = getattr(self.liste, "reverse_play", False)
        direction = -1 if reverse else 1

        # Média courant
        paths.append(self.liste.image_list[cur_idx])

        if getattr(self.liste, "random_play", False):
            self._ensure_random_lookahead(lookahead)
            for idx in self._random_lookahead[:lookahead]:
                if 0 <= idx < total:
                    p = self.liste.image_list[idx]
                    if p not in paths:
                        paths.append(p)
        else:
            # Médias suivants dans la direction de lecture
            for step in range(1, lookahead + 1):
                idx = (cur_idx + step * direction) % total
                p = self.liste.image_list[idx]
                if p not in paths:
                    paths.append(p)

        # Médias précédents (dans la direction opposée)
        for step in range(1, lookbehind + 1):
            idx = (cur_idx - step * direction) % total
            p = self.liste.image_list[idx]
            if p not in paths:
                paths.append(p)

        # Si une sous-liste existe en arrière-plan, précharger ses premiers éléments
        if not getattr(self.liste, "sub_list_playback", False) and getattr(self.liste, "sub_list", None):
            for p in self.liste.sub_list[:8]:
                if p not in paths:
                    paths.append(p)

        return paths

    def on_video_ended(self):
        """Appelée automatiquement par VideoHandler lorsqu'une vidéo arrive à sa fin."""
        now = time.time()
        if hasattr(self, "_last_video_ended_time") and (now - self._last_video_ended_time) < 0.05:
            return
        self._last_video_ended_time = now

        if not self.liste.image_list:
            return

        # Si le mode Ping-Pong est actif sur la vidéo, ne jamais changer de média (le flux monolithique boucle nativement)
        if self.liste.is_current_video() and getattr(self, "vh", None) and getattr(self.vh, "ping_pong_active", False):
            return

        if self.active_loop_key is not None:
            return

        # Si la boucle infinie vidéo (Touche 0) est active, répéter la vidéo sans changer de média
        if self.liste.is_current_video() and getattr(self, "vh", None) and getattr(self.vh, "loop_entire_video", False):
            state = self.vh.player.get_state()
            if state != vlc.State.Playing:
                try:
                    self.vh.player.stop()
                    self.vh.player.play()
                except Exception:
                    pass
            return


        # Passer au média suivant (séquentiel ou aléatoire selon random_play)
        self.afficher_image_suivante()

    def afficher_image_suivante(self, event=None):
        if not self.liste.image_list:
            return
        self.liste.previous_index = self.liste.current_index

        # Si une boucle est active, navigation manuelle reste dans la boucle
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            cur = int(self.liste.current_index)
            if getattr(self.liste, "random_play", False):
                self._ensure_random_lookahead()
                if self._random_lookahead:
                    self.liste.current_index = self._random_lookahead.pop(0)
                elif hasattr(self, "_next_random_index") and self._next_random_index is not None:
                    self.liste.current_index = self._next_random_index
                    self._next_random_index = None
                else:
                    pool = self._get_loop_indices()
                    if pool:
                        import random
                        candidates = [i for i in pool if i != cur]
                        self.liste.current_index = random.choice(candidates) if candidates else pool[0]
                self._ensure_random_lookahead()
            else:
                self.liste.current_index = self._loop_manual_next_prev(cur, +1)
        elif getattr(self.liste, "random_play", False):
            self._ensure_random_lookahead()
            cand = None
            if self._random_lookahead:
                cand = self._random_lookahead.pop(0)
            elif hasattr(self, "_next_random_index") and self._next_random_index is not None:
                cand = self._next_random_index
                self._next_random_index = None

            total = len(self.liste.image_list)
            if cand is not None and 0 <= cand < total:
                self.liste.current_index = cand
            else:
                self._random_lookahead = []
                self._next_random_index = None
                self.liste.current_index = self.liste.get_next_index()
            self._ensure_random_lookahead()
        else:
            self.liste.current_index = self.liste.get_next_index()

        self.root.charger_image_courante()
        self._reset_play_timer()
        return "break"


    def afficher_image_précédente(self, event=None):
        if not self.liste.image_list:
            return

        # ✅ Si une boucle est active, navigation manuelle reste dans la boucle
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            cur = int(self.liste.current_index)
            if getattr(self.liste, "random_play", False):
                prev_idx = getattr(self.liste, "previous_index", -1)
                pool = self._get_loop_indices()
                if prev_idx != cur and prev_idx in pool:
                    self.liste.current_index = prev_idx
                else:
                    self.liste.current_index = self._loop_manual_next_prev(cur, -1)
            else:
                self.liste.current_index = self._loop_manual_next_prev(cur, -1)
        else:
            self.liste.current_index = self.liste.get_previous_index()

        self.root.charger_image_courante()
        self._reset_play_timer()

    def aller_au_debut(self, event=None):
        if not self.liste.image_list:
            return
        
        # ✅ Si une boucle est active, aller au début de la boucle
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            self.liste.current_index = int(self.loop_bindings[self.active_loop_key]["start"])
        # ✅ Sinon, si on est en playback sublist, aller au début de la sublist (déjà géré par image_list)
        else:
            self.liste.current_index = 0
            
        self.root.charger_image_courante()
        self._reset_play_timer()
        return "break"

    def aller_a_la_fin(self, event=None):
        if not self.liste.image_list:
            return
            
        # ✅ Si une boucle est active, aller à la fin de la boucle
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            self.liste.current_index = int(self.loop_bindings[self.active_loop_key]["end"])
        else:
            self.liste.current_index = len(self.liste.image_list) - 1
            
        self.root.charger_image_courante()
        self._reset_play_timer()
        return "break"

    def toggle_play_mode(self, event=None):
        self.liste.play_mode = not self.liste.play_mode
        if self.liste.play_mode:
            self.root.title("PicDj — Lecture en cours ▶️")
            if getattr(self, "music_manager", None):
                self.music_manager.unpause()
            if getattr(self, "vh", None) and self.liste.is_current_video():
                self.vh.start_playback()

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
            if getattr(self, "music_manager", None):
                self.music_manager.pause()
            if getattr(self, "vh", None):
                self.vh.pause_playback()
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

        # --- PRIORITÉ: boucle 1..9 ou collection active ---
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            if getattr(self.liste, "random_play", False):
                pool = self._get_loop_indices()
                if pool:
                    if hasattr(self, "_next_random_index") and self._next_random_index in pool:
                        nxt = self._next_random_index
                        self._next_random_index = None
                    else:
                        import random
                        candidates = [i for i in pool if i != cur]
                        nxt = random.choice(candidates) if candidates else pool[0]
                else:
                    nxt = cur
            elif self.loop_bindings[self.active_loop_key].get("type") == "collection":
                pool = self._get_loop_indices(self.active_loop_key)
                if not pool:
                    nxt = cur
                elif len(pool) == 1:
                    nxt = pool[0]
                else:
                    pos = pool.index(cur) if cur in pool else 0
                    if self.ping_pong_active:
                        if not getattr(self.liste, "reverse_play", False) and pos >= len(pool) - 1:
                            self.liste.reverse_play = True
                        elif getattr(self.liste, "reverse_play", False) and pos <= 0:
                            self.liste.reverse_play = False
                        step = -1 if getattr(self.liste, "reverse_play", False) else 1
                        next_pos = max(0, min(len(pool) - 1, pos + step))
                        nxt = pool[next_pos]
                    else:
                        step = -1 if getattr(self.liste, "reverse_play", False) else 1
                        next_pos = pos + step
                        if next_pos >= len(pool):
                            if self.all_loops_active:
                                next_k = self._get_next_loop_key(self.active_loop_key)
                                if next_k != self.active_loop_key:
                                    self._activate_loop(next_k, jump_to_start=True, auto_play=False)
                                    nxt = self.liste.current_index
                                else:
                                    nxt = pool[0]
                            else:
                                nxt = pool[0]
                        elif next_pos < 0:
                            if self.all_loops_active:
                                next_k = self._get_next_loop_key(self.active_loop_key)
                                if next_k != self.active_loop_key:
                                    self._activate_loop(next_k, jump_to_start=False, auto_play=False)
                                    nxt = self.liste.current_index
                                else:
                                    nxt = pool[-1]
                            else:
                                nxt = pool[-1]
                        else:
                            nxt = pool[next_pos]
            else:
                data = self.loop_bindings[self.active_loop_key]
                start = max(0, min(int(data["start"]), n - 1))
                end   = max(0, min(int(data["end"]),   n - 1))
                if start > end:
                    # si l'utilisateur a enregistré en “wrap”, on normalise en créant un intervalle linéaire
                    # en considérant que la progression logique passe par la fin → début
                    # Ici on projette cur dans [start..n-1] U [0..end] mais on garde la logique suivante
                    # en bornant sur [min, max] pour le ping-pong local.
                    # On choisit d’inverser si besoin : cur hors [min,max] => ramène-le dedans.
                    lo, hi = 0, n - 1
                    # on ramène cur dans l’enveloppe en gardant le sens
                    if cur < 0: cur = 0
                    if cur > hi: cur = hi
                    # pour le ping-pong, on travaille sur l’intervalle “virtuel” couvrant tout
                    # mais on va utiliser l’algo wrap pour le non ping-pong
                else:
                    lo, hi = start, end

                if self.ping_pong_active and (end != start):
                    # --- Ping-pong DANS [start..end] ---
                    # Bascule du flag reverse_play aux bornes
                    if not getattr(self.liste, "reverse_play", False) and cur >= hi:
                        self.liste.reverse_play = True
                    elif getattr(self.liste, "reverse_play", False) and cur <= lo:
                        self.liste.reverse_play = False

                    step = -1 if getattr(self.liste, "reverse_play", False) else 1
                    nxt = cur + step
                    # bornage dur à l’intérieur du segment
                    if nxt < lo:
                        nxt = lo
                    elif nxt > hi:
                        nxt = hi
                else:
                    # --- Comportement boucle “wrap” (non ping-pong) ---
                    if getattr(self.liste, "reverse_play", False):
                        nxt = cur - 1
                        if nxt < start:
                            if self.all_loops_active:
                                next_k = self._get_next_loop_key(self.active_loop_key)
                                if next_k != self.active_loop_key:
                                    self._activate_loop(next_k, jump_to_start=False, auto_play=False)
                                    # Après activation, on recalcule nxt pour la nouvelle boucle
                                    data = self.loop_bindings[self.active_loop_key]
                                    nxt = int(data["end"])
                                else:
                                    nxt = end
                            else:
                                nxt = end
                    else:
                        nxt = cur + 1
                        if nxt > end:
                            if self.all_loops_active:
                                next_k = self._get_next_loop_key(self.active_loop_key)
                                if next_k != self.active_loop_key:
                                    self._activate_loop(next_k, jump_to_start=True, auto_play=False)
                                    # Après activation, nxt est déjà géré par charger_image_courante dans _activate_loop
                                    # mais pour la cohérence du timer, on retourne le nouvel index
                                    nxt = self.liste.current_index
                                else:
                                    nxt = start
                            else:
                                nxt = start

        # --- PRIORITÉ: boucle infinie vidéo active (Touche 0 ou sous-boucle ou ping-pong) sur la vidéo courante ---
        elif self.liste.is_current_video() and getattr(self, "vh", None) and (getattr(self.vh, "loop_entire_video", False) or self.active_loop_key is not None or getattr(self.vh, "ping_pong_active", False)):
            if getattr(self, "audio_sync_active", False):
                self.liste.previous_index = cur
                self.liste.current_index = cur
                try:
                    if getattr(self.vh, "ping_pong_active", False):
                        self.vh._toggle_direction()
                    else:
                        self.vh.seek(0.0)
                        if not getattr(self.vh, "is_playing", False):
                            self.vh.start_playback()
                except Exception:
                    pass
                try:
                    self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
                except Exception:
                    self.play_after_id = None
                return
            else:
                # Hors Sync Audio, la vidéo boucle sur elle-même (ou ping-pong géré par vh)
                return

        else:
            # --- Pas de boucle 1..9 : comportement séquentiel / aléatoire ---
            if self.ping_pong_active:
                # Rebond aux bornes de la liste complète (pas de modulo)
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
            elif getattr(self.liste, "random_play", False):
                self._ensure_random_lookahead()
                cand = None
                if self._random_lookahead:
                    cand = self._random_lookahead.pop(0)
                elif hasattr(self, "_next_random_index") and self._next_random_index is not None:
                    cand = self._next_random_index
                    self._next_random_index = None

                if cand is not None and 0 <= cand < n:
                    nxt = cand
                else:
                    self._random_lookahead = []
                    self._next_random_index = None
                    nxt = self.liste.get_next_index()
                self._ensure_random_lookahead()
            else:
                # Séquentiel normal
                if getattr(self.liste, "reverse_play", False):
                    nxt = (cur - 1) % n
                else:
                    self.liste.previous_index = self.liste.current_index
                    nxt = self.liste.get_next_index()

        self.liste.previous_index = self.liste.current_index
        self.liste.current_index = nxt
        self.root.charger_image_courante(from_slideshow=True)

        try:
            if getattr(self.liste, "play_mode", False) and (self.audio_sync_active or not self.liste.is_current_video()):
                self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
        except Exception:
            self.play_after_id = None

    def accelerer(self, event=None):
        if getattr(self, "audio_sync_active", False):
            ratios = [0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0]
            cur_r = getattr(self, "audio_sync_multiplier", 1.0)
            idx = min(range(len(ratios)), key=lambda i: abs(ratios[i] - cur_r))
            if idx < len(ratios) - 1:
                idx += 1
            self.audio_sync_multiplier = ratios[idx]
            if getattr(self, "last_audio_bpm", 0) > 0 and getattr(self, "last_audio_base_interval", 0) > 0:
                self._on_audio_bpm_update(self.last_audio_bpm, self.last_audio_base_interval)
                self._reset_play_timer()
            else:
                eff = max(10, int(self.liste.diaporama_intervalle / 2))
                self.liste.diaporama_intervalle = eff
                self._reset_play_timer()
                r_str = self._format_audio_sync_ratio(self.audio_sync_multiplier)
                self.root.title(f"PicDj — 🎵 Sync Audio{r_str} ({eff} ms/img)")
            if self.liste.is_current_video() and getattr(self, "vh", None):
                self.vh._update_title(self.vh.current_time)
            return "break"

        cur = int(self.liste.diaporama_intervalle or 0)
        if cur <= 0:
            cur = 1

        if cur < 200:
            new_val = max(10, cur // 2)
        else:
            new_val = max(10, cur - 100)

        if new_val != cur:
            self.liste.diaporama_intervalle = new_val

            # ↳ si une boucle ou collection est active : persiste sur la boucle/collection
            if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
                self.loop_bindings[self.active_loop_key]["interval_ms"] = int(new_val)
                self._persist_active_collection_interval(int(new_val))
            else:
                # ↳ sinon : c'est la vitesse "globale"
                self._main_interval_ms = int(new_val)

            if getattr(self.liste, "play_mode", False):
                self._reset_play_timer()

            self.root.title(f"PicDj — Vitesse : {self.liste.diaporama_intervalle} ms/img")
            print(f"Vitesse augmentée. Nouveau délai : {self.liste.diaporama_intervalle} ms")
        return "break"

    def ralentir(self, event=None):
        if getattr(self, "audio_sync_active", False):
            ratios = [0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0]
            cur_r = getattr(self, "audio_sync_multiplier", 1.0)
            idx = min(range(len(ratios)), key=lambda i: abs(ratios[i] - cur_r))
            if idx > 0:
                idx -= 1
            self.audio_sync_multiplier = ratios[idx]
            if getattr(self, "last_audio_bpm", 0) > 0 and getattr(self, "last_audio_base_interval", 0) > 0:
                self._on_audio_bpm_update(self.last_audio_bpm, self.last_audio_base_interval)
                self._reset_play_timer()
            else:
                eff = max(10, int(self.liste.diaporama_intervalle * 2))
                self.liste.diaporama_intervalle = eff
                self._reset_play_timer()
                r_str = self._format_audio_sync_ratio(self.audio_sync_multiplier)
                self.root.title(f"PicDj — 🎵 Sync Audio{r_str} ({eff} ms/img)")
            if self.liste.is_current_video() and getattr(self, "vh", None):
                self.vh._update_title(self.vh.current_time)
            return "break"

        cur = int(self.liste.diaporama_intervalle or 0)
        new_val = max(10, cur + 100)
        self.liste.diaporama_intervalle = new_val

        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            self.loop_bindings[self.active_loop_key]["interval_ms"] = int(new_val)
            self._persist_active_collection_interval(int(new_val))
        else:
            self._main_interval_ms = int(new_val)

        if getattr(self.liste, "play_mode", False):
            self._reset_play_timer()

        self.root.title(f"PicDj — Vitesse : {self.liste.diaporama_intervalle} ms/img")
        print(f"Vitesse diminuée. Nouveau délai : {self.liste.diaporama_intervalle} ms")
        return "break"



    def changer_vitesse_diaporama(self, event):
        """
        Changer la vitesse avec les chiffres (1..9) de la rangée du haut uniquement.
        Les chiffres du pavé numérique (KP_1..KP_9) sont ignorés ici pour éviter les conflits
        avec la gestion des boucles, mais on NE BLOQUE PAS leur propagation.
        """
        ks = getattr(event, "keysym", "") or ""
        kc = int(getattr(event, "keycode", 0) or 0)
        ch = getattr(event, "char", "")
        state = int(getattr(event, "state", 0) or 0)

        # Ignorer si Ctrl est enfoncé ou si un enregistrement de collection est en cours
        if (state & 0x0004) or getattr(self, "collection_recording", False):
            return

        # 1) Si c'est le pavé numérique, on n'altère pas la vitesse
        #    et on laisse l'événement continuer pour que KP_1..KP_9 servent aux boucles.
        if ks.startswith("KP_") or (96 <= kc <= 105):
            return  # surtout PAS "break"

        # 2) N'accepter que les chiffres 1..9 (rangée du haut)
        if not (ch and ch.isdigit()):
            return
        chiffre = int(ch)
        if not (1 <= chiffre <= 9):
            return

        new_ms = chiffre * 1000

        # Appliquer immédiatement
        try:
            self.liste.diaporama_intervalle = new_ms
        except Exception:
            return

        # Si une boucle 1..9 ou collection est active, mettre à jour SA vitesse dédiée
        if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
            try:
                self.loop_bindings[self.active_loop_key]["interval_ms"] = int(new_ms)
                self._persist_active_collection_interval(int(new_ms))
            except Exception:
                pass
        else:
            # Sinon : vitesse "globale"
            try:
                self._main_interval_ms = int(new_ms)
            except Exception:
                self._main_interval_ms = new_ms

        self.root.title(f"PicDj — Vitesse : {chiffre} seconde(s) par image")

        # Si ça joue, repartir proprement le timer
        if getattr(self.liste, "play_mode", False):
            self._reset_play_timer()





    def toggle_random_play(self, event=None):
        self.liste.random_play = not self.liste.random_play
        # Si on active le mode random, on sature le sens de lecture à "Normal" (forward)
        if self.liste.random_play:
            self.liste.reverse_play = False
            
        mode = "aléatoire" if self.liste.random_play else "séquentiel"
        self.root.title(f"PicDj — Mode {mode}")

    def add_current_to_sublist(self, event=None):
        if not self.liste.image_list or self.liste.current_index == -1:
            return
        current_path = self.liste.image_list[self.liste.current_index]
        if current_path not in self.liste.sub_list:
            self.liste.sub_list.append(current_path)
            self.root.title(f"PicDj — Ajouté à la sublist ({len(self.liste.sub_list)} image(s))")
            if hasattr(self.root, "mcm") and self.root.mcm:
                try:
                    self.root.mcm.preload_sublist(self.liste.sub_list)
                except Exception:
                    pass

    def toggle_sublist_playback(self, event=None):
        """
        Bascule la lecture de la sublist :
        - si on entre : on remplace image_list par sub_list et on affiche immédiatement ;
        - si on sort  : on annule tout timer, RESTAURE la liste principale sauvegardée et on affiche immédiatement.
        """
        # Bloquer le passage en sublist si une boucle est active
        if self.active_loop_key is not None:
            self.root.title("PicDj — Quittez d'abord la boucle (.)")
            return "break"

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

            # Vider la file de prédiction aléatoire pour recalculer sur la sous-liste
            self._random_lookahead = []
            self._next_random_index = None

            # copie de sécurité de la sublist
            self.liste.image_list = list(self.liste.sub_list)

            # essayer de conserver la même image affichée si elle est dans la sublist
            current = self.liste.get_current_path()
            if current and current in self.liste.image_list:
                self.liste.current_index = self.liste.image_list.index(current)
            else:
                self.liste.current_index = 0

            # Déclencher le préchargement immédiat des médias voisins de la sous-liste
            if hasattr(self.root, "mcm") and self.root.mcm:
                try:
                    self.root.mcm.preload_sublist(self.liste.sub_list)
                except Exception:
                    pass

            self.root.title("PicDj — Mode sublist activé 🌟")
            # afficher tout de suite
            self.root.charger_image_courante()

            # si en lecture, re-planifier proprement
            if self.liste.play_mode:
                self._reset_play_timer()

            return

        # --- Sortir de la sublist : RESTAURER la liste principale immédiatement
        # annuler tout timer planifié (évite callbacks résiduels)
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # Vider la file de prédiction aléatoire pour recalculer sur la liste principale
        self._random_lookahead = []
        self._next_random_index = None

        # IMPORTANT : mémoriser l'image courante dans la sublist AVANT de restaurer
        current_sub_path = self.liste.get_current_path()

        # Restaurer exactement la liste principale sauvegardée (append-only friendly)
        restored = self._main_backup if self._main_backup is not None else []
        self.liste.image_list = list(restored)

        # Retrouver l’image où on était :
        # 1) si current_sub_path existe dans la liste principale -> on la cible
        # 2) sinon -> on revient à l’ancienne image principale sauvegardée
        # 3) sinon -> début de liste
        target = None
        if current_sub_path and (current_sub_path in self.liste.image_list):
            target = current_sub_path
        elif self._main_backup_current and (self._main_backup_current in self.liste.image_list):
            target = self._main_backup_current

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
            if self.liste.play_mode:
                self._reset_play_timer()
        else:
            self.root.title("PicDj — Mode normal restauré 📂")
            return

        self.root.title("PicDj — Mode normal restauré 📂")




    def toggle_mute_video(self, event=None):
        if getattr(self, "vh", None):
            self.vh.toggle_mute()
        return "break"

    def monter_volume_video(self, event=None):
        if getattr(self, "vh", None):
            self.vh.monter_volume()
        return "break"

    def baisser_volume_video(self, event=None):
        if getattr(self, "vh", None):
            self.vh.baisser_volume()
        return "break"

    def extraire_frames_video_courante(self, event=None):
        cur_path = self.liste.get_current_path()
        if cur_path and self.liste.is_video_path(cur_path):
            self.video_extractor.handle_drop(cur_path)
            self.root.title(f"PicDj — Extraction démarrée : {cur_path.name}")
        else:
            self.root.title("PicDj — L'élément courant n'est pas une vidéo")
        return "break"

    def _scan_folders_async(self, folders, media_exts):
        """Scanne les dossiers en arrière-plan et injecte par paquets sans bloquer le UI."""
        def _get_sort_key(p: Path):
            try:
                st = p.stat()
                return (st.st_mtime, st.st_ctime, p.name.lower())
            except Exception:
                return (0, 0, p.name.lower())

        for folder in folders:
            try:
                files = sorted(
                    [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in media_exts],
                    key=_get_sort_key
                )
                batch_size = 100
                for i in range(0, len(files), batch_size):
                    chunk = files[i:i + batch_size]
                    self.root.after(0, lambda c=chunk: self._add_media_batch(c))
            except Exception as e:
                print(f"[EventHandler] Erreur scan dossier async: {e}")

    def _add_media_batch(self, paths):
        """Ajoute un lot de médias à la liste principale sur le thread UI."""
        if not paths:
            return
            
        base_len = len(self.liste.image_list)
        existing = set(self.liste.image_list)
        to_add = [p for p in paths if p not in existing]

        if to_add:
            is_first_batch = (base_len == 0)
            self.liste.image_list.extend(to_add)

            if getattr(self.liste, "sub_list_playback", False) and self._main_backup is not None:
                main_existing = set(self._main_backup)
                to_add_main = [p for p in to_add if p not in main_existing]
                if to_add_main:
                    self._main_backup.extend(to_add_main)

            if is_first_batch:
                self.liste.play_mode = True
                self.liste.current_index = 0
                self.liste.previous_index = -1
                self.root.charger_image_courante()

            self.root.title(f"PicDj — {len(self.liste.image_list)} média(s) au total")

    def _process_dropped_items_async(self, items, is_ctrl_held):
        """Traite les gros volumes d'éléments glissés-déposés en arrière-plan sans bloquer l'UI."""
        def clean_one(raw: str) -> Path:
            s = (raw or "").strip().strip("{}")
            s = s.replace("file:///", "")
            return Path(unquote(s))

        music_exts = {".mp3", ".wav", ".ogg", ".flac"}
        media_exts = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".ogv"}
        music_paths = []
        video_paths = []
        folder_paths = []
        file_paths = []
        seen = set()
        batch_size = 100

        for raw in items:
            try:
                p = clean_one(raw)
                if p.exists():
                    if p.is_file() and p.suffix.lower() == ".json":
                        self.root.after(0, lambda f=p: self.load_session(f))
                        return

                    rp = p.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        if p.is_dir():
                            folder_paths.append(p)
                        elif p.is_file():
                            if p.suffix.lower() in music_exts:
                                music_paths.append(p)
                            elif p.suffix.lower() in media_exts:
                                if p.suffix.lower() in self.video_extractor.video_exts:
                                    video_paths.append(p)
                                file_paths.append(p)

                if len(file_paths) >= batch_size:
                    chunk = list(file_paths)
                    file_paths.clear()
                    self.root.after(0, lambda c=chunk: self._add_media_batch(c))
            except Exception:
                pass

        if file_paths:
            chunk = list(file_paths)
            file_paths.clear()
            self.root.after(0, lambda c=chunk: self._add_media_batch(c))

        if video_paths and is_ctrl_held:
            self.root.after(0, lambda v=video_paths[0]: self.video_extractor.handle_drop(v))
            return

        if music_paths and getattr(self, "music_manager", None):
            self.root.after(0, lambda m=music_paths: self.music_manager.add_tracks(m, auto_play=False))

        if folder_paths:
            self._scan_folders_async(folder_paths, media_exts)

    def on_drop(self, event):
        self._focus_app()

        try:
            items = list(self.root.tk.splitlist(event.data))
        except Exception:
            items = [event.data]

        is_ctrl_held = False
        try:
            state = getattr(event, "state", 0)
            if isinstance(state, int):
                is_ctrl_held = bool(state & 4)
        except Exception:
            pass

        # Si plus de 50 éléments déposés -> traitement fluide asynchrone sans gel UI
        if len(items) > 50:
            self.root.title(f"PicDj — Chargement asynchrone de {len(items)} éléments...")
            thread = threading.Thread(
                target=self._process_dropped_items_async,
                args=(items, is_ctrl_held),
                daemon=True
            )
            thread.start()
            return

        def clean_one(raw: str) -> Path:
            s = (raw or "").strip().strip("{}")
            s = s.replace("file:///", "")
            return Path(unquote(s))

        music_exts = {".mp3", ".wav", ".ogg", ".flac"}
        media_exts = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".ogv"}
        music_paths = []
        video_paths = []
        folder_paths = []
        file_paths = []
        seen = set()

        # --- Filtrer les types de fichiers et dossiers ---
        json_file = None
        
        for raw in items:
            p = clean_one(raw)
            if p.exists():
                if p.is_file() and p.suffix.lower() == ".json":
                    json_file = p
                    break
                
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    if p.is_dir():
                        folder_paths.append(p)
                    elif p.is_file():
                        if p.suffix.lower() in music_exts:
                            music_paths.append(p)
                        elif p.suffix.lower() in media_exts:
                            if p.suffix.lower() in self.video_extractor.video_exts:
                                video_paths.append(p)
                            file_paths.append(p)

        # Si un fichier JSON est détecté -> charger session
        if json_file:
            self.load_session(json_file)
            return

        # Si Ctrl est enfoncé ET qu'une vidéo est déposée -> Extraction d'images
        if video_paths and is_ctrl_held:
            self.video_extractor.handle_drop(video_paths[0])
            return

        if music_paths and getattr(self, "music_manager", None):
            self.music_manager.add_tracks(music_paths, auto_play=False)

        # Si des fichiers isolés ont été déposés -> ajouter directement
        if file_paths:
            self._add_media_batch(file_paths)

        # Si des dossiers ont été déposés -> scanner en arrière-plan (Asynchrone)
        if folder_paths:
            self.root.title(f"PicDj — Chargement asynchrone de {len(folder_paths)} dossier(s)...")
            thread = threading.Thread(
                target=self._scan_folders_async,
                args=(folder_paths, media_exts),
                daemon=True
            )
            thread.start()






    def on_resize(self, event):
        if self.ui.hint_id is not None:
            self.ui._center_hint()
        if self.ih.original is not None:
            self.ui.render_fit()
        if getattr(self, "collection_recording", False):
            self._update_collection_ui_indicators()

    def vider_musique(self, event=None):
        if getattr(self, "music_manager", None):
            self.music_manager.clear_playlist()
            self.root.title("PicDj — Liste de musique vidée 🎵❌")

    def enlever_musique_courante(self, event=None):
        if getattr(self, "music_manager", None):
            self.music_manager.remove_current_track()

    def monter_volume(self, event=None):
        if getattr(self, "music_manager", None):
            vol = self.music_manager.get_volume()
            new_vol = min(1.0, vol + 0.1)
            self.music_manager.set_volume(new_vol)
            self.root.title(f"PicDj — Volume : {int(new_vol * 100)}%")

    def baisser_volume(self, event=None):
        if getattr(self, "music_manager", None):
            vol = self.music_manager.get_volume()
            new_vol = max(0.0, vol - 0.1)
            self.music_manager.set_volume(new_vol)
            self.root.title(f"PicDj — Volume : {int(new_vol * 100)}%")

    def toggle_mute_musique(self, event=None):
        if getattr(self, "music_manager", None):
            is_muted = self.music_manager.toggle_mute()
            if is_muted:
                self.root.title("PicDj — Volume : MUET 🔇")
            else:
                vol = self.music_manager.get_volume()
                self.root.title(f"PicDj — Volume : {int(vol * 100)}% 🔊")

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

        # Remettre la vitesse par défaut (sans valeur en dur)
        try:
            self.liste.diaporama_intervalle = int(self._main_interval_ms)
        except Exception:
            pass

        # Désactiver le ping-pong et remettre le sens de lecture à normal
        self.ping_pong_active = False            # variable déjà utilisée dans EventHandler
        self.active_loop_key = None
        self.loop_recording = False
        self.loop_record_key = None
        self.loop_start_index = None
        self.collection_recording = False
        self.collection_start_index = None
        self._update_collection_ui_indicators()
        if "collection" in self.loop_bindings:
            del self.loop_bindings["collection"]
        try:
            self.liste.reverse_play = False      # attribut existant dans Liste
        except Exception:
            pass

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

        # Fermer la vidéo si active et vider le cache média
        try:
            if hasattr(self, "vh") and self.vh:
                self.vh.fermer()
        except Exception:
            pass

        try:
            if hasattr(self.root, "mcm") and self.root.mcm:
                self.root.mcm.clear_all()
        except Exception:
            pass

        # Vider l'image chargée dans l'ImageHandler pour forcer un rendu "vide"
        try:
            self.ih.original = None
        except Exception:
            pass
        try:
            self.ih.tk = None
        except Exception:
            pass

        # Mettre le titre et faire le rendu (UI réaffichera le logo et le hint d'accueil)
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
        # ⚠️ Ignorer si Ctrl est enfoncé (conflit avec Ctrl+S pour sauvegarder)
        if event and (event.state & 4):
            return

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

            # 🔸 si une boucle ou collection est active, persister cette vitesse dans SA config
            if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
                self.loop_bindings[self.active_loop_key]["interval_ms"] = int(dur_ms)
                self._persist_active_collection_interval(int(dur_ms))

            self.root.title(f"PicDj — Vitesse : {dur_ms} ms par image")
            # si la lecture est active, repartir le timer à zéro proprement
            self._reset_play_timer()
        except Exception:
            pass

    def toggle_audio_sync(self, event=None):
        """
        Bascule l'activation de la synchronisation automatique du tempo audio (touche T).
        Prend en charge aussi bien les images que les vidéos.
        """
        if not self.audio_bpm_listener:
            self.root.title("PicDj — Erreur : Module Audio BPM non disponible")
            return

        self.audio_sync_active = not self.audio_sync_active

        if self.audio_sync_active:
            started = self.audio_bpm_listener.start()
            if started:
                self.liste.play_mode = True
                self.root.title("PicDj — 🎵 Sync Audio Active (Écoute du son système...)")
                self._reset_play_timer()
            else:
                self.audio_sync_active = False
                self.root.title("PicDj — Erreur lors du démarrage de la capture WASAPI")
        else:
            self.audio_bpm_listener.stop()
            self.root.title("PicDj — ⏹️ Sync Audio Désactivée")
            self._reset_play_timer()

        if self.liste.is_current_video() and getattr(self, "vh", None):
            self.vh._update_title(self.vh.current_time)

    def _format_audio_sync_ratio(self, ratio: float) -> str:
        """Formate le ratio multiplicateur/diviseur de tempo audio de façon lisible."""
        if abs(ratio - 1.0) < 0.001:
            return ""
        elif ratio < 1.0:
            div = int(round(1.0 / ratio))
            return f" [÷{div}]"
        else:
            mult = int(round(ratio)) if ratio == int(ratio) else ratio
            return f" [x{mult}]"

    def _on_audio_bpm_update(self, bpm, interval_ms):
        """
        Callback appelé par le thread AudioBpmListener lors d'une nouvelle mesure de BPM.
        """
        if not self.audio_sync_active:
            return

        self.last_audio_bpm = bpm
        self.last_audio_base_interval = interval_ms

        ratio = getattr(self, "audio_sync_multiplier", 1.0)
        effective_interval_ms = max(10, int(interval_ms / ratio))

        def _update_ui():
            if not self.audio_sync_active:
                return
            try:
                self.liste.diaporama_intervalle = effective_interval_ms
                self._main_interval_ms = effective_interval_ms
                
                # Si une boucle ou collection est active, persister dans sa config
                if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
                    self.loop_bindings[self.active_loop_key]["interval_ms"] = int(effective_interval_ms)
                    self._persist_active_collection_interval(int(effective_interval_ms))

                r_str = self._format_audio_sync_ratio(ratio)
                self.root.title(f"PicDj — 🎵 Sync Audio : {bpm:.1f} BPM{r_str} ({effective_interval_ms} ms/img)")
                
                # Si la lecture est active et qu'aucun timer n'est en cours, démarrer la transition sans interrompre le compte à rebours existant
                if getattr(self.liste, "play_mode", False) and getattr(self, "play_after_id", None) is None:
                    if not self.liste.is_current_video() or self.audio_sync_active:
                        self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
            except Exception as e:
                print(f"[EventHandler] Erreur mise à jour BPM UI: {e}")

        try:
            self.root.after(0, _update_ui)
        except Exception:
            pass

    # =========================================================================
    #  SYSTÈME DE COLLECTIONS PERSISTANTES (PHOTOSHOOTS D'IMAGES UNIQUEMENT)
    # =========================================================================

    def _get_collections_file_path(self) -> Path:
        """Retourne l'emplacement persistant du fichier collections.json dans LocalAppData."""
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            base = Path(local_app_data) / "PicDJ"
        else:
            base = Path.home() / ".picdj"
        base.mkdir(parents=True, exist_ok=True)
        return base / "collections.json"

    def _norm_path(self, p) -> str:
        """Normalise un chemin de fichier en mémoire (ultra-rapide, sans I/O disque, insensible à la casse Windows)."""
        try:
            return os.path.normcase(os.path.abspath(str(p)))
        except Exception:
            return str(p).strip().lower()

    def _rebuild_collection_index(self):
        """Reconstruit l'index rapide chemin_normalisé -> collection_id et photoshoot_prefix -> collection_id en mémoire."""
        idx = {}
        prefix_idx = {}
        for col_id, col_data in list(self.collections_db.items()):
            if not isinstance(col_data, dict):
                continue
            paths = col_data.get("paths", [])
            for p_str in paths:
                norm_p = self._norm_path(p_str)
                idx[norm_p] = col_id
                stem = Path(p_str).stem
                prefix = (stem.split("_")[0] if "_" in stem else stem).lower()
                if prefix:
                    prefix_idx[prefix] = {
                        "col_id": col_id,
                        "count": len(paths),
                    }
        self.image_to_collection = idx
        self.prefix_to_collection = prefix_idx

    def get_collection_info_for_path(self, path):
        """
        Retourne (is_in_col, col_id, col_count, photoshoot_has_col, photoshoot_count)
        pour savoir si l'image fait partie d'une collection ou si son photoshoot a une collection.
        """
        if not path:
            return False, None, 0, False, 0
        norm_p = self._norm_path(path)
        col_id = self.image_to_collection.get(norm_p)
        if col_id and col_id in self.collections_db:
            cnt = len(self.collections_db[col_id].get("paths", []))
            return True, col_id, cnt, True, cnt
        stem = Path(path).stem
        prefix = (stem.split("_")[0] if "_" in stem else stem).lower()
        if hasattr(self, "prefix_to_collection") and prefix in self.prefix_to_collection:
            info = self.prefix_to_collection[prefix]
            return False, info["col_id"], 0, True, info["count"]
        return False, None, 0, False, 0

    def _load_collections_from_disk(self):
        """Charge toutes les collections persistantes depuis le disque au démarrage."""
        try:
            col_file = self._get_collections_file_path()
            if col_file.exists():
                with open(col_file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict) and "collections" in raw and isinstance(raw["collections"], dict):
                    self.collections_db = raw["collections"]
                elif isinstance(raw, dict):
                    self.collections_db = raw
                else:
                    self.collections_db = {}
            else:
                self.collections_db = {}
        except Exception as e:
            print(f"[PicDJ Collections] Erreur chargement collections.json : {e}")
            self.collections_db = {}
        self._rebuild_collection_index()

    def _save_collections_to_disk(self):
        """Sauvegarde durablement toutes les collections sur le disque."""
        try:
            col_file = self._get_collections_file_path()
            payload = {
                "version": "1.0",
                "updated_at": datetime.now().isoformat(),
                "collections": self.collections_db,
            }
            with open(col_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[PicDJ Collections] Erreur sauvegarde collections.json : {e}")

    def _persist_active_collection_interval(self, interval_ms: int):
        """Si la boucle active est une collection, sauvegarde aussi sa vitesse dans collections.json."""
        if self.active_loop_key is None or self.active_loop_key not in self.loop_bindings:
            return
        data = self.loop_bindings.get(self.active_loop_key)
        if not isinstance(data, dict) or data.get("type") != "collection":
            return
        col_id = data.get("collection_id")
        if col_id and col_id in self.collections_db:
            self.collections_db[col_id]["interval_ms"] = int(interval_ms)
            self._save_collections_to_disk()

    def _check_kp_debounce(self) -> bool:
        """Retourne True si l'événement est un doublon immédiat (< 100 ms) déjà traité."""
        now = time.perf_counter()
        if (now - getattr(self, "_last_kp_action_ts", 0.0)) < 0.100:
            return True
        self._last_kp_action_ts = now
        return False

    def _is_current_selection_overwrite(self) -> bool:
        """Vérifie si la plage d'images en cours de sélection chevauche une collection existante."""
        if not getattr(self, "collection_recording", False) or self.collection_start_index is None:
            return False
        if not getattr(self.liste, "image_list", None) or self.liste.current_index < 0:
            return False
        
        start = int(self.collection_start_index)
        end = int(self.liste.current_index)
        if start > end:
            start, end = end, start

        n = len(self.liste.image_list)
        start = max(0, min(start, n - 1))
        end = max(0, min(end, n - 1))

        for p in self.liste.image_list[start : end + 1]:
            if not self.liste.is_video_path(p):
                # 1. Correspondance exacte du chemin de l'image
                if self._norm_path(p) in self.image_to_collection:
                    return True
                # 2. Correspondance du photoshoot prefix si ce photoshoot a déjà une collection
                stem = Path(p).stem
                prefix = (stem.split("_")[0] if "_" in stem else stem).lower()
                if hasattr(self, "prefix_to_collection") and prefix in self.prefix_to_collection:
                    return True
        return False

    def _update_collection_ui_indicators(self):
        """Met à jour l'affichage des indicateurs (point rouge, bulldozer) et le titre de la fenêtre."""
        if not getattr(self, "collection_recording", False):
            if hasattr(self.ui, "masquer_indicateur_collection"):
                self.ui.masquer_indicateur_collection()
            return

        is_overwrite = self._is_current_selection_overwrite()
        if hasattr(self.ui, "afficher_indicateur_collection"):
            self.ui.afficher_indicateur_collection(enreg_actif=True, ecrasement_detecte=is_overwrite)

        # Mettre à jour le titre
        start = self.collection_start_index
        end = getattr(self.liste, "current_index", -1)
        cur_name = ""
        if 0 <= end < len(self.liste.image_list):
            cur_name = f" ({self.liste.image_list[end].name})"

        s, e = (min(start, end), max(start, end)) if (start is not None and end >= 0) else (0, 0)
        count = e - s + 1

        if is_overwrite:
            self.root.title(
                f"PicDj — 📁 Création Collection [#{s}→#{e} : {count} img]{cur_name} "
                f"⚠️ ÉCRASEMENT DÉTECTÉ 🚜 (0 pour confirmer, Ctrl+0 pour annuler)"
            )
        else:
            self.root.title(
                f"PicDj — 📁 Création Collection [#{s}→#{e} : {count} img]{cur_name} 🔴 "
                f"(0 pour enregistrer, Ctrl+0 pour annuler)"
            )

    def _on_ctrl_kp0_start_collection(self, event=None):
        """
        Ctrl + KP_0 (ou Ctrl + 0) :
        - Si aucune création n'est en cours -> démarre la création en fixant l'image actuelle comme 1re image.
        - Si une création est déjà en cours -> ANNULE la création en cours (Ctrl+0 annule, 0 confirme).
        """
        if self._check_kp_debounce():
            return "break"

        # Si l'utilisateur réappuie sur Ctrl + 0 alors que la création est en cours -> toujours annuler
        if getattr(self, "collection_recording", False):
            self.collection_recording = False
            self.collection_start_index = None
            self._update_collection_ui_indicators()
            self.root.title("PicDj — ❌ Création de collection annulée (Ctrl+0)")
            if hasattr(self.root, "logger") and self.root.logger:
                self.root.logger.info("[Collections] Création de collection annulée via Ctrl+0")
            return "break"

        if getattr(self.liste, "sub_list_playback", False):
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        if not getattr(self.liste, "image_list", None) or self.liste.current_index < 0:
            self.root.title("PicDj — Aucune image affichée pour créer une collection")
            return "break"

        if self.liste.is_current_video():
            self.root.title("PicDj — Les collections sont uniquement disponibles pour les images")
            return "break"

        # Désactiver un éventuel enregistrement de boucle standard en cours
        self.loop_recording = False
        self.loop_record_key = None
        self.loop_start_index = None
        self.video_loop_start_time = None

        # Fixer directement l'image actuelle comme 1re image de la collection
        cur_idx = int(self.liste.current_index)
        self.collection_recording = True
        self.collection_start_index = cur_idx
        self._update_collection_ui_indicators()

        if hasattr(self.root, "logger") and self.root.logger:
            cur_path = self.liste.get_current_path()
            is_over = self._is_current_selection_overwrite()
            self.root.logger.info(
                f"[Collections] Ctrl+0 activé | cur_idx={cur_idx} | "
                f"path={cur_path} | is_overwrite={is_over}"
            )
        return "break"

    def _finish_collection_recording(self):
        """
        Finalise la création de la collection sur l'image actuelle (touche 0) :
        sauvegarde durablement toutes les images de la plage dans la collection,
        SANS lancer automatiquement la lecture de la collection.
        """
        if not getattr(self.liste, "image_list", None) or self.liste.current_index < 0:
            self.collection_recording = False
            self.collection_start_index = None
            self._update_collection_ui_indicators()
            self.root.title("PicDj — Aucune image valide")
            return "break"

        if self.liste.is_current_video():
            self.root.title("PicDj — Les collections sont uniquement disponibles pour les images (placez-vous sur une image puis appuyez sur 0)")
            return "break"

        cur_idx = int(self.liste.current_index)
        start = int(self.collection_start_index) if self.collection_start_index is not None else cur_idx
        end = cur_idx
        if start > end:
            start, end = end, start

        # Extraire uniquement les images de la plage [start..end] (exclure les vidéos)
        segment_paths = [
            p for p in self.liste.image_list[start : end + 1]
            if not self.liste.is_video_path(p)
        ]

        self.collection_recording = False
        self.collection_start_index = None
        self._update_collection_ui_indicators()

        if not segment_paths:
            self.root.title("PicDj — ⚠️ Aucune image valide dans cette plage pour la collection")
            return "break"

        norm_segment = {self._norm_path(p) for p in segment_paths}

        # Si certaines de ces images appartenaient déjà à une ancienne collection, les retirer
        for old_id in list(self.collections_db.keys()):
            old_col = self.collections_db.get(old_id)
            if not isinstance(old_col, dict):
                continue
            old_paths = old_col.get("paths", [])
            filtered_paths = [p for p in old_paths if self._norm_path(p) not in norm_segment]
            if len(filtered_paths) != len(old_paths):
                if filtered_paths:
                    old_col["paths"] = filtered_paths
                else:
                    del self.collections_db[old_id]

        interval_ms = int(getattr(self.liste, "diaporama_intervalle", 2000) or 2000)
        col_id = f"col_{int(time.time() * 1000)}_{os.urandom(2).hex()}"
        self.collections_db[col_id] = {
            "id": col_id,
            "paths": [os.path.abspath(str(p)) for p in segment_paths],
            "interval_ms": interval_ms,
            "created_at": datetime.now().isoformat(),
        }

        self._rebuild_collection_index()
        self._save_collections_to_disk()

        total_cols = len(self.collections_db)
        if hasattr(self.root, "logger") and self.root.logger:
            self.root.logger.info(
                f"[Collections] ✅ Collection créée ({len(segment_paths)} images) "
                f"[#{start}→#{end}] id={col_id} — Total: {total_cols} collections"
            )

        self.root.title(
            f"PicDj — ✅ Collection créée ({len(segment_paths)} images) "
            f"[#{start}→#{end}] — Total: {total_cols} collection(s)"
        )
        return "break"

    def _on_ctrl_kp_digit(self, key: int, event=None):
        """
        Ctrl + KP_1..9 (ou Ctrl + 1..9) :
        - Associe la collection de l'image courante au slot de boucle 'key' (1..9) et démarre sa lecture.
        - Si une autre boucle est en cours de lecture et que le slot 'key' est déjà configuré,
          bascule immédiatement sur la boucle 'key'.
        - Si l'image courante n'appartient à aucune collection mais que la boucle 'key' existe,
          démarre la boucle 'key'.
        """
        if self._check_kp_debounce():
            return "break"

        if getattr(self.liste, "sub_list_playback", False):
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        if not getattr(self.liste, "image_list", None):
            self.root.title("PicDj — Aucun média")
            return "break"

        cur_idx = int(getattr(self.liste, "current_index", -1))
        if cur_idx < 0 or cur_idx >= len(self.liste.image_list):
            self.root.title("PicDj — Index invalide")
            return "break"

        if self.liste.is_current_video():
            self.root.title("PicDj — Les collections sont uniquement disponibles pour les images")
            return "break"

        # Annuler un éventuel mode création inachevé si l'utilisateur lance une collection
        if getattr(self, "collection_recording", False):
            self.collection_recording = False
            self.collection_start_index = None
            self._update_collection_ui_indicators()

        cur_path = self.liste.get_current_path()
        col_id = self.image_to_collection.get(self._norm_path(cur_path)) if cur_path else None

        # Cas 1 : L'image courante n'appartient à aucune collection
        if not col_id or col_id not in self.collections_db:
            if key in self.loop_bindings:
                self._activate_loop(key, jump_to_start=True)
                return "break"
            self.root.title(
                f"PicDj — ⚠️ Aucune collection pour cette image et aucune boucle sur {key}"
            )
            return "break"

        # Cas 2 : Une autre boucle est active et la boucle 'key' est déjà configurée -> basculer sur 'key'
        if (
            self.active_loop_key is not None
            and self.active_loop_key != key
            and key in self.loop_bindings
        ):
            self._activate_loop(key, jump_to_start=True)
            return "break"

        # Cas 3 : On associe la collection de l'image courante au slot 'key' et on active la boucle
        indices = self._resolve_collection_indices(col_id)
        if not indices:
            self.root.title("PicDj — ⚠️ Images de la collection introuvables")
            return "break"

        col_data = self.collections_db.get(col_id, {})
        col_ms = col_data.get("interval_ms", None)
        if col_ms is None:
            col_ms = int(getattr(self, "_main_interval_ms", 2000) or getattr(self.liste, "diaporama_intervalle", 2000) or 2000)

        start = indices[0]
        end = indices[-1]

        self.loop_bindings[key] = {
            "type": "collection",
            "collection_id": col_id,
            "start": start,
            "end": end,
            "indices": indices,
            "interval_ms": int(col_ms),
        }

        self._activate_loop(key, jump_to_start=True)
        return "break"

    def _resolve_collection_indices(self, col_id: str) -> list:
        """
        Retourne la liste ordonnée des index dans self.liste.image_list correspondant
        aux images de la collection col_id. Si certaines images de la collection existent
        sur le disque mais ne sont pas encore dans image_list, les ajoute proprement.
        """
        col_data = self.collections_db.get(col_id)
        if not isinstance(col_data, dict):
            return []

        saved_paths = col_data.get("paths", [])
        if not saved_paths:
            return []

        # Table de correspondance norm_path -> index dans image_list
        norm_to_idx = {
            self._norm_path(p): idx
            for idx, p in enumerate(self.liste.image_list)
            if not self.liste.is_video_path(p)
        }

        # Si l'utilisateur n'a glissé qu'une seule image mais que les autres images de la collection
        # existent sur le disque, on les ajoute pour que la collection complète puisse jouer
        missing_existing_paths = []
        for p_str in saved_paths:
            np = self._norm_path(p_str)
            if np not in norm_to_idx:
                p_obj = Path(p_str)
                if p_obj.exists() and p_obj.is_file() and not self.liste.is_video_path(p_obj):
                    missing_existing_paths.append(p_obj)

        if missing_existing_paths:
            for p_obj in missing_existing_paths:
                self.liste.image_list.append(p_obj)
            norm_to_idx = {
                self._norm_path(p): idx
                for idx, p in enumerate(self.liste.image_list)
                if not self.liste.is_video_path(p)
            }

        indices = []
        seen = set()
        for p_str in saved_paths:
            np = self._norm_path(p_str)
            if np in norm_to_idx and norm_to_idx[np] not in seen:
                idx = norm_to_idx[np]
                seen.add(idx)
                indices.append(idx)

        return indices

    def _activate_collection(
        self,
        col_id: str,
        jump_to_start: bool = True,
        auto_play: bool = True,
        newly_created: bool = False,
        key: int = None,
    ):
        """Active et démarre la lecture en boucle d'une collection d'images sur le slot key (ou active_loop_key ou 1)."""
        target_key = key if key is not None else (self.active_loop_key if isinstance(self.active_loop_key, int) else 1)
        indices = self._resolve_collection_indices(col_id)
        if not indices:
            self.root.title("PicDj — ⚠️ Images de la collection introuvables")
            return

        col_data = self.collections_db.get(col_id, {})
        col_ms = col_data.get("interval_ms", None)
        if col_ms is None:
            col_ms = int(getattr(self, "_main_interval_ms", 2000) or getattr(self.liste, "diaporama_intervalle", 2000) or 2000)

        self.loop_bindings[target_key] = {
            "type": "collection",
            "collection_id": col_id,
            "start": indices[0],
            "end": indices[-1],
            "indices": indices,
            "interval_ms": int(col_ms),
        }
        self._activate_loop(target_key, jump_to_start=jump_to_start, auto_play=auto_play)


    def _on_kp0_start_record(self, event=None):
        """
        KP_0 :
        - Si Ctrl est enfoncé : démarre (ou finalise) la création d'une Collection.
        - Si une création de Collection est déjà en cours (initiée par Ctrl+0) : finalise et sauvegarde la Collection (sans la lancer).
        - Sinon : arme l'enregistrement d'une boucle classique (la prochaine pression 1..9 marque le début).
        """
        if event is not None and (int(getattr(event, "state", 0) or 0) & 0x0004):
            return self._on_ctrl_kp0_start_collection(event)

        if self._check_kp_debounce():
            return "break"

        if getattr(self.liste, "sub_list_playback", False):
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        # Si une création de Collection (Ctrl+0) est en cours, appuyer sur 0 finalise la collection !
        if getattr(self, "collection_recording", False) and self.collection_start_index is not None:
            return self._finish_collection_recording()

        self.loop_recording = True
        self.loop_record_key = None
        self.loop_start_index = None
        self.video_loop_start_time = None

        if self.liste.is_current_video() and getattr(self, "vh", None):
            cur_t = self.vh.current_time
            m, s = divmod(int(cur_t), 60)
            self.root.title(f"PicDj — Enreg. boucle vidéo: appuie 1..9 pour fixer le début (actuel: {m:02d}:{s:02d})")
        else:
            self.root.title("PicDj — Enreg. boucle: appuie 1..9 pour le début")
        return "break"

    def _on_kp_digit(self, key: int, event=None):
        # Si Ctrl est maintenu (et qu'on n'est pas déjà routé), déléguer au handler Ctrl+1..9
        if event is not None and (int(getattr(event, "state", 0) or 0) & 0x0004):
            return self._on_ctrl_kp_digit(key, event)

        if self._check_kp_debounce():
            return "break"

        if getattr(self.liste, "sub_list_playback", False):
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        if not getattr(self.liste, "image_list", None):
            self.root.title("PicDj — Aucun média")
            return "break"

        cur_idx = int(getattr(self.liste, "current_index", -1))
        if cur_idx < 0 or cur_idx >= len(self.liste.image_list):
            self.root.title("PicDj — Index invalide")
            return "break"

        is_vid = self.liste.is_current_video()

        # Enregistrement ?
        if self.loop_recording:
            if is_vid and getattr(self, "vh", None):
                cur_t = self.vh.current_time
                if self.loop_record_key is None:
                    self.loop_record_key = key
                    self.video_loop_start_time = cur_t
                    m, s = divmod(int(cur_t), 60)
                    self.root.title(f"PicDj — Boucle Vidéo {key}: début = {m:02d}:{s:02d}. Re-appuie {key} pour la fin.")
                    return "break"

                if self.loop_record_key == key:
                    start_t = self.video_loop_start_time if self.video_loop_start_time is not None else 0.0
                    end_t = cur_t
                    if start_t > end_t:
                        start_t, end_t = end_t, start_t
                    interval_ms = int(getattr(self.liste, "diaporama_intervalle", 2000) or 2000)
                    
                    self.loop_bindings[key] = {
                        "type": "video_subloop",
                        "video_path": str(self.liste.get_current_path()),
                        "start_time": start_t,
                        "end_time": end_t,
                        "interval_ms": interval_ms
                    }

                    self.loop_recording = False
                    self.loop_record_key = None
                    self.video_loop_start_time = None

                    self._activate_loop(key, jump_to_start=True)
                    return "break"

                self.loop_record_key = key
                self.video_loop_start_time = cur_t
                m, s = divmod(int(cur_t), 60)
                self.root.title(f"PicDj — Boucle Vidéo {key}: début = {m:02d}:{s:02d}. Re-appuie {key} pour la fin.")
                return "break"

            else:
                # Boucle sur une plage d'images
                if self.loop_record_key is None:
                    self.loop_record_key = key
                    self.loop_start_index = cur_idx
                    self.root.title(f"PicDj — Boucle {key}: début = #{cur_idx}. Re-appuie {key} pour la fin.")
                    return "break"

                if self.loop_record_key == key:
                    start = int(self.loop_start_index)
                    end = int(cur_idx)
                    interval_ms = int(getattr(self.liste, "diaporama_intervalle", 2000) or 2000)
                    self.loop_bindings[key] = {"type": "image_range", "start": start, "end": end, "interval_ms": interval_ms}

                    self.loop_recording = False
                    self.loop_record_key = None
                    self.loop_start_index = None

                    try:
                        if start <= end:
                            segment_paths = self.liste.image_list[start:end+1]
                        else:
                            segment_paths = self.liste.image_list[start:] + self.liste.image_list[:end+1]
                        self.ih.cache.start_prewarm_async(segment_paths)
                    except Exception:
                        pass

                    self._activate_loop(key, jump_to_start=True)
                    return "break"

                self.loop_record_key = key
                self.loop_start_index = cur_idx
                self.root.title(f"PicDj — Boucle {key}: début = #{cur_idx}. Re-appuie {key} pour la fin.")
                return "break"

        # Pas en enregistrement : activer la boucle
        if key in self.loop_bindings:
            self._activate_loop(key, jump_to_start=True)
            return "break"

        self.root.title(f"PicDj — Aucune boucle sur {key}")
        return "break"

    def _on_kp_decimal_exit(self, event=None):
        """KP '.' : quitter la boucle ou collection active (ou annuler un enregistrement en cours)."""
        if getattr(self, "collection_recording", False) or getattr(self, "loop_recording", False):
            self.collection_recording = False
            self.collection_start_index = None
            self.loop_recording = False
            self.loop_record_key = None
            self.loop_start_index = None
            self.video_loop_start_time = None
            self._update_collection_ui_indicators()
            self.root.title("PicDj — Enregistrement annulé (.)")
            return "break"

        if self.active_loop_key is not None:
            key = self.active_loop_key
            data = self.loop_bindings.get(key) if key in self.loop_bindings else None
            is_col = (data.get("type") == "collection") if isinstance(data, dict) else (key == "collection")
            self._deactivate_loop()
            if is_col:
                self.root.title(f"PicDj — Boucle {key} (Collection) quittée (.)")
            else:
                self.root.title(f"PicDj — Boucle {key} quittée (.)")
            return "break"
        self.root.title("PicDj — Aucune boucle ou collection active")
        return "break"

    def _activate_loop(self, key: int, jump_to_start: bool = True, auto_play: bool = True):
        data = self.loop_bindings.get(key)
        if not data:
            self.root.title(f"PicDj — Aucune boucle sur {key}")
            return

        # Par défaut, aucune boucle ping-pong à l'entrée d'une boucle
        self.ping_pong_active = False
        if getattr(self, "vh", None):
            self.vh.set_ping_pong(False, reload_if_needed=False)

        self.active_loop_key = key
        all_loops_suffix = " [Sequential Mode 🔄]" if self.all_loops_active else ""

        if self._interval_backup is None:
            try:
                self._interval_backup = int(self.liste.diaporama_intervalle or 2000)
            except Exception:
                self._interval_backup = 2000

        try:
            loop_ms = data.get("interval_ms", None)
            if loop_ms is None:
                loop_ms = int(getattr(self, "_main_interval_ms", 2000) or 2000)
            self.liste.diaporama_intervalle = int(loop_ms)
        except Exception:
            self.liste.diaporama_intervalle = int(getattr(self, "_main_interval_ms", 2000) or 2000)

        # Cas Boucle Vidéo Sub-segment
        if data.get("type") == "video_subloop":
            v_path = Path(data.get("video_path", ""))
            start_t = float(data.get("start_time", 0.0))
            end_t = float(data.get("end_time", 0.0))

            if v_path in self.liste.image_list:
                self.liste.current_index = self.liste.image_list.index(v_path)
                self.root.charger_image_courante()

            if getattr(self, "vh", None):
                self.vh.set_loop_bounds(start_t, end_t)
                self.vh.seek(start_t)
                if auto_play:
                    self.vh.start_playback()

            sm, ss = divmod(int(start_t), 60)
            em, es = divmod(int(end_t), 60)
            self.root.title(f"PicDj — ▶️ Boucle Vidéo {key} [{sm:02d}:{ss:02d} -> {em:02d}:{es:02d}]{all_loops_suffix}")
            return

        # Cas Boucle Collection d'images persistante
        if data.get("type") == "collection":
            col_id = data.get("collection_id")
            if not col_id or col_id not in self.collections_db:
                self.root.title(f"PicDj — ⚠️ Collection de la boucle {key} introuvable")
                return

            indices = self._resolve_collection_indices(col_id)
            if not indices:
                self.root.title(f"PicDj — ⚠️ Images de la collection {key} introuvables")
                return

            data["indices"] = indices
            start = indices[0]
            end = indices[-1]
            data["start"] = start
            data["end"] = end

            # Vider la file de prédiction aléatoire pour qu'elle se recalcule sur la collection
            self._random_lookahead = []
            self._next_random_index = None

            try:
                segment_paths = [self.liste.image_list[i] for i in indices if 0 <= i < len(self.liste.image_list)]
                self.ih.cache.start_prewarm_async(segment_paths)
            except Exception:
                pass

            n = len(self.liste.image_list)
            if jump_to_start and 0 <= start < n:
                self.liste.current_index = start
                try:
                    self.root.charger_image_courante()
                except Exception:
                    pass

            if auto_play:
                self.liste.play_mode = True
                if getattr(self, "music_manager", None):
                    self.music_manager.unpause()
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

            self.root.title(
                f"PicDj — ▶️ Boucle {key} (Collection : {len(indices)} images) "
                f"[#{start}→#{end}] @ {self.liste.diaporama_intervalle} ms{all_loops_suffix}"
            )
            return

        # Cas Boucle d'Images
        try:
            start = int(data.get("start", 0))
            end   = int(data.get("end", 0))
        except Exception:
            self.root.title(f"PicDj — Boucle {key} invalide")
            return

        n = len(self.liste.image_list)
        if jump_to_start and 0 <= start < n:
            self.liste.current_index = start
            try:
                self.root.charger_image_courante()
            except Exception:
                pass

        if auto_play:
            self.liste.play_mode = True
            if getattr(self, "music_manager", None):
                self.music_manager.unpause()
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

        self.root.title(f"PicDj — ▶️ Boucle {key} [{start}→{end}] @ {self.liste.diaporama_intervalle} ms{all_loops_suffix}")

    def _deactivate_loop(self):
        key = self.active_loop_key
        self.active_loop_key = None
        self.all_loops_active = False
        if "collection" in self.loop_bindings:
            del self.loop_bindings["collection"]

        # Vider la file de prédiction aléatoire pour revenir sur toute la liste
        self._random_lookahead = []
        self._next_random_index = None

        # Réinitialiser le ping-pong en sortant de la boucle (ne pas mémoriser)
        self.ping_pong_active = False
        if getattr(self, "vh", None):
            self.vh.set_ping_pong(False, reload_if_needed=False)

        if getattr(self, "vh", None):
            self.vh.clear_loop_bounds()

        restored = None
        if self._interval_backup is not None:
            try:
                restored = int(self._interval_backup)
            except Exception:
                restored = None
            finally:
                self._interval_backup = None

        if restored is not None:
            try:
                self.liste.diaporama_intervalle = restored
            except Exception:
                pass
            try:
                self._main_interval_ms = int(self.liste.diaporama_intervalle)
            except Exception:
                self._main_interval_ms = restored
        else:
            try:
                self._main_interval_ms = int(self.liste.diaporama_intervalle or 2000)
            except Exception:
                self._main_interval_ms = 2000

        if getattr(self.liste, "play_mode", False):
            self._reset_play_timer()

        if key in self.loop_bindings and self.loop_bindings[key].get("type") == "collection":
            self.root.title(f"PicDj — Boucle {key} (Collection) arrêtée")
        elif key == "collection":
            self.root.title("PicDj — Collection arrêtée")
        else:
            self.root.title("PicDj — Boucle arrêtée" + (f" (touche {key})" if key else ""))


    def _loop_manual_next_prev(self, cur: int, direction: int) -> int:
        """
        direction = +1 (suivant) ou -1 (précédent)
        Retourne le prochain index en restant STRICTEMENT dans la boucle ou collection active.
        Supporte aussi le cas start > end (boucle qui wrap).
        """
        if self.active_loop_key is None or self.active_loop_key not in self.loop_bindings:
            return cur

        n = len(self.liste.image_list)
        if n <= 0:
            return cur

        data = self.loop_bindings[self.active_loop_key]
        if data.get("type") == "collection":
            pool = self._get_loop_indices(self.active_loop_key)
            if not pool:
                return cur
            if cur in pool:
                pos = pool.index(cur)
                return pool[(pos + direction) % len(pool)]
            return pool[0]

        start = max(0, min(int(data["start"]), n - 1))
        end   = max(0, min(int(data["end"]),   n - 1))

        # Cas simple : segment linéaire
        if start <= end:
            if cur < start or cur > end:
                return start  # si on est hors boucle, on recolle au début
            nxt = cur + direction
            if nxt > end:
                return start
            if nxt < start:
                return end
            return nxt

        # Cas wrap : segment = [start..n-1] U [0..end]
        in_loop = (cur >= start) or (cur <= end)
        if not in_loop:
            return start

        nxt = cur + direction
        if direction > 0:
            # avancer
            if cur >= start and cur < n - 1:
                return nxt
            if cur == n - 1:
                return 0 if end >= 0 else start
            # cur dans [0..end]
            if cur < end:
                return nxt
            if cur == end:
                return start
        else:
            # reculer
            if cur > 0 and cur <= end:
                return nxt
            if cur == 0:
                return n - 1
            # cur dans [start..n-1]
            if cur > start:
                return nxt
            if cur == start:
                return end

        return cur

    def remove_and_discard_image(self, event=None):
        if not getattr(self.liste, "image_list", None) or self.liste.current_index == -1:
            return "break"

        idx = int(self.liste.current_index)
        try:
            current_path = self.liste.image_list[idx]
        except Exception:
            return "break"

        # 1. Déplacer le fichier physiquement
        try:
            rebus_dir = current_path.parent / "rebus"
            rebus_dir.mkdir(parents=True, exist_ok=True)
            new_path = rebus_dir / current_path.name
            shutil.move(str(current_path), str(new_path))
        except Exception as e:
            self.root.title(f"Erreur Rebus : {e}")
            return "break"

        # 2. Retirer de la sub_list si présente
        if getattr(self.liste, "sub_list", None) and current_path in self.liste.sub_list:
            try:
                self.liste.sub_list.remove(current_path)
            except ValueError:
                pass

        # 3. Retirer de la image_list (la liste courante visible)
        try:
            if 0 <= idx < len(self.liste.image_list) and self.liste.image_list[idx] == current_path:
                del self.liste.image_list[idx]
            else:
                if current_path in self.liste.image_list:
                    self.liste.image_list.remove(current_path)
        except Exception:
            pass

        # Si le mode sublist est actif mais qu'on a un backup principal
        if getattr(self, "_main_backup", None) and current_path in self._main_backup:
            try:
                self._main_backup.remove(current_path)
            except ValueError:
                pass

        # 3b. Retirer aussi des collections persistantes si l'image faisait partie d'une collection
        norm_discarded = self._norm_path(current_path)
        if norm_discarded in self.image_to_collection:
            col_id = self.image_to_collection.get(norm_discarded)
            col_data = self.collections_db.get(col_id)
            if isinstance(col_data, dict):
                new_paths = [p for p in col_data.get("paths", []) if self._norm_path(p) != norm_discarded]
                if new_paths:
                    col_data["paths"] = new_paths
                else:
                    del self.collections_db[col_id]
                self._rebuild_collection_index()
                self._save_collections_to_disk()

        # 4. Ajuster les index dans les loops (self.loop_bindings)
        to_delete_loops = []
        n = len(self.liste.image_list) # nouvelle taille
        
        for key, data in list(self.loop_bindings.items()):
            try:
                if data.get("type") == "collection":
                    col_id = data.get("collection_id")
                    new_indices = self._resolve_collection_indices(col_id) if col_id else []
                    if not new_indices:
                        to_delete_loops.append(key)
                    else:
                        data["indices"] = new_indices
                        data["start"] = new_indices[0]
                        data["end"] = new_indices[-1]
                    continue

                start = data["start"]
                end = data["end"]
                
                # size before we deleted
                if start <= end:
                    size = end - start + 1
                else:
                    size = (n + 1) - start + end + 1
                    
                if size <= 1 and (idx == start or idx == end):
                    to_delete_loops.append(key)
                    continue
                    
                new_start = start - 1 if start > idx else start
                
                new_end = end
                if end > idx:
                    new_end -= 1
                elif end == idx:
                    new_end -= 1
                    if new_end < 0:
                        if start <= end: 
                            pass # Caught by size <= 1 normally
                        else:
                            # Wrap around went past 0
                            new_end = n - 1
                
                # Reclamp limits
                new_start = max(0, min(new_start, n - 1 if n > 0 else 0))
                new_end = max(0, min(new_end, n - 1 if n > 0 else 0))
                
                data["start"] = new_start
                data["end"] = new_end
            except Exception:
                pass
                
        for k in to_delete_loops:
            if k in self.loop_bindings:
                del self.loop_bindings[k]
            if self.active_loop_key == k:
                self._deactivate_loop()

        # 5. Stopper timers existants
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        # 6. Gérer l'affichage de l'image suivante
        if n == 0:
            self.liste.current_index = -1
            self.root.title("PicDj — Rebus (Plus de médias)")
            try:
                if hasattr(self, "vh") and self.vh:
                    self.vh.fermer()
            except Exception:
                pass
            try:
                if hasattr(self.root, "mcm") and self.root.mcm:
                    self.root.mcm.clear_all()
            except Exception:
                pass
            try:
                self.ih.original = None
                self.ih.tk = None
                self.ui.render_fit()
            except Exception:
                pass
            return "break"

        if (
            self.active_loop_key is not None
            and self.active_loop_key in self.loop_bindings
            and self.loop_bindings[self.active_loop_key].get("type") == "collection"
        ):
            pool = self._get_loop_indices(self.active_loop_key)
            if pool:
                next_candidates = [i for i in pool if i >= idx]
                new_idx = next_candidates[0] if next_candidates else pool[0]
            else:
                new_idx = idx if idx < n else 0
        else:
            new_idx = idx if idx < n else 0

        self.liste.current_index = new_idx
        self.liste.previous_index = (new_idx - 1) % n

        # Afficher la nouvelle image
        try:
            self.root.charger_image_courante()
            self.root.title(f"PicDj — L'image a été déplacée dans 'rebus' 🗑️")
        except Exception:
            pass

        # Repartir la lecture si elle était active
        if getattr(self.liste, "play_mode", False):
            try:
                self.play_after_id = self.root.after(self.liste.diaporama_intervalle, self.play_next_image)
            except Exception:
                self.play_after_id = None

        return "break"

    def ouvrir_dialogue_compte(self, event=None):
        """Ouvre l'interface de gestion du compte LouisCo Numérique et de licence."""
        try:
            from license_checker import get_license_status, show_login_fallback_dialog
            st = get_license_status()
            show_login_fallback_dialog(st)
        except Exception as e:
            print(f"[PicDJ] Erreur ouverture compte : {e}")
        return "break"

    def save_session(self, event=None):
        """Sauvegarde l'état actuel de l'application dans un fichier JSON sur le Bureau."""
        try:
            # --- Préparer les données d'images ---
            # Si on est en mode sublist, la "vraie" liste principale est dans _main_backup
            if getattr(self.liste, "sub_list_playback", False) and self._main_backup is not None:
                full_image_list = self._main_backup
                # Retrouver l'index dans la liste principale via le chemin courant
                current_path = self.liste.get_current_path()
                if current_path in full_image_list:
                    save_current_index = full_image_list.index(current_path)
                else:
                    save_current_index = -1
            else:
                full_image_list = self.liste.image_list
                save_current_index = self.liste.current_index

            # --- Préparer l'intervalle ---
            # Si une boucle est active, l'intervalle global est dans _interval_backup
            if self.active_loop_key is not None and self._interval_backup is not None:
                save_interval = self._interval_backup
            else:
                save_interval = self.liste.diaporama_intervalle

            data = {
                "version": "1.1",
                "timestamp": datetime.now().isoformat(),
                "images": {
                    "image_list": [str(p) for p in full_image_list],
                    "sub_list": [str(p) for p in self.liste.sub_list],
                    "current_index": save_current_index,
                    "sub_list_playback": self.liste.sub_list_playback,
                    "play_mode": self.liste.play_mode,
                    "random_play": self.liste.random_play,
                    "reverse_play": self.liste.reverse_play,
                    "interval_ms": save_interval
                },
                "music": {
                    "playlist": [str(p) for p in self.music_manager.playlist] if self.music_manager else [],
                    "current_index": self.music_manager.current_index if self.music_manager else -1,
                    "volume": self.music_manager.current_volume if self.music_manager else 0.5,
                    "muted": self.music_manager.is_muted if self.music_manager else False,
                    "position_ms": self.music_manager.get_position_ms() if self.music_manager else 0
                },
                "loops": {
                    "bindings": {str(k): v for k, v in self.loop_bindings.items() if isinstance(k, int)},
                    "active_loop_key": self.active_loop_key if isinstance(self.active_loop_key, int) else None,
                    "all_loops_active": self.all_loops_active
                },
                "collections": self.collections_db,
                "video": {
                    "volume": self.vh.video_volume if getattr(self, "vh", None) else 1.0,
                    "muted": self.vh.video_muted if getattr(self, "vh", None) else False,
                    "loop_entire_video": getattr(self.vh, "loop_entire_video", False) if getattr(self, "vh", None) else False
                },
                "ui": {
                    "ping_pong_active": self.ping_pong_active
                }
            }

            # Déterminer le chemin du Bureau
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            filename = f"PicDj_Session_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.json"
            save_path = os.path.join(desktop, filename)

            # Écrire le fichier
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4, ensure_ascii=False)

            self.root.title(f"PicDj — Session sauvegardée sur le Bureau ✅")
        except Exception as e:
            self.root.title(f"PicDj — Erreur sauvegarde : {e}")
            print(f"Erreur save_session: {e}")
        return "break"

    def load_session(self, file_path):
        """Charge une session à partir d'un fichier JSON, en ignorant les fichiers manquants."""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # --- 1. Images ---
            img_data = data.get("images", {})
            
            # Filtrer les images existantes
            raw_list = img_data.get("image_list", [])
            self.liste.image_list = [Path(p) for p in raw_list if Path(p).exists()]
            
            raw_sub = img_data.get("sub_list", [])
            self.liste.sub_list = [Path(p) for p in raw_sub if Path(p).exists()]
            
            self.liste.current_index = img_data.get("current_index", -1)
            # Ajuster l'index si la liste a rétréci
            if self.liste.current_index >= len(self.liste.image_list):
                self.liste.current_index = 0 if self.liste.image_list else -1
            
            is_sublist_active = img_data.get("sub_list_playback", False)
            self.liste.sub_list_playback = is_sublist_active
            self.liste.random_play = img_data.get("random_play", False)
            self.liste.reverse_play = img_data.get("reverse_play", False)
            self.liste.diaporama_intervalle = img_data.get("interval_ms", 2000)
            self._main_interval_ms = self.liste.diaporama_intervalle # resync vitesse globale
            self._random_lookahead = []
            self._next_random_index = None

            # SI MODE SUBLIST ACTIF : on doit configurer l'EventHandler pour qu'il puisse "quitter"
            if is_sublist_active:
                # 1) Backup de la liste principale (telle que chargée du JSON)
                self._main_backup = list(self.liste.image_list)
                self._main_backup_current = self.liste.get_current_path()
                
                # 2) Swapper la liste active pour la sublist
                self.liste.image_list = list(self.liste.sub_list)
                
                # 3) Recaler l'index sur l'image courante à l'intérieur de la sublist
                target = self._main_backup_current
                if target and target in self.liste.image_list:
                    self.liste.current_index = self.liste.image_list.index(target)
                else:
                    self.liste.current_index = 0 if self.liste.image_list else -1

            # --- 2. Boucles & Collections ---
            session_cols = data.get("collections")
            if isinstance(session_cols, dict) and session_cols:
                self.collections_db.update(session_cols)
                self._rebuild_collection_index()
                self._save_collections_to_disk()

            loop_data = data.get("loops", {})
            raw_bindings = loop_data.get("bindings", {})
            # Reconvertir les clés numériques en int
            self.loop_bindings = {int(k): v for k, v in raw_bindings.items() if str(k).isdigit()}
            raw_active = loop_data.get("active_loop_key")
            self.active_loop_key = int(raw_active) if (raw_active is not None and str(raw_active).isdigit()) else None
            
            # SI BOUCLE ACTIVE : configurer le backup de vitesse pour pouvoir "quitter" (.)
            if self.active_loop_key is not None and self.active_loop_key in self.loop_bindings:
                # On sauvegarde la vitesse globale restaurée
                self._interval_backup = self.liste.diaporama_intervalle
                # On applique la vitesse spécifique de la boucle
                loop_ms = self.loop_bindings[self.active_loop_key].get("interval_ms")
                if loop_ms is not None:
                    self.liste.diaporama_intervalle = int(loop_ms)
            
            self.all_loops_active = loop_data.get("all_loops_active", False)

            # --- 3. Vidéo ---
            v_data = data.get("video", {})
            if getattr(self, "vh", None):
                self.vh.set_volume(v_data.get("volume", 1.0))
                self.vh.video_muted = v_data.get("muted", False)
                self.vh.loop_entire_video = v_data.get("loop_entire_video", False)

            # --- 4. UI ---
            ui_data = data.get("ui", {})
            self.ping_pong_active = ui_data.get("ping_pong_active", False)

            # --- 5. Musique ---
            m_data = data.get("music", {})
            if self.music_manager:
                self.music_manager.clear_playlist()
                raw_music = m_data.get("playlist", [])
                valid_music = [Path(p) for p in raw_music if Path(p).exists()]
                self.music_manager.add_tracks(valid_music)
                
                m_idx = m_data.get("current_index", -1)
                m_vol = m_data.get("volume", 0.5)
                m_pos_ms = m_data.get("position_ms", 0)
                
                self.music_manager.set_volume(m_vol)
                if m_data.get("muted", False):
                    self.music_manager.toggle_mute()
                
                if 0 <= m_idx < len(self.music_manager.playlist):
                    # Reprendre à la position (converti en secondes pour play())
                    self.music_manager.play_track(m_idx, start_time=m_pos_ms / 1000.0)
                
            # --- 6. Finalisation & Démarrage de la lecture ---
            # Activer la lecture globale continue pour la session chargée
            self.liste.play_mode = True

            # Charger le média courant
            if self.liste.image_list and self.liste.current_index != -1:
                self.root.charger_image_courante()
            else:
                self.ui.render_fit()

            # Lancer le lecteur vidéo ou le timer diaporama
            if self.liste.is_current_video():
                if getattr(self, "vh", None):
                    self.vh.start_playback()
            else:
                self._reset_play_timer()

            if getattr(self, "music_manager", None):
                self.music_manager.unpause()

            self.root.title(f"PicDj — Session chargée et lecture démarrée ({os.path.basename(file_path)}) ▶️")


        except Exception as e:
            self.root.title(f"PicDj — Erreur chargement : {e}")
            print(f"Erreur load_session: {e}")

    # --- Vidéo vers Images ---

    def finaliser_extraction_video(self, folder_path: Path):
        """
        Appelée quand VideoExtractor a terminé.
        Simule un 'drop' de dossier complet pour s'assurer que PicDj voit tout.
        """
        if not folder_path.exists():
            return

        extensions = [".jpg", ".jpeg", ".png"]
        # Lister TOUTES les images finales
        all_frames = sorted(
            [p for p in folder_path.iterdir() if p.suffix.lower() in extensions],
            key=lambda x: x.name.lower()
        )

        if not all_frames:
            return

        # S'assurer que ces images sont bien dans la liste globale (sans doublons)
        existing = set(self.liste.image_list)
        to_add = [p for p in all_frames if p not in existing]
        
        if to_add:
            self.liste.image_list.extend(to_add)

        # Si l'utilisateur est au début (ou n'a pas bougé), on se place sur la 1ère frame
        # pour être sûr que le diaporama commence bien au début de la vidéo.
        if self.liste.current_index == -1 or (self.liste.current_index == 0 and len(self.liste.image_list) == len(all_frames)):
            self.liste.current_index = 0
            self.root.charger_image_courante()

        # Resynchronisation forcée du système de navigation pour le diaporama
        if self.liste.image_list:
            n = len(self.liste.image_list)
            self.liste.previous_index = (self.liste.current_index - 1) % n
            
        print(f"Finalisation terminée : {len(all_frames)} images synchronisées.")


    