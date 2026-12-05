import vlc
import time
import subprocess
import threading
import hashlib
import tempfile
from pathlib import Path

from video_audio import VideoAudioOutput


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
        
        # Mode Ping-Pong vidéo (Aller-retour en boucle sans couture)
        self.ping_pong_active = False
        self.video_direction = 1       # 1: Avant, -1: Arrière
        self.pingpong_media_path = None
        self._is_playing_pingpong_media = False
        self._pingpong_cache = {}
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

    def charger_video(self, path: Path, loop: bool = None, start_time: float = None, stop_time: float = None, resume_time: float = None):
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
        old_dur = getattr(self, "duration", 0.0)
        self.duration = old_dur if old_dur > 0 else 0.0
        self.current_time = resume_time if resume_time is not None else (s_t if s_t is not None else 0.0)
        self.video_direction = 1
        self.pingpong_media_path = None
        self._is_playing_pingpong_media = False
        self._video_start_time = time.time()
        self._vlc_ended_flag = False
        self._last_seen_playback_ms = None
        self._highest_seen_playback_ms = 0
        self._last_seen_playback_time = time.time()

        # Si le mode ping-pong est actif, préparer le flux monolithique boomerang
        if getattr(self, "ping_pong_active", False):
            self._prepare_pingpong_video(path, s_t, e_t)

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
                media = self.root.mcm.get_vlc_media(path, loop=True, start_time=s_t, stop_time=e_t)
            if media is None:
                opts = [":file-caching=300", ":network-caching=300", ":no-sub-autodetect-file"]
                if not getattr(self, "ping_pong_active", False):
                    opts.append(":input-repeat=65535")
                if s_t is not None and s_t >= 0:
                    opts.append(f":start-time={s_t:.3f}")
                if e_t is not None and e_t > 0:
                    opts.append(f":stop-time={e_t:.3f}")
                media = self.vlc_instance.media_new(str(path), *opts)

            self.player.set_media(media)
            self._audio_output.prepare(self.video_volume, self.video_muted)

            # Déclencher la lecture native
            self.player.play()
            self.is_playing = True
            self.is_paused = False

            # Reprise à la position demandée sans altérer la boucle native
            if resume_time is not None and resume_time > 0:
                seek_ms = int(resume_time * 1000.0)
                try:
                    self.player.set_time(seek_ms)
                except Exception:
                    pass
                def _do_resume(target=seek_ms):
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
            print(f"[VideoHandler VLC] Chargé : {path.name} (Boucle={should_loop}, PingPong={getattr(self, 'ping_pong_active', False)})")
        except Exception as e:
            print(f"[VideoHandler VLC] Erreur chargement : {e}")

    def _prepare_pingpong_video(self, path: Path, start_time: float = None, stop_time: float = None):
        """Génère en arrière-plan la version Ping-Pong sans couture du segment vidéo via FFmpeg avec mise en cache."""
        if not path or not path.exists():
            return

        try:
            s_val = round(start_time, 2) if start_time is not None else None
            e_val = round(stop_time, 2) if stop_time is not None else None
            st = path.stat()
            cache_key = (str(path.resolve()), s_val, e_val, st.st_mtime, st.st_size)

            if cache_key in self._pingpong_cache:
                cached_p = self._pingpong_cache[cache_key]
                if cached_p and cached_p.exists() and cached_p.stat().st_size > 0:
                    self.pingpong_media_path = cached_p
                    if self.ping_pong_active and not self._is_playing_pingpong_media:
                        self.root.after(0, self._load_pingpong_media)
                    return

            key_str = f"pp_{path.resolve()}_{s_val}_{e_val}_{st.st_mtime}_{st.st_size}"
            key_hash = hashlib.md5(key_str.encode("utf-8")).hexdigest()
            # Les anciens fichiers pouvaient provenir du repli silencieux de FFmpeg.
            output_path = self._cache_dir / f"pp_v2_{key_hash}.mp4"

            if output_path.exists() and output_path.stat().st_size > 0:
                self._pingpong_cache[cache_key] = output_path
                self.pingpong_media_path = output_path
                if self.ping_pong_active and not self._is_playing_pingpong_media:
                    self.root.after(0, self._load_pingpong_media)
                return

            def _worker():
                render_path = None
                try:
                    try:
                        probe = subprocess.run(
                            ["ffprobe", "-v", "error", "-select_streams", "a:0",
                             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                            capture_output=True,
                        )
                        video_only = probe.returncode == 0 and not probe.stdout.strip()
                    except FileNotFoundError:
                        video_only = False

                    # Aller-retour sans répétition des images aux extrémités.
                    video_filter = (
                        "[0:v]split=2[fwd][to_rev];"
                        "[to_rev]trim=start_frame=1,reverse,trim=start_frame=1[rev];"
                        "[fwd][rev]concat=n=2:v=1:a=0[outv]"
                    )
                    audio_filter = (
                        ";[0:a:0]asplit=2[afwd][ato_rev];"
                        "[ato_rev]areverse[arev];"
                        "[afwd][arev]concat=n=2:v=0:a=1[outa]"
                    )
                    with tempfile.NamedTemporaryFile(dir=self._cache_dir, suffix=".mp4", delete=False) as tmp:
                        render_path = Path(tmp.name)

                    cmd = ["ffmpeg", "-y"]
                    if s_val is not None and e_val is not None:
                        cmd.extend(["-ss", f"{s_val:.3f}", "-to", f"{e_val:.3f}"])
                    cmd.extend([
                        "-i", str(path),
                        "-filter_complex", video_filter if video_only else video_filter + audio_filter,
                        "-map", "[outv]",
                        "-c:v", "libx264",
                        "-preset", "ultrafast",
                        "-crf", "22",
                    ])
                    if not video_only:
                        cmd.extend(["-map", "[outa]", "-c:a", "aac"])
                    cmd.append(str(render_path))
                    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if res.returncode != 0 or render_path.stat().st_size == 0:
                        print(f"[VideoHandler] Génération Ping-Pong impossible pour {path.name}. Lecture originale conservée.")
                        return

                    render_path.replace(output_path)
                    self._pingpong_cache[cache_key] = output_path
                    if self.current_path == path and getattr(self, "ping_pong_active", False):
                        self.pingpong_media_path = output_path
                        print(f"[VideoHandler] Flux Ping-Pong sans couture prêt : {output_path.name}")
                        self.root.after(0, self._load_pingpong_media)
                except Exception as err:
                    print(f"[VideoHandler] Erreur génération Ping-Pong: {err}")
                finally:
                    if render_path is not None:
                        render_path.unlink(missing_ok=True)

            t = threading.Thread(target=_worker, daemon=True)
            t.start()
        except Exception as e:
            print(f"[VideoHandler] Erreur _prepare_pingpong_video: {e}")

    def _load_pingpong_media(self):
        """Bascule VLC sur le flux monolithique Ping-Pong avec répétition native 65535 (0 ms)."""
        if not self.ping_pong_active or not self.pingpong_media_path or not self.pingpong_media_path.exists():
            return
        seg_duration = (self.loop_end_time - self.loop_start_time) if (self.loop_start_time is not None and self.loop_end_time is not None) else self.duration
        rel_t = max(0.0, min(seg_duration, self.current_time - (self.loop_start_time or 0.0))) if seg_duration > 0 else 0.0

        try:
            # Ne JAMAIS ajouter :start-time ici car cela redéfinit le point d'entrée permanent de boucle
            opts = [":file-caching=300", ":network-caching=300", ":no-sub-autodetect-file", ":input-repeat=65535"]
            media = self.vlc_instance.media_new(str(self.pingpong_media_path), *opts)
            self.player.set_media(media)
            self._audio_output.prepare(self.video_volume, self.video_muted)
            self.player.play()
            self._planifier_neutralisation()

            if rel_t > 0.05:
                seek_ms = int(rel_t * 1000.0)
                try:
                    self.player.set_time(seek_ms)
                except Exception:
                    pass
                def _do_pingpong_seek(target=seek_ms):
                    try:
                        self.player.set_time(target)
                    except Exception:
                        pass
                self.root.after(40, _do_pingpong_seek)

            self._is_playing_pingpong_media = True
            self.video_direction = 1
            self._video_start_time = time.time()
            self.is_playing = True
            self.is_paused = False
            self._start_loop_timer()
            self._update_title(self.current_time)
        except Exception as e:
            print(f"[VideoHandler] Erreur _load_pingpong_media: {e}")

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
        if getattr(self, "_is_playing_pingpong_media", False):
            seg_duration = (self.loop_end_time - self.loop_start_time) if (self.loop_start_time is not None and self.loop_end_time is not None) else self.duration
            rel_t = max(0.0, min(seg_duration, time_sec - (self.loop_start_time or 0.0))) if seg_duration > 0 else 0.0
            self.player.set_time(int(rel_t * 1000.0))
            self.video_direction = 1
            self.current_time = time_sec
            self._update_title(time_sec)
            return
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
        self.video_direction = 1
        self._is_playing_pingpong_media = False
        self.pingpong_media_path = None
        if getattr(self, "ping_pong_active", False) and self.current_path:
            self._prepare_pingpong_video(self.current_path, start_sec, end_sec)
        if self.current_path:
            self.charger_video(self.current_path, loop=True, start_time=start_sec, stop_time=end_sec)

    def toggle_entire_video_loop(self):
        """Bascule on/off la répétition en boucle de la vidéo courante entière (Touche 0) de manière fluide et non destructive."""
        self.loop_entire_video = not getattr(self, "loop_entire_video", False)
        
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

        # Si aucune vidéo n'est en cours de lecture, recharger avec le nouvel état
        if not getattr(self, "is_playing", False) and self.current_path:
            self.charger_video(self.current_path, loop=self.loop_entire_video)

        return self.loop_entire_video

    def clear_loop_bounds(self):
        """Efface la sous-boucle vidéo."""
        had_bounds = (self.loop_start_time is not None or self.loop_end_time is not None)
        self.loop_start_time = None
        self.loop_end_time = None
        self.video_direction = 1
        self._is_playing_pingpong_media = False
        self.pingpong_media_path = None
        if had_bounds and self.current_path and not getattr(self, "loop_entire_video", False):
            cur_t = self.current_time
            self.charger_video(self.current_path, loop=False, resume_time=cur_t)

    def set_ping_pong(self, active: bool, reload_if_needed: bool = True):
        """Active ou désactive le mode ping-pong vidéo."""
        self.ping_pong_active = bool(active)
        if not self.ping_pong_active:
            if getattr(self, "_is_playing_pingpong_media", False):
                self._is_playing_pingpong_media = False
                if reload_if_needed and self.current_path:
                    cur_t = self.current_time
                    loop_on = getattr(self, "loop_entire_video", False) or (self.loop_start_time is not None and self.loop_end_time is not None)
                    self.charger_video(self.current_path, loop=loop_on, start_time=self.loop_start_time, stop_time=self.loop_end_time, resume_time=cur_t)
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
        now = time.time()
        # Sécurité : ignorer si la vidéo a démarré il y a moins de 150 ms (évite les faux positifs d'arrêt précédent)
        if (now - getattr(self, "_video_start_time", 0.0)) < 0.15:
            return

        # Si le flux monolithique Ping-Pong est actif, il boucle nativement (0 ms)
        if getattr(self, "_is_playing_pingpong_media", False):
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
        if getattr(self, "loop_entire_video", False):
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

        # 0. Si le flux monolithique Ping-Pong est en cours de lecture
        if getattr(self, "_is_playing_pingpong_media", False) and getattr(self, "ping_pong_active", False):
            try:
                ms = self.player.get_time()
                if ms > 0:
                    elapsed = float(ms / 1000.0)
                    seg_duration = (self.loop_end_time - self.loop_start_time) if (self.loop_start_time is not None and self.loop_end_time is not None) else self.duration
                    if seg_duration <= 0:
                        total_len = self.player.get_length()
                        if total_len > 0:
                            self.duration = float(total_len / 2000.0)
                            seg_duration = self.duration
                    if seg_duration > 0:
                        cycle_pos = elapsed % (2.0 * seg_duration)
                        if cycle_pos <= seg_duration:
                            self.video_direction = 1
                            self.current_time = (self.loop_start_time or 0.0) + cycle_pos
                        else:
                            self.video_direction = -1
                            rev_elapsed = cycle_pos - seg_duration
                            base_end = self.loop_end_time if self.loop_end_time is not None else self.duration
                            self.current_time = max((self.loop_start_time or 0.0), base_end - rev_elapsed)
                self._update_title(self.current_time)
            except Exception:
                pass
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

            # 1. Vérification du drapeau de fin de lecture VLC (Thread-safe)
            if getattr(self, "_vlc_ended_flag", False):
                if can_end:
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

            # 4. Sécurité anti-blocage LibVLC EOF : détection de fin de cycle vers le prochain média
            # IMPORTANT : Ne s'applique QUE si la vidéo n'est PAS en mode boucle infinie (Touche 0)
            last_ms = getattr(self, "_last_seen_playback_ms", None)
            if not getattr(self, "loop_entire_video", False) and self.loop_end_time is None and getattr(self, "video_direction", 1) == 1:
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
            elif getattr(self, "loop_entire_video", False):
                # En mode boucle infinie, réinitialiser la crête au rebouclage pour le nouveau cycle
                if last_ms is not None and dur_ms > 0 and last_ms >= (dur_ms * 0.80) and ms < (dur_ms * 0.20):
                    self._highest_seen_playback_ms = ms

            if ms != getattr(self, "_last_seen_playback_ms", None):
                self._last_seen_playback_ms = ms
                self._last_seen_playback_time = now

            state = self.player.get_state()
            if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                if state == vlc.State.Ended:
                    if can_end:
                        self._handle_video_ended_transition()
                        return
                elif state == vlc.State.Stopped:
                    highest_ms = getattr(self, "_highest_seen_playback_ms", 0)
                    if dur_ms > 0 and highest_ms >= (dur_ms * 0.75) and can_end:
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
        if getattr(self, "ping_pong_active", False):
            dir_icon = "◀️" if getattr(self, "video_direction", 1) == -1 else "▶️"
            if self.loop_start_time is not None and self.loop_end_time is not None:
                s_m, s_s = divmod(int(self.loop_start_time), 60)
                e_m, e_s = divmod(int(self.loop_end_time), 60)
                loop_str = f" 🔁 🏓 [Ping-Pong {dir_icon} {s_m:02d}:{s_s:02d} -> {e_m:02d}:{e_s:02d}]"
            else:
                loop_str = f" 🔁 🏓 [Ping-Pong {dir_icon}]"
        elif getattr(self, "loop_entire_video", False):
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
        self.video_direction = 1
        self.ping_pong_active = False
        self._is_playing_pingpong_media = False
        self.pingpong_media_path = None
        self._stop_loop_timer()
        try:
            self.player.stop()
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

