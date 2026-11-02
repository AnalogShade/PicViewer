#PicDj.py

import sys
import os
from tkinterdnd2 import TkinterDnD
from liste import Liste
from ui import UI
from pathlib import Path
from image_handler import ImageHandler
from event_handler import EventHandler
from musique import MusicManager

from video_handler import VideoHandler
from media_cache_manager import MediaCacheManager
from logger import init_logger

def resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for PyInstaller """
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

class PicDj(TkinterDnD.Tk):
    def __init__(self):
        super().__init__()
        self.logger = init_logger()
        self.initialise_variables()
        self.create_components()
        self.eh.connect_events()
        
        # Charger l'icône personnalisée
        icon_path = resource_path("assets/PicDJ.ico")
        if os.path.exists(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

    def initialise_variables(self):
        self.delai_min = 1
        self.ih_id = None
        self.inversion_colors_active = False
        self._base_title = "PicDj"

    def create_components(self):
        self.ui = UI(self) 
        self.ih = ImageHandler()
        self.vh = VideoHandler(self, self.ui, self.ih)
        self.mcm = MediaCacheManager(self, self.ih, self.vh)
        self.liste = Liste()
        self.music_manager = MusicManager(self)
        self.eh = EventHandler(self, self.ui, self.ih, self.liste, self.music_manager, self.vh)
        
    def title(self, string=None):
        if string is None:
            return super().title()
        
        self._base_title = string
        audio_info = ""
        
        if hasattr(self, 'music_manager') and self.music_manager and getattr(self.music_manager, 'playlist', None):
            idx = getattr(self.music_manager, 'current_index', -1)
            if 0 <= idx < len(self.music_manager.playlist):
                track_name = self.music_manager.playlist[idx].name
                if track_name not in string:
                    audio_info = f" 🎵 {track_name}"
                
        super().title(f"{string}{audio_info}")

    def refresh_title(self):
        self.title(self._base_title)
        
    def charger_image_depuis_index(self):
        self.charger_image_courante()

    def charger_image_courante(self, from_slideshow=False):
        path = self.liste.get_current_path()
        if not path:
            return

        # Notification du MediaCacheManager pour la fenêtre élargie
        try:
            window_paths = self.eh.obtenir_fenetre_prechargement_elargie()
            prev_p, next_p = self.eh.obtenir_chemins_fenetre_active()
            self.mcm.update_active_window(path, window_paths=window_paths, previous_path=prev_p, next_path=next_p)
        except Exception:
            pass

        try:
            if self.vh.is_video_file(path):
                # Nettoyer tout timer diaporama résiduel (ex: venant d'une image précédente)
                if hasattr(self, 'eh') and not getattr(self.eh, 'audio_sync_active', False):
                    if getattr(self.eh, "play_after_id", None) is not None:
                        try:
                            self.after_cancel(self.eh.play_after_id)
                        except Exception:
                            pass
                        self.eh.play_after_id = None
                self.vh.charger_video(path)
                if not from_slideshow and self.liste.play_mode and hasattr(self, 'eh') and getattr(self.eh, 'audio_sync_active', False):
                    self.eh._reset_play_timer()
            else:
                self.vh.fermer()
                self.ih.charger(path)
                if self.inversion_colors_active:
                    self.ih.invert_colors()
                self.ui.render_fit()
                if hasattr(self, 'eh') and getattr(self.eh, 'collection_recording', False):
                    self.eh._update_collection_ui_indicators()
                elif hasattr(self, 'eh') and getattr(self.eh, 'active_loop_key', None) is not None:
                    # Titre maintenu par la boucle ou collection active en cours de lecture
                    pass
                elif hasattr(self, 'eh') and hasattr(self.eh, 'get_collection_info_for_path'):
                    is_in_col, col_id, col_count, ps_has_col, ps_count = self.eh.get_collection_info_for_path(path)
                    if is_in_col:
                        self.title(f"PicDj — {path.name}  📁 [Collection : {col_count} photos | Ctrl+1..9]")
                    elif ps_has_col:
                        self.title(f"PicDj — {path.name}  ⚠️ [Photoshoot dans une collection ({ps_count} photos), mais cette photo n'y est pas]")
                    else:
                        self.title(f"PicDj — {path.name}")
                else:
                    self.title(f"PicDj — {path.name}")
                if not from_slideshow and self.liste.play_mode and hasattr(self, 'eh') and self.eh:
                    self.eh._reset_play_timer()
        except Exception as e:
            self.title(f"Erreur : {e}")



    def destroy(self):
        if hasattr(self, 'vh') and self.vh:
            try:
                self.vh.detruire()
            except Exception:
                pass
        super().destroy()
if __name__ == "__main__":
    from license_checker import verify_license_or_login
    if not verify_license_or_login():
        sys.exit(0)

    app = PicDj()
    app.mainloop()