# video_handler.py

import vlc
import time
from pathlib import Path

class VideoHandler:
    def __init__(self, root, ui, image_handler):
        self.root = root
        self.ui = ui
        self.ih = image_handler
        
        # Instance VLC optimisée : accélération matérielle DXVA2 et sortie Direct3D9
        # Empêche l'injection de l'overlay de jeu NVIDIA (ShadowPlay nvspcap64.dll) et élimine les plantages de swapchain
        self.vlc_instance = vlc.Instance(
            "--quiet",
            "--no-xlib",
            "--no-mouse-events",
            "--mouse-hide-timeout=0",
            "--no-video-title-show",
            "--no-osd",
            "--no-stats",
            "--vout=direct3d9",
            "--avcodec-hw=dxva2"
        )
        self.player = self.vlc_instance.media_player_new()
        
        # Attacher l'événement natif de fin de lecture VLC
        self.event_manager = self.player.event_manager()
        self.event_manager.event_attach(vlc.EventType.MediaPlayerEndReached, self._on_vlc_end_reached)
        
        self.current_path = None
        self.duration = 0.0      # secondes
        self.current_time = 0.0  # secondes
        
        self.video_volume = 1.0  # 0.0 à 1.0
        self.video_muted = False
        
        self.loop_start_time = None  # sec
        self.loop_end_time = None    # sec
        self.loop_entire_video = False # Répétition en boucle de la vidéo entière (Touche 0 du haut)
        
        self.is_playing = False
        self.is_paused = False
        self._loop_timer_id = None
        self._current_hwnd = None
        self._last_ended_trigger_time = 0.0

    def is_video_file(self, path: Path) -> bool:
        if not path:
            return False
        video_exts = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".ogv"}
        return path.suffix.lower() in video_exts

    def charger_video(self, path: Path):
        """Ouvre et initialise la vidéo dans le Canvas Tkinter via VLC de manière fluide et sécurisée."""
        if not path or not path.exists():
            return
            
        self._stop_loop_timer()
        self.clear_loop_bounds()
        self.current_path = path
        self.duration = 0.0
        self.current_time = 0.0

        try:
            # 1. Arrêt propre du décodage précédent pour libérer les surfaces Direct3D
            try:
                self.player.stop()
            except Exception:
                pass

            # 2. S'assurer que le canvas est un fond noir pur (pas de logo ni d'image précédente)
            if hasattr(self.ui, 'masquer_logo_et_hint'):
                self.ui.masquer_logo_et_hint()
            if getattr(self.ui, 'image_id', None) is not None:
                try:
                    self.ui.canvas.delete(self.ui.image_id)
                except Exception:
                    pass
                self.ui.image_id = None
                self.ui.tk_image = None

            # 3. Lier le HWND une seule fois pour éviter de ré-accrocher les messages Win32
            hwnd = self.ui.canvas.winfo_id()
            if self._current_hwnd != hwnd:
                self.player.set_hwnd(hwnd)
                self._current_hwnd = hwnd
            
            # 4. Récupérer le média pré-analysé depuis MediaCacheManager ou le créer
            media = None
            if hasattr(self.root, "mcm") and self.root.mcm:
                media = self.root.mcm.get_vlc_media(path)
            if media is None:
                media = self.vlc_instance.media_new(str(path), ":file-caching=300")

            self.player.set_media(media)
            
            # Configurer volume et mute
            self.player.audio_set_volume(int(self.video_volume * 100))
            self.player.audio_set_mute(self.video_muted)
            
            # Déclencher la lecture sans sleep bloquant sur l'UI
            self.player.play()
            self.is_playing = True
            self.is_paused = False
            self._start_loop_timer()
            
            # Rendre la sous-fenêtre vidéo VLC transparente aux clics souris
            self.root.after(100, self._rendre_sous_fenetres_souris_transparentes)

            dur_ms = self.player.get_length()
            if dur_ms <= 0 and media:
                dur_ms = media.get_duration()
            self.duration = float(dur_ms / 1000.0) if dur_ms > 0 else 0.0
            
            self._update_title(0.0)
            print(f"[VideoHandler VLC] Chargé : {path.name}")
        except Exception as e:
            print(f"[VideoHandler VLC] Erreur chargement : {e}")

    def _rendre_sous_fenetres_souris_transparentes(self):
        """
        Désactive la capture souris de la sous-fenêtre vidéo native VLC pour que les clics,
        le double-clic (plein écran) et la molette de souris soient directement transmis au Canvas Tkinter.
        """
        try:
            if not self.is_playing or not self.current_path:
                return
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            parent_hwnd = self.ui.canvas.winfo_id()
            if not parent_hwnd or not user32.IsWindow(parent_hwnd):
                return
            
            def enum_proc(hwnd, lparam):
                try:
                    if user32.IsWindow(hwnd):
                        user32.EnableWindow(hwnd, False)
                except Exception:
                    pass
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            proc = WNDENUMPROC(enum_proc)
            user32.EnumChildWindows(parent_hwnd, proc, 0)
        except Exception:
            pass

    def start_playback(self):
        """Lance la lecture vidéo."""
        if not self.current_path:
            return
        self.is_playing = True
        self.is_paused = False
        self.player.play()
        self._start_loop_timer()

    def pause_playback(self):
        """Met la lecture en pause."""
        self.is_paused = True
        self.player.pause()

    def unpause_playback(self):
        """Reprend la lecture."""
        self.is_paused = False
        self.player.play()

    def stop_playback(self):
        """Arrête la lecture."""
        self.is_playing = False
        self.is_paused = False
        self._stop_loop_timer()
        try:
            self.player.stop()
        except Exception:
            pass

    def seek(self, time_sec: float):
        """Se déplace à un timestamp donné."""
        if not self.current_path:
            return
        ms = int(time_sec * 1000.0)
        self.player.set_time(ms)
        self.current_time = time_sec
        self._update_title(time_sec)

    def set_loop_bounds(self, start_sec: float, end_sec: float):
        """Fixe le segment de boucle vidéo."""
        if start_sec is not None and end_sec is not None and start_sec > end_sec:
            start_sec, end_sec = end_sec, start_sec
        self.loop_start_time = start_sec
        self.loop_end_time = end_sec

    def toggle_entire_video_loop(self):
        """Bascule on/off la répétition en boucle de la vidéo courante entière (Touche 0)."""
        self.loop_entire_video = not getattr(self, "loop_entire_video", False)
        
        # S'assurer que le mode lecture globale continue reste toujours actif
        if hasattr(self.root, "liste"):
            self.root.liste.play_mode = True

        if self.current_path and self.player:
            try:
                state = self.player.get_state()
                if self.loop_entire_video:
                    if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error) or not self.is_playing:
                        self.player.set_position(0.0)
                        self.start_playback()
                else:
                    # Si on désactive la boucle alors que la vidéo était déjà terminée ou à l'arrêt,
                    # enchaîner immédiatement sur le média suivant !
                    if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error) or not self.is_playing:
                        if hasattr(self.root, "eh"):
                            self.root.after(0, self.root.eh.on_video_ended)
                    else:
                        self.is_playing = True
                        self.is_paused = False
                        self._start_loop_timer()
            except Exception:
                pass

        if self.current_path:
            self._update_title(self.current_time)
        return self.loop_entire_video

    def clear_loop_bounds(self):
        """Efface la boucle vidéo."""
        self.loop_start_time = None
        self.loop_end_time = None

    def _start_loop_timer(self):
        self._stop_loop_timer()
        self._check_loop_status()

    def _stop_loop_timer(self):
        if self._loop_timer_id is not None:
            try:
                self.root.after_cancel(self._loop_timer_id)
            except Exception:
                pass
            self._loop_timer_id = None

    def _handle_video_ended_transition(self):
        """
        Gère la fin d'une vidéo avec protection anti-rebond (debounce) stricte.
        Empêche tout double déclenchement entre l'événement VLC natif et le polling Tkinter.
        """
        now = time.time()
        if (now - self._last_ended_trigger_time) < 0.4:
            return
        self._last_ended_trigger_time = now

        is_active = self.is_playing or getattr(self.root.liste, 'play_mode', False)
        if not is_active:
            return

        # 1. Répétition en boucle infinie (touche 0) ou boucle intra-vidéo sans stop/play destructeur
        if getattr(self, "loop_entire_video", False) or self.loop_end_time is not None:
            loop_start = self.loop_start_time if (self.loop_start_time is not None and not getattr(self, "loop_entire_video", False)) else 0.0
            try:
                if loop_start > 0:
                    self.player.set_time(int(loop_start * 1000.0))
                else:
                    self.player.set_position(0.0)
                
                state = self.player.get_state()
                if state in (vlc.State.Ended, vlc.State.Stopped):
                    self.player.play()

                self.is_playing = True
                self.is_paused = False
                self._start_loop_timer()
            except Exception:
                pass
            return
            
        # 2. Vidéo terminée normalement : transition non-bloquante vers le prochain média
        self.is_playing = False
        self.is_paused = False
        self._stop_loop_timer()
        if hasattr(self.root, "eh"):
            self.root.eh.on_video_ended()

    def _on_vlc_end_reached(self, event):
        """Événement déclenché PAR VLC uniquement quand la vidéo atteint réellement 100%."""
        try:
            self.root.after(0, self._handle_video_ended_transition)
        except Exception:
            pass

    def _check_loop_status(self):
        """Mise à jour du timestamp du titre et gestion du bouclage intra-vidéo et infini."""
        if not self.is_playing or not self.current_path:
            return
            
        try:
            state = self.player.get_state()
            if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                if state == vlc.State.Ended:
                    self._handle_video_ended_transition()
                elif state == vlc.State.Error:
                    print(f"[VideoHandler VLC] État d'erreur détecté sur {self.current_path.name if self.current_path else 'média'}. Récupération automatique...")
                    self.is_playing = False
                    self.is_paused = False
                    self._stop_loop_timer()
                    if hasattr(self.root, "eh") and getattr(self.root.liste, 'play_mode', False):
                        self.root.after(50, self.root.eh.on_video_ended)
                return

            ms = self.player.get_time()
            if ms > 0:
                self.current_time = float(ms / 1000.0)
                
            dur_ms = self.player.get_length()
            if dur_ms > 0:
                self.duration = float(dur_ms / 1000.0)

            # 1. Répétition en boucle infinie de la vidéo entière (Touche 0) - Rembobinage propre
            if getattr(self, "loop_entire_video", False):
                if self.duration > 0 and (self.duration - self.current_time) <= 0.12:
                    self.player.set_position(0.0)
                    self.current_time = 0.0

            # 2. Bouclage intra-vidéo si défini via raccourcis clavier
            elif self.loop_end_time is not None and self.current_time >= self.loop_end_time:
                loop_start = self.loop_start_time if self.loop_start_time is not None else 0.0
                self.player.set_time(int(loop_start * 1000.0))
                self.current_time = loop_start
                
            self._update_title(self.current_time)
        except Exception:
            pass
        finally:
            self._loop_timer_id = self.root.after(100, self._check_loop_status)

    def _update_title(self, cur_time_sec: float):
        """Met à jour le titre avec le timestamp et le volume vidéo."""
        if not self.current_path:
            return
        cur_min, cur_sec = divmod(int(cur_time_sec), 60)
        tot_min, tot_sec = divmod(int(self.duration), 60)
        
        vol_pct = int(self.video_volume * 100)
        audio_status = "🔇" if self.video_muted else f"🔊 {vol_pct}%"
        
        loop_str = ""
        if getattr(self, "loop_entire_video", False):
            loop_str = " 🔁 [Boucle infinie active]"
        elif self.loop_start_time is not None and self.loop_end_time is not None:
            s_m, s_s = divmod(int(self.loop_start_time), 60)
            e_m, e_s = divmod(int(self.loop_end_time), 60)
            loop_str = f" 🔁 [{s_m:02d}:{s_s:02d} -> {e_m:02d}:{e_s:02d}]"
            
        base_title = f"PicDj — 🎬 {self.current_path.name} [{cur_min:02d}:{cur_sec:02d} / {tot_min:02d}:{tot_sec:02d}]{loop_str} (Vidéo {audio_status})"
        self.root.title(base_title)

    # --- Contrôles Volume & Mute Vidéo ---

    def toggle_mute(self):
        self.video_muted = not self.video_muted
        self.player.audio_set_mute(self.video_muted)
        self._update_title(self.current_time)
        return self.video_muted

    def set_volume(self, volume: float):
        self.video_volume = max(0.0, min(1.0, volume))
        self.player.audio_set_volume(int(self.video_volume * 100))
        self._update_title(self.current_time)

    def monter_volume(self):
        self.set_volume(self.video_volume + 0.1)

    def baisser_volume(self):
        self.set_volume(self.video_volume - 0.1)

    def fermer(self):
        """Ferme la vidéo courante et libère les ressources."""
        self.is_playing = False
        self.is_paused = False
        self._stop_loop_timer()
        try:
            self.player.stop()
        except Exception:
            pass
        self.current_path = None
        self.duration = 0.0
        self.current_time = 0.0
        self.clear_loop_bounds()

