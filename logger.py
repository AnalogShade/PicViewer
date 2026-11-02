# logger.py

import sys
import os
import logging
from pathlib import Path

class PicDjLogger:
    """
    Système de log pour PicDj.
    - Crée un dossier 'logs' directement dans le dossier du projet.
    - Écrase le fichier 'picdj.log' à chaque lancement (dernière exécution uniquement).
    - Enregistre toutes les sorties console (print, stdout, stderr, exceptions) avec horodatage.
    """
    def __init__(self):
        try:
            if getattr(sys, 'frozen', False):
                base_dir = Path(sys.executable).parent
            else:
                base_dir = Path(__file__).resolve().parent

            self.log_dir = base_dir / "logs"
            self.log_dir.mkdir(exist_ok=True)
            self.log_file = self.log_dir / "picdj.log"
            
            log_format = "[%(asctime)s] [%(levelname)s] %(message)s"
            date_format = "%Y-%m-%d %H:%M:%S"
            
            # Nettoyer d'éventuels handlers existants
            for handler in logging.root.handlers[:]:
                logging.root.removeHandler(handler)
                
            logging.basicConfig(
                filename=str(self.log_file),
                filemode="w",
                level=logging.INFO,
                format=log_format,
                datefmt=date_format,
                encoding="utf-8"
            )
            
            self.logger = logging.getLogger("PicDj")
            self._redirect_outputs()
            self.logger.info("==========================================")
            self.logger.info("=== Démarrage de PicDj (Session Log) ===")
            self.logger.info("==========================================")
            print(f"[PicDjLogger] Fichier de log actif : {self.log_file}")
        except Exception as e:
            print(f"[PicDjLogger] Erreur initialisation logger: {e}")

    def info(self, msg: str):
        if getattr(self, "logger", None):
            self.logger.info(msg)
        else:
            print(msg)

    def warning(self, msg: str):
        if getattr(self, "logger", None):
            self.logger.warning(msg)
        else:
            print(f"[WARNING] {msg}")

    def error(self, msg: str):
        if getattr(self, "logger", None):
            self.logger.error(msg)
        else:
            print(f"[ERROR] {msg}")

    def _redirect_outputs(self):
        """Redirige sys.stdout et sys.stderr vers le logger et la console originale."""
        class StreamToLogger:
            def __init__(self, logger, log_level, original_stream):
                self.logger = logger
                self.log_level = log_level
                self.original_stream = original_stream

            def write(self, buf):
                for line in buf.rstrip().splitlines():
                    if line.strip():
                        self.logger.log(self.log_level, line.strip())
                if self.original_stream and hasattr(self.original_stream, "write"):
                    try:
                        self.original_stream.write(buf)
                    except Exception:
                        pass

            def flush(self):
                if self.original_stream and hasattr(self.original_stream, "flush"):
                    try:
                        self.original_stream.flush()
                    except Exception:
                        pass

        sys.stdout = StreamToLogger(self.logger, logging.INFO, sys.__stdout__)
        sys.stderr = StreamToLogger(self.logger, logging.ERROR, sys.__stderr__)

# Singleton global pour importation directe
_logger_instance = None

def init_logger():
    global _logger_instance
    if _logger_instance is None:
        _logger_instance = PicDjLogger()
    return _logger_instance
