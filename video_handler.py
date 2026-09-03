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
        self._vlc_ended_flag = False
        self._video_start_time = 0.0
        self._last_seek_time = 0.0

    def is_video_file(self, path: Path) -> bool:
        if not path:
            return False
        video_exts = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".ogv"}
        return path.suffix.lower() in video_exts

    def charger_video(self, path: Path, loop: bool = None, start_time: float = None, stop_time: float = None):
        """Ouvre et initialise la vidéo dans le Canvas Tkinter via VLC de manière fluide, native et sécurisée."""
        if not path or not path.exists():
            return

        should_loop = loop if loop is not None else getattr(self, "loop_entire_video", False)
        s_t = start_time if start_time is not None else self.loop_start_time
        e_t = stop_time if stop_time is not None else self.loop_end_time
        if s_t is not None and e_t is not None:
            should_loop = True

        self._stop_loop_timer()
        self.current_path = path
        self.duration = 0.0
        self.current_time = s_t if s_t is not None else 0.0
        self._video_start_time = time.time()
        self._vlc_ended_flag = False

        try:
            # 1. Arrêt propre du décodage précédent pour libérer les surfaces Direct3D
            try:
                self.player.stop()
            except Exception:
                pass

            # 2. S'assurer que le canvas est un fond noir pur
            if hasattr(self.ui, 'masquer_logo_et_hint'):
                self.ui.masquer_logo_et_hint()
            if getattr(self.ui, 'image_id', None) is not None:
                try:
                    self.ui.canvas.delete(self.ui.image_id)
                except Exception:
                    pass
                self.ui.image_id = None
                self.ui.tk_image = None

            # 3. Lier le HWND une seule fois
            hwnd = self.ui.canvas.winfo_id()
            if self._current_hwnd != hwnd:
                self.player.set_hwnd(hwnd)
                self._current_hwnd = hwnd

            # 4. Récupérer le média avec les options natives de boucle / streaming
            media = None
            if hasattr(self.root, "mcm") and self.root.mcm:
                media = self.root.mcm.get_vlc_media(path, loop=should_loop, start_time=s_t, stop_time=e_t)
            if media is None:
                opts = [":file-caching=300", ":network-caching=300", ":no-sub-autodetect-file"]
                if should_loop:
                    opts.append(":input-repeat=65535")
                if s_t is not None and s_t >= 0:
                    opts.append(f":start-time={s_t:.3f}")
                if e_t is not None and e_t > 0:
                    opts.append(f":stop-time={e_t:.3f}")
                media = self.vlc_instance.media_new(str(path), *opts)

            self.player.set_media(media)

            # Configurer volume et mute
            self.player.audio_set_volume(int(self.video_volume * 100))
            self.player.audio_set_mute(self.video_muted)

            # Déclencher la lecture native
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

            self._update_title(self.current_time)
            print(f"[VideoHandler VLC] Chargé : {path.name} (Boucle={should_loop})")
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
        self._last_seek_time = time.time()
        ms = int(time_sec * 1000.0)
        self.player.set_time(ms)
        self.current_time = time_sec
        self._update_title(time_sec)

    def set_loop_bounds(self, start_sec: float, end_sec: float):
        """Fixe le segment de sous-boucle vidéo et l'applique nativement à LibVLC."""
        if start_sec is not None and end_sec is not None and start_sec > end_sec:
            start_sec, end_sec = end_sec, start_sec
        self.loop_start_time = start_sec
        self.loop_end_time = end_sec
        if self.current_path:
            self.charger_video(self.current_path, loop=True, start_time=start_sec, stop_time=end_sec)

    def toggle_entire_video_loop(self):
        """Bascule on/off la répétition en boucle de la vidéo courante entière (Touche 0) de manière native."""
        self.loop_entire_video = not getattr(self, "loop_entire_video", False)
        
        # S'assurer que le mode lecture globale continue reste actif
        if hasattr(self.root, "liste"):
            self.root.liste.play_mode = True

        if self.current_path:
            cur_t = self.current_time
            if self.loop_entire_video:
                self.charger_video(self.current_path, loop=True, start_time=cur_t)
            else:
                self.charger_video(self.current_path, loop=False, start_time=cur_t)

        return self.loop_entire_video

    def clear_loop_bounds(self):
        """Efface la sous-boucle vidéo."""
        had_bounds = (self.loop_start_time is not None or self.loop_end_time is not None)
        self.loop_start_time = None
        self.loop_end_time = None
        if had_bounds and self.current_path and not getattr(self, "loop_entire_video", False):
            cur_t = self.current_time
            self.charger_video(self.current_path, loop=False, start_time=cur_t)

    def _start_loop_timer(self):
        self._stop_loop_timer()
        if self.is_playing and self.current_path:
            self._loop_timer_id = self.root.after(100, self._check_loop_status)

    def _stop_loop_timer(self):
        if self._loop_timer_id is not None:
            try:
                self.root.after_cancel(self._loop_timer_id)
            except Exception:
                pass
            self._loop_timer_id = None

    def _handle_video_ended_transition(self):
        """
        Gère la fin d'une vidéo avec protection anti-rebond basée sur le début de lecture.
        """
        now = time.time()
        # Sécurité : ignorer si la vidéo a démarré il y a moins de 150 ms (évite les faux positifs d'arrêt précédent)
        if (now - getattr(self, "_video_start_time", 0.0)) < 0.15:
            return

        # Si une boucle infinie ou sous-boucle est active, relancer proprement
        if getattr(self, "loop_entire_video", False) or (self.loop_start_time is not None and self.loop_end_time is not None):
            try:
                self.player.stop()
                self.player.play()
                self._video_start_time = time.time()
                self.is_playing = True
                self.is_paused = False
                self._start_loop_timer()
            except Exception:
                pass
            return

        # Vidéo terminée normalement : transition vers le prochain média
        self.is_playing = False
        self.is_paused = False
        self._stop_loop_timer()
        if hasattr(self.root, "eh"):
            self.root.eh.on_video_ended()

    def _on_vlc_end_reached(self, event):
        """Événement déclenché PAR VLC uniquement quand la vidéo atteint réellement 100%."""
        self._vlc_ended_flag = True

    def _check_loop_status(self):
        """Mise à jour du timestamp du titre et gestion propre de la fin de vidéo."""
        self._loop_timer_id = None
        if not self.is_playing or not self.current_path:
            return

        now = time.time()
        # Sécurité : ne vérifier la fin que si la vidéo a tourné depuis au moins 150 ms
        can_end = (now - getattr(self, "_video_start_time", 0.0)) >= 0.15

        # 1. Vérification du drapeau de fin de lecture VLC (Thread-safe)
        if getattr(self, "_vlc_ended_flag", False):
            self._vlc_ended_flag = False
            if can_end:
                self._handle_video_ended_transition()
                return

        try:
            state = self.player.get_state()
            if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                if state in (vlc.State.Ended, vlc.State.Stopped):
                    if can_end:
                        self._handle_video_ended_transition()
                        return
                elif state == vlc.State.Error:
                    print(f"[VideoHandler VLC] État d'erreur détecté sur {self.current_path.name if self.current_path else 'média'}. Récupération automatique...")
                    self.is_playing = False
                    self.is_paused = False
                    if hasattr(self.root, "eh") and getattr(self.root.liste, 'play_mode', False):
                        self.root.after(50, self.root.eh.on_video_ended)
                    return
                return

            ms = self.player.get_time()
            if ms > 0:
                self.current_time = float(ms / 1000.0)

            dur_ms = self.player.get_length()
            if dur_ms > 0:
                self.duration = float(dur_ms / 1000.0)

            self._update_title(self.current_time)
        except Exception:
            pass
        finally:
            if self.is_playing and self.current_path and self._loop_timer_id is None:
                self._loop_timer_id = self.root.after(50, self._check_loop_status)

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
            
        sync_str = ""
        eh = getattr(self.root, "eh", None)
        if eh and getattr(eh, "audio_sync_active", False):
            bpm = getattr(eh, "last_audio_bpm", 0.0)
            ratio = getattr(eh, "audio_sync_multiplier", 1.0)
            r_str = eh._format_audio_sync_ratio(ratio)
            itv = getattr(self.root.liste, "diaporama_intervalle", 0)
            if bpm > 0:
                sync_str = f" | 🎵 Sync : {bpm:.1f} BPM{r_str} ({itv} ms)"
            else:
                sync_str = f" | 🎵 Sync Active{r_str} ({itv} ms)"

        base_title = f"PicDj — 🎬 {self.current_path.name} [{cur_min:02d}:{cur_sec:02d} / {tot_min:02d}:{tot_sec:02d}]{loop_str}{sync_str} (Vidéo {audio_status})"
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

