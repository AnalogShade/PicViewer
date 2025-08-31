# liste.py

import random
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
 
    #setters
    def set_path(self, raw_path_str):
        raw = raw_path_str.strip()
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1]
        if "}" in raw:
            path = Path(raw.split("}")[0])
        else:
            path = Path(raw.split()[0])

        if not path.exists():
            parts = raw.split()
            if parts:
                path = Path(parts[0])
        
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
            return random.randint(0, len(self.image_list) - 1)
        else:
            return (self.current_index + 1) % len(self.image_list)
        
    def get_previous_index(self):
        if not self.image_list:
            return 0
        if self.previous_index != self.current_index:
            result = self.previous_index
        else:
            result = (self.current_index - 1) % len(self.image_list)

        self.previous_index = result
        return result
    
    def get_current_path(self):
        if 0 <= self.current_index < len(self.image_list):
            return self.image_list[self.current_index]
        return None

    
        
        

    