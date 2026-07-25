"""
audio_bpm_listener.py - Module de détection du tempo (BPM) audio en temps réel pour PicViewer.
Utilise WASAPI Loopback Capture (via pyaudiowpatch) pour capturer le son système sous Windows
et calculer le BPM ainsi que l'intervalle idéal pour le diaporama.
"""

import threading
import time
import math
import numpy as np
from scipy.signal import butter, lfilter

try:
    import pyaudiowpatch as pyaudio
    HAS_PYAUDIO = True
except ImportError:
    HAS_PYAUDIO = False


class AudioBpmListener:
    def __init__(self, callback_on_bpm_update=None, update_interval_sec=2.0):
        """
        :param callback_on_bpm_update: Fonction appelée quand un nouveau BPM est mesuré (bpm, interval_ms).
        :param update_interval_sec: Intervalle de calcul du BPM (en secondes) pour économiser le CPU.
        """
        self.callback_on_bpm_update = callback_on_bpm_update
        self.update_interval_sec = update_interval_sec
        
        self.is_running = False
        self._thread = None
        self._lock = threading.Lock()
        
        self.current_bpm = 0.0
        self.current_interval_ms = 0
        self.last_update_time = 0
        
        # Filtre passe-bas (40Hz - 180Hz) pour isoler les basses / grosse caisse (kick)
        self.sample_rate = 44100
        self._init_bass_filter()

    def _init_bass_filter(self):
        """Prépare un filtre passe-bande léger pour concentrer la détection du tempo sur les basses."""
        try:
            nyq = 0.5 * self.sample_rate
            low = 40.0 / nyq
            high = 200.0 / nyq
            self.b_coeff, self.a_coeff = butter(2, [low, high], btype='band')
        except Exception:
            self.b_coeff, self.a_coeff = None, None

    def start(self):
        """Démarre le thread d'écoute audio."""
        if not HAS_PYAUDIO:
            print("[AudioBpmListener] ERREUR: pyaudiowpatch n'est pas disponible.")
            return False

        if self.is_running:
            return True

        self.is_running = True
        self._thread = threading.Thread(target=self._run_loopback_listener, daemon=True)
        self._thread.start()
        print("[AudioBpmListener] Écouteur WASAPI Loopback démarré.")
        return True

    def stop(self):
        """Arrête l'écoute audio."""
        self.is_running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        print("[AudioBpmListener] Écouteur WASAPI Loopback arrêté.")

    def _run_loopback_listener(self):
        p = None
        stream = None
        try:
            p = pyaudio.PyAudio()
            
            # Recherche de l'appareil WASAPI Loopback par défaut
            wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_speakers = p.get_device_info_by_index(wasapi_info['defaultOutputDevice'])

            if not default_speakers.get('isLoopbackDevice', False):
                for loopback in p.get_loopback_device_info_generator():
                    if default_speakers['name'] in loopback['name']:
                        default_speakers = loopback
                        break
                else:
                    default_speakers = p.get_default_loopback_device_info()

            self.sample_rate = int(default_speakers['defaultSampleRate'])
            channels = int(default_speakers['maxInputChannels'])
            self._init_bass_filter()

            # Fenêtre audio de 3.5 secondes pour l'analyse
            buffer_size_samples = int(self.sample_rate * 3.5)
            audio_buffer = np.zeros(buffer_size_samples, dtype=np.float32)
            buffer_pos = 0

            frames_per_buffer = 1024
            stream = p.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=self.sample_rate,
                input=True,
                input_device_index=default_speakers['index'],
                frames_per_buffer=frames_per_buffer
            )

            last_calc_time = time.time()

            while self.is_running:
                try:
                    data = stream.read(frames_per_buffer, exception_on_overflow=False)
                except Exception:
                    continue

                if not data or not self.is_running:
                    break

                # Conversion audio int16 en mono float32
                samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
                if channels > 1:
                    samples = samples.reshape(-1, channels).mean(axis=1)

                num_samples = len(samples)
                if num_samples == 0:
                    continue

                # Remplissage du buffer circulaire
                if buffer_pos + num_samples <= buffer_size_samples:
                    audio_buffer[buffer_pos:buffer_pos + num_samples] = samples
                    buffer_pos += num_samples
                else:
                    overflow = (buffer_pos + num_samples) - buffer_size_samples
                    audio_buffer[:-overflow] = audio_buffer[overflow:]
                    audio_buffer[-num_samples:] = samples
                    buffer_pos = buffer_size_samples

                # Calcul du BPM à intervalle régulier (ex: toutes les 2 secondes)
                now = time.time()
                if now - last_calc_time >= self.update_interval_sec and buffer_pos >= int(self.sample_rate * 2.0):
                    last_calc_time = now
                    bpm, interval_ms = self._calculate_bpm(audio_buffer[:buffer_pos])
                    
                    if bpm > 0:
                        with self._lock:
                            self.current_bpm = bpm
                            self.current_interval_ms = interval_ms
                            self.last_update_time = now

                        if self.callback_on_bpm_update:
                            try:
                                self.callback_on_bpm_update(bpm, interval_ms)
                            except Exception as e:
                                print(f"[AudioBpmListener] Erreur callback: {e}")

        except Exception as err:
            print(f"[AudioBpmListener] Erreur flux WASAPI: {err}")
        finally:
            if stream:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if p:
                try:
                    p.terminate()
                except Exception:
                    pass
            self.is_running = False

    def _calculate_bpm(self, signal):
        """
        Calcule le BPM à partir d'un segment de signal audio.
        Retourne tuple (bpm, interval_ms).
        """
        if len(signal) < self.sample_rate:
            return 0.0, 0

        # Vérification du silence (volume trop faible)
        rms = np.sqrt(np.mean(signal ** 2))
        if rms < 0.005:  # Signal quasi muet
            return 0.0, 0

        # 1. Filtrage sur les basses si disponible
        if self.b_coeff is not None and self.a_coeff is not None:
            try:
                filtered = lfilter(self.b_coeff, self.a_coeff, signal)
            except Exception:
                filtered = signal
        else:
            filtered = signal

        # 2. Calcul de l'enveloppe d'énergie (redressement + passe-bas)
        env = np.abs(filtered)
        # Décimation / sous-échantillonnage pour alléger le calcul (ex: 200 Hz)
        downsample_factor = max(1, int(self.sample_rate / 200))
        env_ds = env[::downsample_factor]
        fs_ds = self.sample_rate / downsample_factor

        # Retirer la composante continue (moyenne)
        env_ds -= np.mean(env_ds)

        if np.max(np.abs(env_ds)) == 0:
            return 0.0, 0

        # 3. Autocorrélation de l'enveloppe
        corr = np.correlate(env_ds, env_ds, mode='full')
        corr = corr[len(corr)//2:]  # Garder seulement les lags positifs

        # Plage de BPM recherchée : 60 à 180 BPM
        min_bpm = 60.0
        max_bpm = 180.0
        min_lag = int(fs_ds * (60.0 / max_bpm))
        max_lag = int(fs_ds * (60.0 / min_bpm))

        if max_lag >= len(corr) or min_lag >= max_lag:
            return 0.0, 0

        # Recherche du pic maximal dans la plage de lag
        search_window = corr[min_lag:max_lag]
        if len(search_window) == 0:
            return 0.0, 0

        best_lag_offset = np.argmax(search_window)
        best_lag = min_lag + best_lag_offset

        if corr[best_lag] <= 0:
            return 0.0, 0

        # Conversion du lag en BPM et en intervalle ms
        bpm = float((60.0 * fs_ds) / best_lag)
        interval_ms = int(round(60000.0 / bpm))

        # Ajustement des bornes
        bpm = round(bpm, 1)
        return bpm, interval_ms

    def get_current_info(self):
        with self._lock:
            return self.current_bpm, self.current_interval_ms
