"""
license_checker.py - Module autonome de gestion de licence sécurisée pour PicDJ.
Écosystème LouisCo Numérique (https://louisconumerique.ca)

Fonctionnalités :
1. Empreinte matérielle (get_machine_fingerprint) pour lier la licence à la machine.
2. Signature d'intégrité SHA-256 (_compute_checksum) pour empêcher la falsification.
3. Cache local de 30 jours (démarrage instantané < 1 ms si valide).
4. Auto-réparation et Loopback SSO Web : ouvre le navigateur sur louisconumerique.ca
   uniquement si la licence est absente, expirée ou corrompue.
"""

import os
import sys
import json
import time
import uuid
import platform
import hashlib
import webbrowser
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from typing import Dict, Any, Tuple, Optional

# Configuration
APP_ID = "picdj"
APP_NAME = "PicDJ"
DEFAULT_AUTH_URL = "https://louisconumerique.ca/auth/authorize"
AUTH_GATEWAY_URL = os.environ.get("LOUISCO_AUTH_URL", DEFAULT_AUTH_URL)
OFFLINE_GRACE_DAYS = 30

# Sel d'intégrité (identique au standard LouisCo Numérique / StockLoc)
_INTEGRITY_SALT = "louisco_sec_hash_v1_integrity_check"


def _get_license_file_path() -> Path:
    """Retourne l'emplacement sécurisé du fichier license.json dans LocalAppData."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data) / "PicDJ"
    else:
        base = Path.home() / ".picdj"
    base.mkdir(parents=True, exist_ok=True)
    return base / "license.json"


def get_machine_fingerprint() -> str:
    """
    Génère une empreinte matérielle unique et anonymisée de la machine.
    Empêche la copie brute du fichier license.json d'un ordinateur à un autre.
    """
    try:
        node_id = str(uuid.getnode())
        system_info = f"{platform.system()}-{platform.machine()}-{node_id}"
        return hashlib.sha256(system_info.encode("utf-8")).hexdigest()[:32]
    except Exception:
        return "generic-machine-id"


def _compute_checksum(data: Dict[str, Any], machine_id: str) -> str:
    """Calcule la signature d'intégrité anti-falsification."""
    raw = f"{data.get('email')}|{data.get('user_id')}|{data.get('tier')}|{data.get('expires_at')}|{machine_id}|{_INTEGRITY_SALT}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_license_status() -> Dict[str, Any]:
    """
    Vérifie l'état actuel de la licence locale.
    Retourne is_licensed=True si la licence est valide et non expirée (< 30 jours).
    """
    license_file = _get_license_file_path()

    # Si le fichier n'existe pas dans LocalAppData, vérifie le dossier local de dev
    if not license_file.exists():
        dev_file = Path(__file__).resolve().parent / "license.json"
        if dev_file.exists():
            license_file = dev_file
        else:
            return {
                "is_licensed": False,
                "status": "missing",
                "message": "Aucune licence trouvée. Authentification requise.",
                "days_remaining": 0,
            }

    try:
        with open(license_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        machine_id = get_machine_fingerprint()
        expected_checksum = _compute_checksum(data, machine_id)

        # 1. Vérification d'intégrité anti-falsification
        if data.get("checksum") != expected_checksum:
            return {
                "is_licensed": False,
                "status": "tampered",
                "message": "Fichier de licence invalide ou corrompu. Reconnexion requise.",
                "days_remaining": 0,
            }

        # 2. Vérification de la date d'expiration
        expires_at_str = data.get("expires_at")
        if not expires_at_str:
            return {
                "is_licensed": False,
                "status": "expired",
                "message": "Date d'expiration absente.",
                "days_remaining": 0,
            }

        expires_at = datetime.fromisoformat(expires_at_str)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        now = datetime.now(timezone.utc)
        remaining = (expires_at - now).total_seconds()
        days_remaining = max(0, int(remaining // 86400))

        if remaining <= 0:
            return {
                "is_licensed": False,
                "status": "expired",
                "message": "Session de 30 jours expirée. Reconnexion requise.",
                "days_remaining": 0,
            }

        return {
            "is_licensed": True,
            "status": "active",
            "message": "Licence active et valide.",
            "user": {
                "id": data.get("user_id"),
                "email": data.get("email"),
                "name": data.get("name", "Membre"),
                "tier": data.get("tier", "beta_member"),
            },
            "expires_at": expires_at_str,
            "days_remaining": days_remaining,
        }

    except Exception as e:
        return {
            "is_licensed": False,
            "status": "error",
            "message": f"Erreur de lecture de la licence : {e}",
            "days_remaining": 0,
        }


def save_license(
    user_id: str,
    email: str,
    name: str,
    tier: str = "beta_member",
    token: str = "",
    days_valid: int = OFFLINE_GRACE_DAYS,
) -> Dict[str, Any]:
    """Sauvegarde la licence locale avec signature d'intégrité et empreinte machine."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=days_valid)
    machine_id = get_machine_fingerprint()

    payload = {
        "user_id": str(user_id or uuid.uuid4()),
        "email": str(email or "").strip().lower(),
        "name": str(name or email.split("@")[0] if email else "Membre").capitalize(),
        "tier": str(tier or "beta_member"),
        "token": str(token or ""),
        "issued_at": now.isoformat(),
        "last_verified_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "app_id": APP_ID,
        "machine_id": machine_id,
    }

    payload["checksum"] = _compute_checksum(payload, machine_id)

    license_file = _get_license_file_path()
    with open(license_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    return payload


class _AuthCallbackHandler(BaseHTTPRequestHandler):
    """Serveur HTTP éphémère pour capter le retour d'autorisation de louisconumerique.ca."""

    def log_message(self, format, *args):
        # Désactiver les logs HTTP dans la console pour la propreté
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ["/callback", "/api/license/callback", "/"]:
            query_params = parse_qs(parsed.query)

            token = query_params.get("token", [""])[0]
            email = query_params.get("email", [""])[0]
            name = query_params.get("name", [""])[0]
            tier = query_params.get("tier", ["beta_member"])[0]
            user_id = query_params.get("user_id", [""])[0]

            if token or email:
                # Enregistrement réussi
                self.server.auth_data = {
                    "token": token,
                    "email": email,
                    "name": name,
                    "tier": tier,
                    "user_id": user_id,
                }

                # Page HTML de succès renvoyée au navigateur
                html = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <title>PicDJ — Licence Déverrouillée</title>
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: #0b0f19;
      color: #f8fafc;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      margin: 0;
    }
    .card {
      background: rgba(18, 24, 38, 0.95);
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 16px;
      padding: 2.5rem;
      text-align: center;
      max-width: 440px;
      box-shadow: 0 20px 40px rgba(0,0,0,0.5);
    }
    .icon { font-size: 3rem; margin-bottom: 1rem; }
    h1 { font-size: 1.5rem; color: #38bdf8; margin: 0 0 0.5rem 0; }
    p { color: #94a3b8; font-size: 0.95rem; line-height: 1.5; }
    .badge {
      display: inline-block;
      background: rgba(56, 189, 248, 0.15);
      color: #38bdf8;
      padding: 4px 12px;
      border-radius: 999px;
      font-size: 0.8rem;
      margin-top: 1rem;
    }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">✨</div>
    <h1>PicDJ Déverrouillé !</h1>
    <p>Votre licence a été validée avec succès avec votre compte LouisCo Numérique.</p>
    <p><strong>Vous pouvez fermer cet onglet</strong> et retourner dans l'application.</p>
    <div class="badge">Validé pour 30 jours</div>
  </div>
</body>
</html>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))

                # Déclenche l'arrêt du serveur
                if hasattr(self.server, "auth_event"):
                    self.server.auth_event.set()
            else:
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h1>Erreur : parametres manquants.</h1>")
        else:
            self.send_response(404)
            self.end_headers()


def start_browser_auth(timeout_seconds: int = 180) -> bool:
    """
    Démarre un serveur HTTP local temporaire et ouvre la passerelle d'autorisation web.
    Attend que l'utilisateur valide sa licence sur le site puis enregistre le fichier local.
    """
    try:
        server = HTTPServer(("127.0.0.1", 0), _AuthCallbackHandler)
        port = server.server_address[1]
        server.auth_data = None
        server.auth_event = threading.Event()

        callback_url = f"http://localhost:{port}/callback"
        auth_url = f"{AUTH_GATEWAY_URL}?app={APP_ID}&callback={callback_url}"

        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        # Ouvrir le navigateur par défaut
        webbrowser.open(auth_url)

        # Attendre la réponse ou le timeout
        got_response = server.auth_event.wait(timeout=timeout_seconds)

        server.shutdown()
        server.server_close()

        if got_response and server.auth_data:
            data = server.auth_data
            save_license(
                user_id=data.get("user_id", ""),
                email=data.get("email", ""),
                name=data.get("name", ""),
                tier=data.get("tier", "beta_member"),
                token=data.get("token", ""),
                days_valid=OFFLINE_GRACE_DAYS,
            )
            return True

        return False
    except Exception as e:
        print(f"[PicDJ License] Erreur lors de l'authentification web : {e}")
        return False


def verify_license_or_login() -> bool:
    """
    Point d'entrée principal appelé au démarrage de PicDJ.
    1. Si la licence est valide (< 30 jours) : retourne True immédiatement (< 1 ms).
    2. Si invalide, expirée ou falsifiée : ouvre le navigateur pour réactiver/réparer la licence.
    """
    status = get_license_status()

    # Cas 1 : Licence active et valide (99% du temps) -> lancement transparent
    if status.get("is_licensed") is True:
        return True

    # Cas 2 : Licence absente, expirée ou corrompue -> auto-réparation via navigateur
    print(f"[PicDJ] Licence requise ({status.get('status')}). Ouverture du navigateur...")
    success = start_browser_auth()
    return success


if __name__ == "__main__":
    print("--- Test du module de licence PicDJ ---")
    st = get_license_status()
    print(f"Statut actuel : {st}")
