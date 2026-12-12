
import sys
import threading
from tkinterdnd2 import DND_FILES
import tempfile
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

        # --- Boucles de médias (pavé num) ---
        self.loop_recording = False          # armé par KP_0
        self.loop_record_key = None          # touche 1..9 en cours d’enreg
        self.loop_start_path = None
        # 1..9 -> dict(...)
        self.loop_bindings = {}
        self.active_loop_key = None          # touche active (1..9) si une boucle joue
        self._interval_backup = None         # pour restaurer la vitesse globale
        self._main_interval_ms = int(getattr(self.liste, "diaporama_intervalle", 2000) or 2000)
        self.all_loops_active = False       # mode "Toutes les boucles" (toggle avec *)

        # --- Collections persistantes (images ou vidéos) ---
        self.collection_recording = False    # armé par Ctrl + KP_0 (ou Ctrl + 0)
        self.collection_start_path = None
        self.collections_db = {}             # col_id -> {"id": col_id, "paths": [...], "interval_ms": int, "created_at": str}
        self.media_to_collection = {}        # norm_path -> col_id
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

        # --- Boucles de médias (KP_0, KP_1..9, KP_Decimal) ---
        self._bind_keypad_loops()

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

    def _bind_keypad_loops(self):
        # KP_0 : armer enregistrement (NumLock ON/OFF)
        for name in ("<KP_0>", "<KP_Insert>"):
            self.root.bind(name, self._on_kp0_start_record)

        # Ctrl + KP_0 (ou Ctrl + 0) : armer l'enregistrement d'une collection persistante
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

        for name in ("<KP_Decimal>", "<KP_Delete>", "<Delete>", "<Control-KP_Decimal>", "<Control-KP_Delete>"):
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
        if is_vid and self.vh and not self.file_loop_active:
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
        if self.vh and not self.file_loop_active:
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
            if ks in ("KP_Subtract", "minus", "underscore") or ch in ("-", "_") or kc in (109, 189):
                return self.ralentir(event)

            # --- Slash du pavé numérique ---
            if ks in ("KP_Divide", "KP_Slash", "slash", "division") or ch == "/" or kc in (111, 191):
                return self.toggle_ping_pong(event)

            # --- Sortie boucle/collection via '.' du pavé numérique ---
            # Variantes courantes:
            #  - keysym: KP_Decimal (NumLock ON), KP_Delete (NumLock OFF), KP_Separator (certaines locales ,)
            #  - Windows keycode: 110 (VK_DECIMAL)
            if ks in ("KP_Decimal", "KP_Delete", "KP_Separator", "Delete") or kc == 110:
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

        if self.vh and not self.file_loop_active:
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
        self._random_lookahead = []
        self._next_random_index = None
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

    @property
    def file_loop_active(self):
        data = self.loop_bindings.get(self.active_loop_key)
        return bool(data and data.get("type") != "video_subloop")

    def _loop_indices(self, data):
        paths = self.liste.image_list
        if not paths or not isinstance(data, dict):
            return []
        kind = data.get("type")
        if kind in ("collection", "video_range"):
            return data.get("indices", [])
        if kind == "video_subloop":
            video_path = data.get("video_path")
            try:
                return [paths.index(Path(video_path))] if video_path else []
            except ValueError:
                return []

        try:
            start = max(0, min(int(data["start"]), len(paths) - 1))
            end = max(0, min(int(data["end"]), len(paths) - 1))
        except (KeyError, TypeError, ValueError):
            return []
        if start <= end:
            return range(start, end + 1)
        return [*range(start, len(paths)), *range(end + 1)]

    def _get_loop_indices(self, key=None):
        """Renvoie les indices de lecture dans l'ordre de la boucle."""
        if key is None and self.all_loops_active:
            return list(dict.fromkeys(
                idx
                for slot in sorted(k for k in self.loop_bindings if isinstance(k, int))
                if self.loop_bindings[slot].get("type") != "video_subloop"
                for idx in self._loop_indices(self.loop_bindings[slot])
            ))
        return self._loop_indices(self.loop_bindings.get(self.active_loop_key if key is None else key))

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

    def _uses_slideshow_timer(self):
        return not self.liste.is_current_video() or (
            self.audio_sync_active and self.active_loop_key not in self.loop_bindings
        )

    def _reset_play_timer(self):
        """
        Si la lecture est active, annule le timer courant et le re-planifie
        à partir de zéro (diaporama_intervalle).
        Les vidéos d'une boucle de fichiers avancent à la fin de la lecture VLC.
        """
        if getattr(self, "play_after_id", None) is not None:
            try:
                self.root.after_cancel(self.play_after_id)
            except Exception:
                pass
            self.play_after_id = None

        if not self.liste.play_mode or not self._uses_slideshow_timer():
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

    def pingpong_neighbors(self):
        """Priorité aux deux commandes manuelles, sans consommer le tirage."""
        paths = self.liste.image_list
        cur = self.liste.current_index
        if not 0 <= cur < len(paths) or self.file_loop_active:
            return []
        if self.liste.random_play:
            self._ensure_random_lookahead()
            ahead = self._random_lookahead
            prev = self.liste.previous_index
            if prev == cur or not 0 <= prev < len(paths):
                prev = (cur - 1) % len(paths)
            indices = [*ahead[:1], prev, *ahead[1:4]]
        else:
            indices = [(cur + step) % len(paths) for step in (1, -1, 2, -2, 3, 4)]
        return list(dict.fromkeys(paths[i] for i in indices if 0 <= i < len(paths)
                                  and paths[i] != paths[cur] and self.liste.is_video_path(paths[i])))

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
        pool = self._get_loop_indices(self.active_loop_key) if self.file_loop_active else range(total)
        if cur_idx not in pool:
            pool = range(total)
        position = pool.index(cur_idx)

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
                idx = pool[(position + step * direction) % len(pool)]
                p = self.liste.image_list[idx]
                if p not in paths:
                    paths.append(p)

        # Médias précédents (dans la direction opposée)
        for step in range(1, lookbehind + 1):
            idx = pool[(position - step * direction) % len(pool)]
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
        if not self.liste.is_current_video():
            return

        if self.file_loop_active:
            if self.liste.play_mode:
                self.play_next_image()
            return

        if self.active_loop_key is not None or (self.vh and self.vh.ping_pong_active):
            return

        if self.vh and self.vh.loop_entire_video:
            if not getattr(self.vh, "is_playing", False):
                self.vh.start_playback()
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
        if self.active_loop_key in self.loop_bindings:
            indices = self._get_loop_indices(self.active_loop_key)
            if indices:
                self.liste.current_index = indices[0]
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
        if self.active_loop_key in self.loop_bindings:
            indices = self._get_loop_indices(self.active_loop_key)
            if indices:
                self.liste.current_index = indices[-1]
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

            self._reset_play_timer()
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

        if self.file_loop_active:
            nxt = self._next_loop_index(cur)
            if nxt is None:
                return  # Le passage à la boucle suivante a déjà chargé son premier média.
        elif self.active_loop_key in self.loop_bindings:
            return  # Une sous-boucle vidéo déjà enregistrée est gérée par VLC.
        elif self.liste.is_current_video() and self.vh and (self.vh.loop_entire_video or self.vh.ping_pong_active):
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

        self._reset_play_timer()

    def _next_loop_index(self, current):
        if self.liste.random_play:
            self._ensure_random_lookahead()
            return self._random_lookahead.pop(0)

        indices = self._get_loop_indices(self.active_loop_key)
        if not indices:
            return current
        direction = -1 if self.liste.reverse_play else 1
        if current not in indices:
            return indices[0] if direction == 1 else indices[-1]

        position = indices.index(current) + direction
        if 0 <= position < len(indices):
            return indices[position]
        if self.ping_pong_active and len(indices) > 1:
            self.liste.reverse_play = direction == 1
            return indices[position - 2 * direction]
        if self.all_loops_active:
            next_key = self._get_next_loop_key(self.active_loop_key)
            while next_key != self.active_loop_key:
                if self._activate_loop(next_key, from_end=direction == -1, auto_play=False):
                    return None
                next_key = self._get_next_loop_key(next_key)

        return indices[position % len(indices)]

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
        self._random_lookahead = []
        self._next_random_index = None
        # Si on active le mode random, on sature le sens de lecture à "Normal" (forward)
        if self.liste.random_play:
            self.liste.reverse_play = False

        if self.vh and self.vh.ping_pong_active:
            self.vh.refresh_pingpong_neighbors()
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
        self.all_loops_active = False
        self._interval_backup = None
        self.loop_recording = False
        self.loop_record_key = None
        self.loop_start_path = None
        self.collection_recording = False
        self.collection_start_path = None
        self._update_collection_ui_indicators()
        self.loop_bindings.pop("collection", None)
        for binding in self.loop_bindings.values():
            binding.pop("indices", None)
        self._random_lookahead = []
        self._next_random_index = None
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
                if self.vh and self.liste.is_current_video() and self.vh.is_paused:
                    self.vh.start_playback()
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
            if not self.audio_sync_active or not self._uses_slideshow_timer():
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
                if self.liste.play_mode and self.play_after_id is None:
                    self._reset_play_timer()
            except Exception as e:
                print(f"[EventHandler] Erreur mise à jour BPM UI: {e}")

        try:
            self.root.after(0, _update_ui)
        except Exception:
            pass

    # =========================================================================
    #  SYSTÈME DE COLLECTIONS PERSISTANTES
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
                path = Path(p_str)
                if self.liste.is_video_path(path):
                    continue
                prefix = path.stem.partition("_")[0].lower()
                if prefix:
                    prefix_idx[prefix] = {
                        "col_id": col_id,
                        "count": len(paths),
                    }
        self.media_to_collection = idx
        self.prefix_to_collection = prefix_idx

    def get_collection_info_for_path(self, path):
        """
        Retourne (is_in_col, col_id, col_count, photoshoot_has_col, photoshoot_count)
        Le rapprochement par nom de photoshoot s'applique aux images.
        """
        if not path:
            return False, None, 0, False, 0
        norm_p = self._norm_path(path)
        col_id = self.media_to_collection.get(norm_p)
        if col_id and col_id in self.collections_db:
            cnt = len(self.collections_db[col_id].get("paths", []))
            return True, col_id, cnt, True, cnt
        path = Path(path)
        if self.liste.is_video_path(path):
            return False, None, 0, False, 0
        info = self.prefix_to_collection.get(path.stem.partition("_")[0].lower())
        if info:
            return False, info["col_id"], 0, True, info["count"]
        return False, None, 0, False, 0

    def video_loop_label(self, path):
        if self.loop_recording:
            if self.loop_record_key is None:
                return " | Pavé num. 1–9 pour fixer le premier fichier"
            return f" | Premier fichier {self.loop_start_path.name} · Pavé num. {self.loop_record_key} pour le dernier"

        data = self.loop_bindings.get(self.active_loop_key)
        if data:
            label = f" | Boucle {self.active_loop_key}"
            if data.get("type") == "collection":
                count = len(data.get("indices", []))
                label += f" · Collection de {count} vidéo{'s' if count != 1 else ''}"
            if self.ping_pong_active and self.file_loop_active:
                label += " 🏓 ◀️" if self.liste.reverse_play else " 🏓 ▶️"
            if self.all_loops_active:
                label += " 🔄"
            return label

        in_collection, _, count, _, _ = self.get_collection_info_for_path(path)
        return f" | 📁 Membre d’une collection ({count} vidéo{'s' if count != 1 else ''}) · Ctrl+1–9" if in_collection else ""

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

    def _save_collections_to_disk(self, collections=None):
        """Sauvegarde durablement toutes les collections sur le disque."""
        temp_path = None
        try:
            col_file = self._get_collections_file_path()
            payload = {
                "version": "1.0",
                "updated_at": datetime.now().isoformat(),
                "collections": self.collections_db if collections is None else collections,
            }
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=col_file.parent, delete=False) as f:
                temp_path = Path(f.name)
                json.dump(payload, f, indent=2, ensure_ascii=False)
            temp_path.replace(col_file)
            return True
        except Exception as e:
            print(f"[PicDJ Collections] Erreur sauvegarde collections.json : {e}")
            return False
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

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

    def _collection_selection(self):
        current = self.liste.get_current_path()
        if self.collection_start_path is None or current is None:
            return None
        try:
            first_index = self.liste.image_list.index(self.collection_start_path)
        except ValueError:
            return None

        start, end = sorted((first_index, self.liste.current_index))
        videos = self.liste.is_video_path(self.collection_start_path)
        paths = [p for p in self.liste.image_list[start : end + 1] if self.liste.is_video_path(p) == videos]
        return start, end, videos, paths

    def _update_collection_ui_indicators(self):
        """Affiche l'état de la sélection à chaque changement de média."""
        if not self.collection_recording:
            self.ui.masquer_indicateur_collection()
            return

        selection = self._collection_selection()
        if selection is None:
            self.root.title("PicDj — Le premier fichier de la collection est introuvable (Ctrl+0 pour annuler)")
            return

        start, end, videos, paths = selection
        overwrite = any(self.get_collection_info_for_path(p)[3] for p in paths)
        self.ui.afficher_indicateur_collection(ecrasement_detecte=overwrite)
        media = "vidéo" if videos else "image"
        current = self.liste.get_current_path()
        count = f"{len(paths)} {media}{'s' if len(paths) != 1 else ''}"
        if self.liste.is_video_path(current) != videos:
            hint = f"Placez-vous sur une {media} pour terminer"
        elif overwrite:
            hint = "⚠️ ÉCRASEMENT DÉTECTÉ 🚜 (0 pour confirmer)"
        else:
            hint = "🔴 0 pour enregistrer"
        self.root.title(
            f"PicDj — 📁 Création de collection [#{start}→#{end} · {count}] ({current.name}) "
            f"— {hint} · Ctrl+0 pour annuler"
        )

    def _cancel_collection_recording(self):
        self.collection_recording = False
        self.collection_start_path = None
        self._update_collection_ui_indicators()

    def _on_ctrl_kp0_start_collection(self, event=None):
        """Ctrl+0 fixe le premier fichier ou annule la sélection en cours."""
        if self._check_kp_debounce():
            return "break"

        if self.collection_recording:
            self._cancel_collection_recording()
            self.root.title("PicDj — ❌ Création de collection annulée (Ctrl+0)")
            return "break"

        if self.liste.sub_list_playback:
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        current = self.liste.get_current_path()
        if current is None:
            self.root.title("PicDj — Aucun média affiché pour créer une collection")
            return "break"

        self.loop_recording = False
        self.loop_record_key = None
        self.loop_start_path = None
        self.collection_recording = True
        self.collection_start_path = current
        self._update_collection_ui_indicators()
        return "break"

    def _finish_collection_recording(self):
        """Enregistre la plage dans l'ordre de la liste principale."""
        selection = self._collection_selection()
        if selection is None:
            self._cancel_collection_recording()
            self.root.title("PicDj — Aucun média valide pour cette collection")
            return "break"

        start, end, videos, paths = selection
        if self.liste.is_current_video() != videos:
            self._update_collection_ui_indicators()
            return "break"

        selected = {self._norm_path(p) for p in paths}
        collections = self.collections_db.copy()
        moved_from = set()
        for old_id, old_col in self.collections_db.items():
            if not isinstance(old_col, dict):
                continue
            old_paths = old_col.get("paths", [])
            remaining = [p for p in old_paths if self._norm_path(p) not in selected]
            if len(remaining) == len(old_paths):
                continue
            moved_from.add(old_id)
            if remaining:
                collections[old_id] = {**old_col, "paths": remaining}
            else:
                del collections[old_id]

        col_id = f"col_{int(time.time() * 1000)}_{os.urandom(2).hex()}"
        collections[col_id] = {
            "id": col_id,
            "paths": [os.path.abspath(p) for p in paths],
            "interval_ms": self.liste.diaporama_intervalle,
            "created_at": datetime.now().isoformat(),
        }
        if not self._save_collections_to_disk(collections):
            self.root.title("PicDj — Impossible d'enregistrer la collection (0 pour réessayer)")
            return "break"

        self.collections_db = collections
        self._rebuild_collection_index()
        self._cancel_collection_recording()
        if moved_from:
            self._random_lookahead = []
            self._next_random_index = None
        for key, data in list(self.loop_bindings.items()):
            if data.get("collection_id") in moved_from and not self._refresh_loop_indices(data):
                del self.loop_bindings[key]
                if key == self.active_loop_key:
                    self._deactivate_loop()

        media = "vidéo" if videos else "image"
        count = f"{len(paths)} {media}{'s' if len(paths) != 1 else ''}"
        self.root.title(f"PicDj — ✅ Collection créée ({count}) [#{start}→#{end}]")
        if getattr(self.root, "logger", None):
            self.root.logger.info(f"[Collections] Collection créée ({count}) id={col_id}")
        return "break"

    def _on_ctrl_kp_digit(self, key: int, event=None):
        """Associe la collection du média courant au numéro demandé et la lance."""
        if self._check_kp_debounce():
            return "break"
        if self.liste.sub_list_playback:
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        current = self.liste.get_current_path()
        if current is None:
            self.root.title("PicDj — Aucun média")
            return "break"

        if self.collection_recording:
            self._cancel_collection_recording()

        col_id = self.media_to_collection.get(self._norm_path(current))
        collection = self.collections_db.get(col_id)
        switching_loop = self.active_loop_key is not None and self.active_loop_key != key
        if key in self.loop_bindings and (not collection or switching_loop):
            self._activate_loop(key)
        elif collection:
            self._activate_loop(key, binding={
                "type": "collection",
                "collection_id": col_id,
                "interval_ms": collection.get("interval_ms"),
            })
        else:
            self.root.title(f"PicDj — ⚠️ Aucune collection pour ce média et aucune boucle sur {key}")
        return "break"

    def _refresh_loop_indices(self, data):
        """Résout les boucles qui mémorisent des chemins dans l'ordre enregistré."""
        kind = data.get("type")
        if kind == "collection":
            collection = self.collections_db.get(data.get("collection_id"), {})
            saved_paths = collection.get("paths", [])
        elif kind == "video_range":
            saved_paths = data.get("paths", [])
        else:
            return self._loop_indices(data)

        available = {self._norm_path(p): i for i, p in enumerate(self.liste.image_list)}
        indices = []
        seen = set()
        for saved in saved_paths:
            norm = self._norm_path(saved)
            if norm in seen:
                continue
            seen.add(norm)
            idx = available.get(norm)
            if idx is None:
                if kind != "collection" or not Path(saved).is_file():
                    continue
                idx = len(self.liste.image_list)
                self.liste.image_list.append(Path(saved))
            elif not self.liste.image_list[idx].is_file():
                continue
            indices.append(idx)

        data["indices"] = indices
        return indices

    def _on_kp0_start_record(self, event=None):
        """Arme l'enregistrement d'une boucle ou confirme la collection en cours."""
        if event is not None and (int(getattr(event, "state", 0) or 0) & 0x0004):
            return self._on_ctrl_kp0_start_collection(event)
        if self._check_kp_debounce():
            return "break"
        if self.liste.sub_list_playback:
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"
        if self.collection_recording:
            return self._finish_collection_recording()

        self.loop_recording = True
        self.loop_record_key = None
        self.loop_start_path = None
        self.root.title("PicDj — Enregistrement d'une boucle · Pavé num. 1–9 pour fixer le premier fichier")
        return "break"

    def _on_kp_digit(self, key: int, event=None):
        if event is not None and (int(getattr(event, "state", 0) or 0) & 0x0004):
            return self._on_ctrl_kp_digit(key, event)
        if self._check_kp_debounce():
            return "break"
        if self.liste.sub_list_playback:
            self.root.title("PicDj — Action impossible (mode sublist)")
            return "break"

        current = self.liste.get_current_path()
        if current is None:
            self.root.title("PicDj — Aucun média")
            return "break"

        if not self.loop_recording:
            self._activate_loop(key)
            return "break"

        paths = self.liste.image_list
        if self.loop_record_key != key or self.loop_start_path not in paths:
            self.loop_record_key = key
            self.loop_start_path = current
            self.root.title(f"PicDj — Boucle {key} · Premier fichier {current.name} · Réappuyez sur {key} pour le dernier")
            return "break"

        videos = self.liste.is_video_path(self.loop_start_path)
        if self.liste.is_video_path(current) != videos:
            media = "vidéo" if videos else "image"
            self.root.title(f"PicDj — Placez-vous sur une {media} pour terminer la boucle {key}")
            return "break"

        start = paths.index(self.loop_start_path)
        end = self.liste.current_index
        interval = self.liste.diaporama_intervalle
        if videos:
            segment = paths[start : end + 1] if start <= end else paths[start:] + paths[:end + 1]
            binding = {
                "type": "video_range",
                "paths": [os.path.abspath(p) for p in segment if self.liste.is_video_path(p)],
                "interval_ms": interval,
            }
        else:
            binding = {"type": "image_range", "start": start, "end": end, "interval_ms": interval}

        if self._activate_loop(key, binding=binding):
            self.loop_recording = False
            self.loop_record_key = None
            self.loop_start_path = None
        return "break"

    def _on_kp_decimal_exit(self, event=None):
        """KP '.' : quitter la boucle ou collection active (ou annuler un enregistrement en cours)."""
        if getattr(self, "collection_recording", False) or getattr(self, "loop_recording", False):
            self.collection_recording = False
            self.collection_start_path = None
            self.loop_recording = False
            self.loop_record_key = None
            self.loop_start_path = None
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

    def _activate_loop(self, key: int, *, binding=None, from_end=False, auto_play=True, keep_current=False):
        data = binding if binding is not None else self.loop_bindings.get(key)
        if not data:
            self.root.title(f"PicDj — Aucune boucle sur {key}")
            return False

        indices = self._refresh_loop_indices(data)
        if not indices:
            self.root.title(f"PicDj — ⚠️ Fichiers de la boucle {key} introuvables")
            return False

        kind = data.get("type")
        try:
            interval = int(data.get("interval_ms") or self._main_interval_ms)
            bounds = (float(data["start_time"]), float(data["end_time"])) if kind == "video_subloop" else None
        except (KeyError, TypeError, ValueError):
            self.root.title(f"PicDj — Boucle {key} invalide")
            return False

        self.loop_bindings[key] = data
        self.active_loop_key = key
        self._random_lookahead = []
        self._next_random_index = None
        self.ping_pong_active = False
        self._pre_ping_pong_reverse = None
        if self.vh:
            self.vh.set_ping_pong(False, reload_if_needed=False)
            self.vh.clear_loop_bounds(reload_if_needed=False)
            if bounds is not None:
                self.vh.set_loop_bounds(*bounds, reload_if_needed=False)

        if self._interval_backup is None:
            self._interval_backup = self.liste.diaporama_intervalle
        self.liste.diaporama_intervalle = interval

        if auto_play:
            self.liste.play_mode = True
            if self.music_manager:
                self.music_manager.unpause()

        if not keep_current or self.liste.current_index not in indices:
            self.liste.previous_index = self.liste.current_index
            self.liste.current_index = indices[-1 if from_end else 0]

        if kind == "collection" or (kind == "image_range" and binding is not None):
            images = [self.liste.image_list[i] for i in indices if not self.liste.is_video_path(self.liste.image_list[i])]
            if images:
                self.ih.cache.start_prewarm_async(images)

        self.root.charger_image_courante(from_slideshow=True)
        self._reset_play_timer()
        if not self.liste.is_current_video():
            suffix = f" (Collection · {len(indices)} images)" if kind == "collection" else ""
            self.root.title(f"PicDj — ▶️ Boucle {key}{suffix} @ {self.liste.diaporama_intervalle} ms")
        return True

    def _deactivate_loop(self):
        key = self.active_loop_key
        leaving_video_file_loop = self.file_loop_active and self.liste.is_current_video()
        self.active_loop_key = None
        self.all_loops_active = False
        if "collection" in self.loop_bindings:
            del self.loop_bindings["collection"]

        # Vider la file de prédiction aléatoire pour revenir sur toute la liste
        self._random_lookahead = []
        self._next_random_index = None

        self.ping_pong_active = False
        if self._pre_ping_pong_reverse is not None:
            self.liste.reverse_play = self._pre_ping_pong_reverse
            self._pre_ping_pong_reverse = None

        if self.vh:
            self.vh.set_ping_pong(False, reload_if_needed=False)
            if leaving_video_file_loop:
                self.vh.finish_file_loop()
            else:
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

        self._reset_play_timer()

        if key in self.loop_bindings and self.loop_bindings[key].get("type") == "collection":
            self.root.title(f"PicDj — Boucle {key} (Collection) arrêtée")
        elif key == "collection":
            self.root.title("PicDj — Collection arrêtée")
        else:
            self.root.title("PicDj — Boucle arrêtée" + (f" (touche {key})" if key else ""))


    def _loop_manual_next_prev(self, cur: int, direction: int) -> int:
        indices = self._get_loop_indices(self.active_loop_key)
        if not indices:
            return cur
        if cur not in indices:
            return indices[0]
        return indices[(indices.index(cur) + direction) % len(indices)]

    def remove_and_discard_image(self, event=None):
        if not getattr(self.liste, "image_list", None) or self.liste.current_index == -1:
            return "break"

        idx = int(self.liste.current_index)
        try:
            current_path = self.liste.image_list[idx]
        except Exception:
            return "break"

        next_path = None
        if self.file_loop_active:
            pool = self._get_loop_indices(self.active_loop_key)
            if idx in pool and len(pool) > 1:
                next_path = self.liste.image_list[pool[(pool.index(idx) + 1) % len(pool)]]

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

        # 3b. Retirer aussi le média de sa collection persistante
        norm_discarded = self._norm_path(current_path)
        if norm_discarded in self.media_to_collection:
            col_id = self.media_to_collection.get(norm_discarded)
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
                if data.get("type") in ("collection", "video_range", "video_subloop"):
                    if not self._refresh_loop_indices(data):
                        to_delete_loops.append(key)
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

        n = len(self.liste.image_list)
        self._random_lookahead = []
        self._next_random_index = None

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

        pool = self._get_loop_indices(self.active_loop_key) if self.file_loop_active else []
        if pool:
            new_idx = next((i for i in pool if self.liste.image_list[i] == next_path), pool[0])
        else:
            new_idx = idx if idx < n else 0

        self.liste.current_index = new_idx
        self.liste.previous_index = (new_idx - 1) % n

        # Afficher la nouvelle image
        try:
            self.root.charger_image_courante()
            self.root.title(f"PicDj — {current_path.name} a été déplacé dans 'rebus' 🗑️")
        except Exception:
            pass

        # Repartir la lecture si elle était active
        self._reset_play_timer()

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

            self.liste.play_mode = False
            self._reset_play_timer()
            self._cancel_collection_recording()
            self.loop_recording = False
            self.loop_record_key = None
            self.loop_start_path = None
            if self.vh:
                self.vh.fermer()

            # --- 1. Images ---
            img_data = data.get("images", {})
            
            # Filtrer les images existantes
            raw_list = [Path(p) for p in img_data.get("image_list", [])]
            self.liste.image_list = [p for p in raw_list if p.is_file()]
            
            raw_sub = img_data.get("sub_list", [])
            self.liste.sub_list = [Path(p) for p in raw_sub if Path(p).exists()]
            
            saved_index = img_data.get("current_index", -1)
            saved_path = raw_list[saved_index] if 0 <= saved_index < len(raw_list) else None
            if saved_path in self.liste.image_list:
                self.liste.current_index = self.liste.image_list.index(saved_path)
            else:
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
            self.loop_bindings = {int(k): v for k, v in raw_bindings.items() if str(k).isdigit() and isinstance(v, dict)}
            raw_active = loop_data.get("active_loop_key")
            saved_loop = int(raw_active) if raw_active is not None and str(raw_active).isdigit() else None
            self.active_loop_key = None
            self._interval_backup = None
            if not is_sublist_active:
                for key, binding in self.loop_bindings.items():
                    if key != saved_loop:
                        self._refresh_loop_indices(binding)
            
            self.all_loops_active = loop_data.get("all_loops_active", False)

            # --- 3. Vidéo ---
            v_data = data.get("video", {})
            if getattr(self, "vh", None):
                self.vh.set_volume(v_data.get("volume", 1.0))
                self.vh.video_muted = v_data.get("muted", False)
                self.vh.loop_entire_video = v_data.get("loop_entire_video", False)

            # --- 4. UI ---
            ui_data = data.get("ui", {})
            self.ping_pong_active = False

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

            loop_loaded = not is_sublist_active and saved_loop in self.loop_bindings and self._activate_loop(
                saved_loop, auto_play=False, keep_current=True
            )
            if not loop_loaded:
                self.all_loops_active = False
                if self.liste.get_current_path() is not None:
                    self.root.charger_image_courante()
                else:
                    self.ui.render_fit()

            self.ping_pong_active = ui_data.get("ping_pong_active", False)
            if self.ping_pong_active and self.vh and self.liste.is_current_video() and not self.file_loop_active:
                self.vh.set_ping_pong(True)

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
