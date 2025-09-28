#PicDj.py

from tkinterdnd2 import TkinterDnD
from liste import Liste
from ui import UI
from pathlib import Path
from image_handler import ImageHandler
from event_handler import EventHandler

class PicDj(TkinterDnD.Tk):
    def __init__(self):
        super().__init__()
        self.initialise_variables()
        self.create_components()
        self.eh.connect_events()

    def initialise_variables(self):
        self.delai_min = 100
        self.ih_id = None
        self.inversion_colors_active = False

    def create_components(self):
        self.ui = UI(self) 
        self.ih = ImageHandler()
        self.liste = Liste()
        self.eh = EventHandler(self, self.ui, self.ih, self.liste)
        
        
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