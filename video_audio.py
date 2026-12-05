"""Récupération de la sortie audio du lecteur LibVLC."""

from collections import deque
from time import monotonic

import vlc


class VideoAudioOutput:
    # LibVLC construit cette chaîne de conversion après l'ouverture de la sortie PCM.
    _OUTPUT_READY = b"conversion pipeline complete"
    _OUTPUT_ERRORS = (
        b"failed to create audio output",
        b"cannot get default device (error",
        b"cannot get selected device %ls (error",
        b"cannot initialize audio client (error",
        b"cannot get current padding (error",
        b"cannot get buffer (error",
        b"cannot release buffer (error",
        b"session disconnected: %s",
    )
    _RETRY_INTERVAL = 0.5
    _RETRY_COOLDOWN = 3.0
    _PREFERRED_RETRY_DELAY = 15.0

    def __init__(self, instance, player):
        self._instance = instance
        self._player = player
        self._events = deque(maxlen=1)
        self._failure = None
        self._tried_devices = set()
        self._retry_after = 0.0
        self._last_attempt = None
        self._fallback_since = None
        self._log_callback = None
        try:
            callback = vlc.CallbackDecorators.LogCb(self._on_log)
            instance.log_set(callback, None)
            self._log_callback = callback
        except (AttributeError, NameError) as error:
            print(f"[Audio vidéo] Suivi de la sortie indisponible : {error}")

    def _on_log(self, _data, level, _context, message, _args):
        # Les notifications viennent des threads de VLC. Le lecteur est piloté par Tk.
        if message == self._OUTPUT_READY or (
            level >= vlc.LogLevel.ERROR.value and message and message.startswith(self._OUTPUT_ERRORS)
        ):
            self._events.append(message)

    def prepare(self, volume, muted):
        self._events.clear()
        self._failure = None
        now = monotonic()
        if self._fallback_since is not None and now - self._fallback_since >= self._PREFERRED_RETRY_DELAY:
            # Retenter la sortie Windows au changement de média, après un délai sur la sortie de secours.
            self._select_device(b"", "sortie Windows par défaut", now)
        self._apply_volume(volume, muted)

    def check(self, volume, muted):
        now = monotonic()
        if self._events:
            message = self._events.pop()
            if message == self._OUTPUT_READY:
                self._apply_volume(volume, muted)
                if self._failure is not None:
                    print("[Audio vidéo] Sortie réouverte.")
                self._failure = None
                return
            if self._failure is None:
                self._failure = message
                if self._last_attempt is None or now - self._last_attempt >= self._RETRY_COOLDOWN:
                    self._tried_devices.clear()
                # Laisser à LibVLC un court délai pour gérer lui-même la reconnexion.
                self._retry_after = max(self._retry_after, now + 0.15)
                print(f"[Audio vidéo] Erreur de sortie LibVLC ({message.decode('utf-8', 'replace')}).")

        if self._failure is None or now < self._retry_after:
            return
        self._retry_after = now + self._RETRY_INTERVAL
        device = self._next_device()
        if device is None:
            self._tried_devices.clear()
            self._retry_after = now + self._RETRY_COOLDOWN
            return
        device_id, name = device
        self._select_device(device_id, name, now)
        self._apply_volume(volume, muted)

    def _next_device(self):
        if b"" not in self._tried_devices:
            return b"", "sortie Windows par défaut"

        first = self._player.audio_output_device_enum()
        if not first:
            return None
        try:
            node = first
            while node:
                device = node.contents
                if device.device and device.device not in self._tried_devices:
                    name = (device.description or device.device).decode("utf-8", "replace")
                    return device.device, name
                node = device.next
        finally:
            vlc.libvlc_audio_output_device_list_release(first)
        return None

    def _select_device(self, device_id, name, now):
        self._tried_devices.add(device_id)
        self._last_attempt = now
        self._retry_after = now + self._RETRY_INTERVAL
        self._fallback_since = now if device_id else None
        self._player.audio_output_device_set(None, device_id)
        print(f"[Audio vidéo] Réouverture automatique de la sortie ({name}).")

    def _apply_volume(self, volume, muted):
        self._player.audio_set_volume(int(volume * 100))
        self._player.audio_set_mute(muted)

    def close(self):
        if self._log_callback is not None:
            self._instance.log_unset()
            self._log_callback = None
