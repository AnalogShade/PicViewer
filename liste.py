# liste.py

import random
from pathlib import Path
from urllib.parse import unquote
from pathlib import Path


class Liste:
    def __init__(self):
        self.image_list = []
        self.current_index = -1
        self.previous_index = -1
        self.diaporama_intervalle = 2000
        self.play_mode = False        
        self.random_play = False
        self.sub_list = []
        self.sub_list_playback = False   
        self.path = None
        self.app = None
        self.reverse_play = False

 
    #setters
    def set_path(self, raw_path_str):

        # Nettoyage du drag & drop
        raw = raw_path_str.strip().strip("{}").replace("file:///", "")
        raw = unquote(raw)

        # Tu ne coupes rien ici, tu gardes le chemin complet
        path = Path(raw)

        if path.exists():
            self.path = path
            return True
        else:
            return False

    #getters
    def get_next_index(self):
        if not self.image_list:
            return 0
        if self.random_play:
            if len(self.image_list) > 1:
                candidates = [i for i in range(len(self.image_list)) if i != self.current_index]
                return random.choice(candidates)
            return 0
        else:
            return (self.current_index + 1) % len(self.image_list)
        
    def get_previous_index(self):
        if not self.image_list:
            return 0
            
        if self.random_play:
            # Mode aléatoire : on retourne à l'image réellement "consultée" juste avant
            if self.previous_index != self.current_index and self.previous_index != -1:
                result = self.previous_index
            else:
                result = (self.current_index - 1) % len(self.image_list)
        else:
            # Mode séquentiel : navigation strictement linéaire (index - 1)
            # même si l'utilisateur a sauté d'un bout à l'autre de la liste.
            result = (self.current_index - 1) % len(self.image_list)

        self.previous_index = result
        return result
    
    def get_current_path(self):
        if 0 <= self.current_index < len(self.image_list):
            return self.image_list[self.current_index]
        return None
    
    def is_video_path(self, path: Path) -> bool:
        if not path:
            return False
        video_exts = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".ogv"}
        return path.suffix.lower() in video_exts

    def is_current_video(self) -> bool:
        p = self.get_current_path()
        return self.is_video_path(p) if p else False

    
        
        

    