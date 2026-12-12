import vlc
import time
import threading
import tempfile
from concurrent.futures import Future
from pathlib import Path

from video_audio import VideoAudioOutput
from video_pingpong import PingPongStream, pingpong_cache_path, prepare_pingpong_clip, prefetch_clip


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
            "--no-spdif",
            "--vout=direct3d9",
            "--avcodec-hw=dxva2"
        )
        self.player = self.vlc_instance.media_player_new()
        self._audio_output = VideoAudioOutput(self.vlc_instance, self.player)
        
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
        
        self.ping_pong_active = False
        self.video_direction = 1       # 1: Avant, -1: Arrière
        self._pingpong_clip = None
        self._pingpong_stream = None
        self._pingpong_jobs = {}
        self._prefetch_job = None
        self._prefetch_after = None
        self._neighbors = []
        self._pingpong_after_id = None
        self._cache_dir = Path(tempfile.gettempdir()) / "picdj_video_cache"
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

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

    @property
    def _file_loop_active(self):
        return getattr(getattr(self.root, "eh", None), "file_loop_active", False)

    def charger_video(self, path: Path, loop: bool = None, start_time: float = None, stop_time: float = None, resume_time: float = None, *, start_paused: bool = False):
        """Ouvre et initialise la vidéo dans le Canvas Tkinter via VLC de manière fluide, native et sécurisée."""
        if not path or not path.exists():
            return

        repeat_media = not self._file_loop_active
        should_loop = repeat_media and (loop if loop is not None else self.loop_entire_video)
        s_t = start_time if start_time is not None else self.loop_start_time
        e_t = stop_time if stop_time is not None else self.loop_end_time
        if s_t is not None and e_t is not None:
            should_loop = True

        self._stop_loop_timer()
        self._cancel_pingpong_preparation()
        if self.current_path != path:
            self.duration = 0.0
        self.current_path = path
        self.current_time = resume_time if resume_time is not None else (s_t if s_t is not None else 0.0)
        self.video_direction = 1
        self._video_start_time = time.time()
        self._vlc_ended_flag = False
        self._last_seen_playback_ms = None
        self._highest_seen_playback_ms = 0
        self._last_seen_playback_time = time.time()

        try:
            # 1. Arrêt propre du décodage précédent pour libérer les surfaces Direct3D
            try:
                self._stop_player()
            except Exception:
                pass
            self._vlc_ended_flag = False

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

            if (self.ping_pong_active and resume_time is None and not self._file_loop_active
                    and s_t is None and e_t is None):
                clip = self._ready_clip(path, s_t, e_t)
                if clip is not None:
                    self._pingpong_clip = clip
                    self.duration = clip.source_duration or self.duration or clip.period / 2
                    self.is_playing = True
                    self.is_paused = start_paused
                    self._load_pingpong_media(already_stopped=True)
                    print(f"[VideoHandler VLC] Direct : {path.name} (PingPong={self.ping_pong_active})")
                    return

            # 4. Récupérer le média avec les options natives de boucle / streaming
            media = None
            if not start_paused and hasattr(self.root, "mcm") and self.root.mcm:
                media = self.root.mcm.get_vlc_media(path, loop=repeat_media, start_time=s_t, stop_time=e_t)
            if media is None:
                opts = [":file-caching=300", ":network-caching=300", ":no-sub-autodetect-file"]
                if repeat_media and not self.ping_pong_active:
                    opts.append(":input-repeat=65535")
                if s_t is not None and s_t >= 0:
                    opts.append(f":start-time={s_t:.3f}")
                if e_t is not None and e_t > 0:
                    opts.append(f":stop-time={e_t:.3f}")
                if start_paused:
                    opts.append(":start-paused")
                media = self.vlc_instance.media_new(str(path), *opts)

            self.player.set_media(media)
            self._audio_output.prepare(self.video_volume, self.video_muted)

            # Déclencher la lecture native
            self.player.play()
            self.is_playing = True
            self.is_paused = start_paused

            # Reprise à la position demandée sans altérer la boucle native
            if resume_time is not None and resume_time > 0:
                seek_ms = int(resume_time * 1000.0)
                try:
                    self.player.set_time(seek_ms)
                except Exception:
                    pass
                def _do_resume(target=seek_ms, started=self._video_start_time):
                    if self._video_start_time != started or self.current_path != path:
                        return
                    try:
                        self.player.set_time(target)
                    except Exception:
                        pass
                self.root.after(40, _do_resume)

            self._start_loop_timer()

            # Neutraliser immédiatement et proactivement toute sous-fenêtre vidéo VLC
            self._planifier_neutralisation()

            dur_ms = self.player.get_length()
            if dur_ms <= 0 and media:
                dur_ms = media.get_duration()
            if dur_ms > 0:
                self.duration = float(dur_ms / 1000.0)

            self._update_title(self.current_time)
            if self.ping_pong_active:
                self._prepare_pingpong_video(path, s_t, e_t)
            print(f"[VideoHandler VLC] Chargé : {path.name} (Boucle={should_loop}, PingPong={getattr(self, 'ping_pong_active', False)})")
        except Exception as e:
            print(f"[VideoHandler VLC] Erreur chargement : {e}")

    def _ready_clip(self, path, start, stop):
        try:
            key = pingpong_cache_path(self._cache_dir, path, start, stop)
            job = self._pingpong_jobs.get(key)
            if job and job.done() and not job.exception() and key.is_file():
                return job.result()
        except OSError:
            pass
        return None

    def refresh_pingpong_neighbors(self):
        self._cancel_prefetch()
        eh = getattr(self.root, "eh", None)
        if (not self.ping_pong_active or self._pingpong_stream is None
                or self.loop_start_time is not None or self.loop_end_time is not None
                or not hasattr(eh, "pingpong_neighbors")):
            return
        self._neighbors = eh.pingpong_neighbors()
        self._prefetch_after = self.root.after(250, self._prefetch_next)

    def _cancel_prefetch(self):
        if self._prefetch_after is not None:
            self.root.after_cancel(self._prefetch_after)
            self._prefetch_after = None
        self._neighbors = []

    def _prefetch_next(self):
        self._prefetch_after = None
        if not self._neighbors or not self.is_playing:
            return
        if self._prefetch_job is None or self._prefetch_job.done():
            path = self._neighbors.pop(0)
            try:
                self._prefetch_job = self._clip_job(path, None, None, speculative=True)
            except OSError:
                pass
        if self._neighbors:
            self._prefetch_after = self.root.after(100, self._prefetch_next)

    def _clip_job(self, path, start_time, stop_time, *, speculative=False):
        cache_path = pingpong_cache_path(self._cache_dir, path, start_time, stop_time)
        job = self._pingpong_jobs.get(cache_path)
        if job and (not job.done() or (not job.exception() and job.result() and cache_path.is_file())):
            return job
        # Ne conserver que les métadonnées récentes et les rendus en cours.
        for key, old in list(self._pingpong_jobs.items()):
            if len(self._pingpong_jobs) < 12:
                break
            if old.done():
                del self._pingpong_jobs[key]
        job = Future()
        self._pingpong_jobs[cache_path] = job

        def render():
            try:
                if speculative:
                    job.set_result(prefetch_clip(path, cache_path))
                else:
                    job.set_result(prepare_pingpong_clip(path, start_time, stop_time, cache_path))
            except Exception as error:
                job.set_exception(error)

        threading.Thread(target=render, daemon=True).start()
        return job

    def _prepare_pingpong_video(self, path, start_time=None, stop_time=None):
        self._cancel_pingpong_preparation()
        try:
            job = self._clip_job(path, start_time, stop_time)
        except OSError as error:
            self._pingpong_error(error)
            return

        self._pingpong_after_id = self.root.after(50, self._check_pingpong_preparation, job)

    def _check_pingpong_preparation(self, job):
        self._pingpong_after_id = None
        if not job.done():
            self._pingpong_after_id = self.root.after(50, self._check_pingpong_preparation, job)
            return
        try:
            if job is self._prefetch_job and (job.exception() or job.result() is None):
                self._prepare_pingpong_video(self.current_path, self.loop_start_time, self.loop_end_time)
                return
            self._pingpong_clip = job.result()
        except Exception as error:
            self._pingpong_error(error)
            return
        if self.is_playing:
            self._load_pingpong_media()

    def _cancel_pingpong_preparation(self):
        self._cancel_prefetch()
        if self._pingpong_after_id is not None:
            self.root.after_cancel(self._pingpong_after_id)
            self._pingpong_after_id = None
        self._pingpong_clip = None

    def _load_pingpong_media(self, source_time=None, *, already_stopped=False):
        if source_time is None:
            source_time = self.current_time
        try:
            if not already_stopped:
                self._stop_player()
            self._pingpong_stream = PingPongStream(
                self.vlc_instance, self._pingpong_clip, source_time, self.is_paused,
            )
            self.player.set_media(self._pingpong_stream.media)
            self._audio_output.prepare(self.video_volume, self.video_muted)
            self._vlc_ended_flag = False
            self._video_start_time = time.time()
            if self.player.play() == -1:
                raise RuntimeError("LibVLC n'a pas démarré le flux ping-pong.")
        except Exception as error:
            self._pingpong_error(error, restore=True)
            return

        self.refresh_pingpong_neighbors()
        self.current_time = self._pingpong_clip.start + self._pingpong_stream.phase
        self.video_direction = 1
        self._planifier_neutralisation()
        self._start_loop_timer()
        self._update_title(self.current_time)

    def _stop_player(self):
        stream = self._pingpong_stream
        if stream is None:
            self.player.stop()
            return
        stream.terminate()
        self.player.stop()
        self.player.set_media(None)
        stream.close()
        self._pingpong_stream = None

    def _update_pingpong_time(self):
        elapsed_ms = self.player.get_time()
        if elapsed_ms >= 0:
            stream = self._pingpong_stream
            period = stream.clip.period
            position = (stream.phase + elapsed_ms / 1000.0) % period
            self.video_direction = 1 if position <= period / 2 else -1
            self.current_time = stream.clip.start + min(position, period - position)

    def _restore_original_video(self):
        self.charger_video(
            self.current_path, resume_time=self.current_time, start_paused=self.is_paused,
        )

    def _pingpong_error(self, error, *, restore=False):
        print(f"[VideoHandler] Erreur ping-pong : {error}")
        self._cancel_pingpong_preparation()
        self.ping_pong_active = False
        self.video_direction = 1
        if restore:
            self._restore_original_video()
        else:
            self._update_title(self.current_time)

    def _planifier_neutralisation(self):
        """
        Neutralise immédiatement toute sous-fenêtre native VLC et planifie des passes
        rapprochées (0 ms, 15 ms, 35 ms, 70 ms, 120 ms, 200 ms) pour intercepter
        la surface Direct3D dès sa création par le thread VLC.
        """
        self._rendre_sous_fenetres_souris_transparentes()
        for delay in (15, 35, 70, 120, 200):
            try:
                self.root.after(delay, self._rendre_sous_fenetres_souris_transparentes)
            except Exception:
                pass

    def _neutraliser_fenetre_vlc(self, hwnd):
        """
        Désactive la capture souris de la sous-fenêtre native VLC, lui applique le style WS_EX_TRANSPARENT
        et élimine son curseur de classe Windows afin de garantir 0 ms d'affichage du curseur flèche.
        """
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            
            # Déclarations ctypes 64-bits explicites pour éviter tout OverflowError
            if not getattr(self, "_user32_signatures_initialized", False):
                try:
                    if hasattr(user32, 'SetClassLongPtrW'):
                        user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                        user32.SetClassLongPtrW.restype = ctypes.c_ssize_t
                    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
                    user32.GetWindowLongW.restype = wintypes.LONG
                    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
                    user32.SetWindowLongW.restype = wintypes.LONG
                    user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
                    user32.EnableWindow.restype = wintypes.BOOL
                    user32.IsWindow.argtypes = [wintypes.HWND]
                    user32.IsWindow.restype = wintypes.BOOL
                except Exception:
                    pass
                self._user32_signatures_initialized = True

            if not user32.IsWindow(hwnd):
                return
            
            # 1. Transférer immédiatement les clics, double-clic et molette vers le Canvas Tkinter
            user32.EnableWindow(hwnd, False)

            # 2. Rendre la sous-fenêtre transparente aux hit-tests de curseur Windows
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (ex & WS_EX_TRANSPARENT):
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT)

            # 3. Supprimer tout curseur flèche associé à la classe de fenêtre
            GCLP_HCURSOR = -12
            if hasattr(user32, 'SetClassLongPtrW'):
                user32.SetClassLongPtrW(hwnd, GCLP_HCURSOR, 0)
            else:
                user32.SetClassLongW(hwnd, GCLP_HCURSOR, 0)
        except Exception:
            pass

    def _rendre_sous_fenetres_souris_transparentes(self):
        """
        Neutralise toutes les sous-fenêtres vidéo natives VLC existantes sous le Canvas Tkinter.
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
                    self._neutraliser_fenetre_vlc(hwnd)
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
        if self.ping_pong_active and self._pingpong_clip is not None and self._pingpong_stream is None:
            self._load_pingpong_media()
            return
        self.player.play()
        self._start_loop_timer()

    def pause_playback(self):
        """Met la lecture en pause."""
        self.is_paused = True
        self.player.set_pause(1)

    def unpause_playback(self):
        """Reprend la lecture."""
        self.start_playback()

    def stop_playback(self):
        """Arrête la lecture."""
        self.is_playing = False
        self.is_paused = False
        self._stop_loop_timer()
        try:
            self._stop_player()
        except Exception:
            pass

    def seek(self, time_sec: float):
        """Se déplace à un timestamp donné."""
        if not self.current_path:
            return
        self._last_seek_time = time.time()
        if self._pingpong_stream is not None:
            self._load_pingpong_media(time_sec)
            return
        ms = int(time_sec * 1000.0)
        self.player.set_time(ms)
        self.current_time = time_sec
        self._update_title(time_sec)

    def set_loop_bounds(self, start_sec: float, end_sec: float, *, reload_if_needed=True):
        """Fixe le segment de sous-boucle vidéo et l'applique nativement à LibVLC."""
        if start_sec is not None and end_sec is not None and start_sec > end_sec:
            start_sec, end_sec = end_sec, start_sec
        self.loop_start_time = start_sec
        self.loop_end_time = end_sec
        self.video_direction = 1
        if self.current_path and reload_if_needed:
            self.charger_video(self.current_path, loop=True, start_time=start_sec, stop_time=end_sec)

    def toggle_entire_video_loop(self):
        """Bascule on/off la répétition en boucle de la vidéo courante entière (Touche 0) de manière fluide et non destructive."""
        self.loop_entire_video = not self.loop_entire_video
        
        # S'assurer que le mode lecture globale continue reste actif
        if hasattr(self.root, "liste"):
            self.root.liste.play_mode = True

        # Réinitialiser la mémoire crête pour que le cycle en cours se poursuive jusqu'à sa fin naturelle
        if not self.loop_entire_video and hasattr(self, "player"):
            try:
                cur_ms = self.player.get_time()
                self._highest_seen_playback_ms = max(0, cur_ms) if cur_ms > 0 else 0
            except Exception:
                self._highest_seen_playback_ms = 0

        # Mise à jour immédiate du titre pour refléter l'état de la boucle
        self._update_title(self.current_time)

        if self._pingpong_stream is not None:
            self._restore_original_video()
        elif not self.is_playing and self.current_path:
            self.charger_video(self.current_path, loop=self.loop_entire_video)

        return self.loop_entire_video

    def finish_file_loop(self):
        """Reprend le média courant avec les options de lecture normale."""
        self.loop_entire_video = False
        self.clear_loop_bounds(reload_if_needed=False)
        if not self.current_path:
            return
        ms = self.player.get_time()
        if ms >= 0:
            self.current_time = ms / 1000.0
        self._restore_original_video()

    def clear_loop_bounds(self, *, reload_if_needed=True):
        """Efface la sous-boucle vidéo."""
        had_bounds = (self.loop_start_time is not None or self.loop_end_time is not None)
        self.loop_start_time = None
        self.loop_end_time = None
        self.video_direction = 1
        if reload_if_needed and self.current_path and (self._pingpong_stream is not None or had_bounds):
            self._restore_original_video()

    def set_ping_pong(self, active: bool, reload_if_needed: bool = True):
        """Active ou désactive le mode ping-pong vidéo."""
        self.ping_pong_active = bool(active)
        if not self.ping_pong_active:
            self._cancel_pingpong_preparation()
            if self._pingpong_stream is not None:
                self._update_pingpong_time()
                if reload_if_needed and self.current_path:
                    self._restore_original_video()
            self.video_direction = 1
            self._update_title(self.current_time)
        else:
            if self.current_path:
                self._prepare_pingpong_video(self.current_path, self.loop_start_time, self.loop_end_time)
            self._update_title(self.current_time)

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
        file_loop_active = self._file_loop_active
        now = time.time()
        # Sécurité : ignorer si la vidéo a démarré il y a moins de 150 ms (évite les faux positifs d'arrêt précédent)
        if self.is_paused or (not file_loop_active and (now - self._video_start_time) < 0.15):
            return

        if self._pingpong_stream is not None:
            return


        # Si une sous-boucle est active (non ping-pong), repositionner instantanément sans couper le flux Direct3D
        if self.loop_start_time is not None and self.loop_end_time is not None:
            try:
                loop_start = self.loop_start_time
                self.player.set_time(int(loop_start * 1000.0))
                self.current_time = loop_start
                self._update_title(self.current_time)
            except Exception:
                pass
            return

        # Si la boucle infinie entière est active
        if self.loop_entire_video and not file_loop_active:
            state = self.player.get_state()
            # Si VLC est déjà en lecture (boucle native input-repeat), ne rien perturber (0 ms de coupure)
            if state == vlc.State.Playing:
                return
            # Si VLC s'est réellement arrêté (ex: média sans input-repeat ou fin des répétitions)
            try:
                self.player.stop()
                self.player.play()
                self._video_start_time = time.time()
                self.is_playing = True
                self.is_paused = False
                self._planifier_neutralisation()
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

        if not self.is_paused:
            try:
                self._audio_output.check(self.video_volume, self.video_muted)
            except (NameError, OSError, vlc.VLCException) as error:
                print(f"[Audio vidéo] Erreur de récupération de la sortie : {error}")

        now = time.time()
        elapsed = now - getattr(self, "_video_start_time", 0.0)
        # Sécurité : ne vérifier la fin que si la vidéo a tourné depuis au moins 250 ms
        can_end = elapsed >= 0.25

        if self._pingpong_stream is not None:
            try:
                if not self.ping_pong_active:
                    self._restore_original_video()
                    return
                if can_end and self.player.get_state() in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                    self._pingpong_error("Le flux FFmpeg s'est interrompu.", restore=True)
                    return
                self._update_pingpong_time()
                self._update_title(self.current_time)
            finally:
                if self.is_playing and self.current_path and self._loop_timer_id is None:
                    self._loop_timer_id = self.root.after(50, self._check_loop_status)
            return

        try:
            # Mise à jour préalable du temps et de la durée (flux normal)
            ms = self.player.get_time()
            dur_ms = self.player.get_length()
            if dur_ms > 0:
                self.duration = float(dur_ms / 1000.0)
            if ms > 0:
                self.current_time = float(ms / 1000.0)
                self._highest_seen_playback_ms = max(getattr(self, "_highest_seen_playback_ms", 0), ms)

            if self.is_paused:
                self._update_title(self.current_time)
                return

            file_loop_active = self._file_loop_active
            # 1. Vérification du drapeau de fin de lecture VLC (Thread-safe)
            if not file_loop_active and self._vlc_ended_flag and can_end:
                self._vlc_ended_flag = False
                self._handle_video_ended_transition()
                return

            # 2. Vérification de fin de sous-boucle normale : repositionnement immédiat sans couper Direct3D
            if getattr(self, "video_direction", 1) == 1 and self.loop_end_time is not None:
                if self.current_time >= (self.loop_end_time - 0.08):
                    if can_end:
                        loop_start = self.loop_start_time if self.loop_start_time is not None else 0.0
                        self.player.set_time(int(loop_start * 1000.0))
                        self.current_time = loop_start
                        self._update_title(self.current_time)
                        return

            # 3. Vérification de fin en marche arrière
            if getattr(self, "video_direction", 1) == -1 and dur_ms > 0:
                if (dur_ms - ms) <= 150:
                    if can_end:
                        self._handle_video_ended_transition()
                        return

            # Détecte la fin de cycle des médias ouverts avec la répétition native VLC.
            # Une boucle de fichiers attend l'état Ended du lecteur.
            last_ms = getattr(self, "_last_seen_playback_ms", None)
            if not file_loop_active and not self.loop_entire_video and self.loop_end_time is None and self.video_direction == 1:
                # A. Détection du bouclage natif VLC (wrap-around : saut instantané du dernier quart vers le début entre 2 ticks)
                if last_ms is not None and dur_ms > 0 and last_ms >= (dur_ms * 0.80) and ms < (dur_ms * 0.20) and can_end:
                    self._handle_video_ended_transition()
                    return

                # B. Proximité immédiate de la fin de vidéo
                if dur_ms > 0 and can_end and self.current_time >= (self.duration - 0.08):
                    self._handle_video_ended_transition()
                    return

                # C. Horloge figée en fin de vidéo (> 92% de la durée pendant plus de 200 ms)
                if dur_ms > 0 and can_end and self.current_time >= (self.duration * 0.92):
                    last_change = getattr(self, "_last_seen_playback_time", now)
                    if last_ms is not None and ms == last_ms and (now - last_change) > 0.20:
                        self._handle_video_ended_transition()
                        return
            elif self.loop_entire_video and not file_loop_active:
                # En mode boucle infinie, réinitialiser la crête au rebouclage pour le nouveau cycle
                if last_ms is not None and dur_ms > 0 and last_ms >= (dur_ms * 0.80) and ms < (dur_ms * 0.20):
                    self._highest_seen_playback_ms = ms

            if ms != getattr(self, "_last_seen_playback_ms", None):
                self._last_seen_playback_ms = ms
                self._last_seen_playback_time = now

            state = self.player.get_state()
            if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                if state == vlc.State.Ended:
                    if file_loop_active or can_end:
                        self._handle_video_ended_transition()
                        return
                elif state == vlc.State.Stopped:
                    highest_ms = getattr(self, "_highest_seen_playback_ms", 0)
                    if (file_loop_active and self._vlc_ended_flag) or (dur_ms > 0 and highest_ms >= (dur_ms * 0.75) and can_end):
                        self._handle_video_ended_transition()
                        return
                elif state == vlc.State.Error:
                    print(f"[VideoHandler VLC] État d'erreur détecté sur {self.current_path.name if self.current_path else 'média'}. Récupération automatique...")
                    self.is_playing = False
                    self.is_paused = False
                    if hasattr(self.root, "eh") and self.root.liste.play_mode:
                        self.root.eh.on_video_ended()
                    return
                return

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
        eh = getattr(self.root, "eh", None)
        if getattr(eh, "collection_recording", False):
            return  # Le titre affiche la sélection et l'avertissement d'écrasement.
        cur_min, cur_sec = divmod(int(cur_time_sec), 60)
        tot_min, tot_sec = divmod(int(self.duration), 60)
        
        vol_pct = int(self.video_volume * 100)
        audio_status = "🔇" if self.video_muted else f"🔊 {vol_pct}%"
        
        loop_str = ""
        if getattr(self, "ping_pong_active", False):
            dir_icon = "◀️" if getattr(self, "video_direction", 1) == -1 else "▶️"
            if self.loop_start_time is not None and self.loop_end_time is not None:
                s_m, s_s = divmod(int(self.loop_start_time), 60)
                e_m, e_s = divmod(int(self.loop_end_time), 60)
                loop_str = f" 🔁 🏓 [Ping-Pong {dir_icon} {s_m:02d}:{s_s:02d} -> {e_m:02d}:{e_s:02d}]"
            else:
                loop_str = f" 🔁 🏓 [Ping-Pong {dir_icon}]"
        elif self.loop_entire_video and not self._file_loop_active:
            loop_str = " 🔁 [Boucle infinie active]"
        elif self.loop_start_time is not None and self.loop_end_time is not None:
            s_m, s_s = divmod(int(self.loop_start_time), 60)
            e_m, e_s = divmod(int(self.loop_end_time), 60)
            loop_str = f" 🔁 [{s_m:02d}:{s_s:02d} -> {e_m:02d}:{e_s:02d}]"
            
        sync_str = ""
        if hasattr(eh, "video_loop_label"):
            loop_str += eh.video_loop_label(self.current_path)
        if getattr(eh, "audio_sync_active", False) and not self._file_loop_active:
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
        self.video_direction = 1
        self.ping_pong_active = False
        self._cancel_pingpong_preparation()
        self._stop_loop_timer()
        try:
            self._stop_player()
        except Exception:
            pass
        self.current_path = None
        self.duration = 0.0
        self.current_time = 0.0
        self.clear_loop_bounds()

    def detruire(self):
        """Libère les ressources vidéo lors de la fermeture."""
        try:
            self.fermer()
        except Exception:
            pass
        if hasattr(self, "_audio_output"):
            self._audio_output.close()

    def __del__(self):
        self.detruire()

