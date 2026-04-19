import pygame
from pathlib import Path

class MusicManager:
    def __init__(self, root):
        self.root = root
        self.playlist = []
        self.current_index = -1
        self.is_paused = False  # Track pause state explicitly
        
        # Initialize pygame mixer securely
        try:
            pygame.mixer.init()
            self._mixer_ready = True
        except Exception as e:
            print(f"Erreur d'initialisation de Pygame Mixer: {e}")
            self._mixer_ready = False

        self.current_volume = 0.5
        self.pre_mute_volume = self.current_volume
        self.is_muted = False
        if self._mixer_ready:
            pygame.mixer.music.set_volume(self.current_volume)

        # Set up a polling loop to cleanly move to next track when a song ends
        if self._mixer_ready:
            self._intentional_stop = True
            self._poll_music_events()

    def _poll_music_events(self):
        """Poll get_busy to detect when a song finishes naturally."""
        if self._mixer_ready and self.current_index != -1:
            if not self.is_paused and not self._intentional_stop:
                if not pygame.mixer.music.get_busy():
                    # Song ended naturally (or failed), play the next one
                    self.play_next()
                    
        # Schedule the next poll
        if hasattr(self, 'root') and self.root:
            self.root.after(500, self._poll_music_events)

    def add_tracks(self, tracks: list[Path], auto_play: bool = False):
        if not self._mixer_ready or not tracks:
            return
            
        was_empty = (len(self.playlist) == 0)
        self.playlist.extend(tracks)
        
        # If it was empty, select the newly added first track
        if was_empty:
            self.current_index = 0
            if auto_play:
                self.play_track(self.current_index)
            else:
                self._intentional_stop = True
        else:
            # If auto_play is on and nothing was playing, start the newly added batch
            if auto_play and not pygame.mixer.music.get_busy() and not self.is_paused:
                self.current_index = len(self.playlist) - len(tracks)
                self.play_track(self.current_index)

    def play_track(self, index: int, start_time: float = 0.0):
        if not self._mixer_ready or not self.playlist:
            return
            
        if 0 <= index < len(self.playlist):
            self.current_index = index
            try:
                # Load and play
                pygame.mixer.music.load(str(self.playlist[self.current_index]))
                pygame.mixer.music.play(start=start_time)
                self.is_paused = False
                self._intentional_stop = False
                # Optionally notify UI
                print(f"Playing music: {self.playlist[self.current_index].name}")
                if hasattr(self, 'root') and hasattr(self.root, 'refresh_title'):
                    self.root.refresh_title()
            except Exception as e:
                print(f"Erreur de lecture de la piste: {e}")
                # Skip to next if it fails?
                # self.play_next()

    def play_next(self):
        if not self.playlist:
            return
        
        self.current_index = (self.current_index + 1) % len(self.playlist)
        self.play_track(self.current_index)

    def play_previous(self):
        if not self.playlist:
            return
            
        self.current_index = (self.current_index - 1) % len(self.playlist)
        self.play_track(self.current_index)

    def pause(self):
        if not self._mixer_ready:
            return
        pygame.mixer.music.pause()
        self.is_paused = True

    def unpause(self):
        """Resume playback or start if stopped but tracks exist."""
        if not self._mixer_ready or not self.playlist:
            return
            
        # If we have tracks but haven't started playing any yet
        if self.current_index == -1:
            self.play_next()
            return
            
        # Unpause
        pygame.mixer.music.unpause()
        self.is_paused = False
        
        # If it wasn't paused but stopped natively, restart it
        if not pygame.mixer.music.get_busy():
            self.play_track(self.current_index)

    def stop(self):
        if not self._mixer_ready:
            return
        self._intentional_stop = True
        pygame.mixer.music.stop()
        self.is_paused = False

    def clear_playlist(self):
        self.stop()
        self.playlist.clear()
        self.current_index = -1
        if hasattr(self, 'root') and hasattr(self.root, 'refresh_title'):
            self.root.refresh_title()

    def remove_current_track(self):
        if not self.playlist or self.current_index == -1:
            return
            
        was_busy = pygame.mixer.music.get_busy() or (not self.is_paused and not self._intentional_stop)
        
        self.playlist.pop(self.current_index)
        
        if not self.playlist:
            self.clear_playlist()
            return
            
        if self.current_index >= len(self.playlist):
            self.current_index = 0
            
        pygame.mixer.music.stop()
        
        if was_busy:
            self.play_track(self.current_index)
        else:
            if hasattr(self, 'root') and hasattr(self.root, 'refresh_title'):
                self.root.refresh_title()

    def get_volume(self):
        return self.current_volume

    def set_volume(self, value):
        if not self._mixer_ready:
            return
        self.current_volume = max(0.0, min(1.0, value))
        pygame.mixer.music.set_volume(self.current_volume)
        if self.current_volume > 0:
            self.is_muted = False

    def toggle_mute(self):
        if not self._mixer_ready:
            return
        if self.is_muted:
            self.set_volume(self.pre_mute_volume)
            self.is_muted = False
        else:
            self.pre_mute_volume = self.current_volume
            self.set_volume(0.0)
            self.is_muted = True
        return self.is_muted

    def get_position_ms(self):
        """Returns the current playback position in milliseconds."""
        if not self._mixer_ready or self._intentional_stop:
            return 0
        try:
            return pygame.mixer.music.get_pos()
        except Exception:
            return 0
