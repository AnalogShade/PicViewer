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
        self.liste = Liste()
        self.music_manager = MusicManager(self)
        self.eh = EventHandler(self, self.ui, self.ih, self.liste, self.music_manager)
        
    def title(self, string=None):
        if string is None:
            return super().title()
        
        self._base_title = string
        audio_info = ""
        
        if hasattr(self, 'music_manager') and self.music_manager and getattr(self.music_manager, 'playlist', None):
            idx = getattr(self.music_manager, 'current_index', -1)
            if 0 <= idx < len(self.music_manager.playlist):
                track_name = self.music_manager.playlist[idx].name
                audio_info = f" 🎵 {track_name}"
                
        super().title(f"{string}{audio_info}")

    def refresh_title(self):
        self.title(self._base_title)
        
    def charger_image_depuis_index(self):
        path = self.liste.image_list[self.liste.current_index]
        try:
            self.ih.charger(path)
            self.title(f"PicDj — {path.name}")
            self.ui.render_fit()
        except Exception as e:
            self.title(f"Erreur : {e}")

           
    
                
    def charger_image_courante(self):
        path = self.liste.get_current_path()
        if not path:
            return
        try:
            self.ih.charger(path)
            if self.inversion_colors_active:
                self.ih.invert_colors()
            self.title(f"PicDj — {path.name}")
            self.ui.render_fit()
        except Exception as e:
            self.title(f"Erreur : {e}")

    

if __name__ == "__main__":
    app = PicDj()
    app.mainloop()