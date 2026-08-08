# logger.py

import sys
import os
import logging
from datetime import datetime
from pathlib import Path

class PicDjLogger:
    """
    Système de log léger pour PicDj.
    - Crée un dossier 'PicDj_débogage' sur le Bureau.
    - Enregistre toutes les sorties console (print, stdout, stderr, exceptions) avec horodatage.
    """
    def __init__(self):
        try:
            desktop = Path(os.path.expanduser("~")) / "Desktop"
            self.log_dir = desktop / "PicDj_débogage"
            self.log_dir.mkdir(exist_ok=True)
            
            today = datetime.now().strftime("%Y-%m-%d")
            self.log_file = self.log_dir / f"PicDj_debug_{today}.log"
            
            log_format = "[%(asctime)s] [%(levelname)s] %(message)s"
            date_format = "%Y-%m-%d %H:%M:%S"
            
            # Nettoyer d'éventuels handlers existants
            for handler in logging.root.handlers[:]:
                logging.root.removeHandler(handler)
                
            logging.basicConfig(
                filename=str(self.log_file),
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
            print(f"[PicDjLogger] Fichier de log actif sur le Bureau : {self.log_file}")
        except Exception as e:
            print(f"[PicDjLogger] Erreur initialisation logger: {e}")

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
