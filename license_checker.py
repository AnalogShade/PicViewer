"""
license_checker.py - Module autonome de gestion de licence sécurisée pour PicDJ.
Écosystème LouisCo Numérique (https://louisconumerique.ca)

Architecture de licence universelle :
1. Empreinte matérielle (get_machine_fingerprint) liant la licence au terminal.
2. Signature SHA-256 anti-falsification (_compute_checksum).
3. Cache local de 30 jours (démarrage instantané < 1 ms si valide).
4. Auto-renouvellement silencieux via Supabase refresh_token (zéro friction pour l'utilisateur actif).
5. Période de grâce de 14 jours : un membre abonné n'est jamais bloqué brutalement en cas de coupure réseau.
6. Passerelle SSO Web avec loopback 127.0.0.1, gestion CORS et Private Network Access.
7. Triple canal de secours :
   - Redirection automatique & fetch local en arrière-plan
   - Code d'activation copiable en 1 clic
   - Connexion directe par courriel/mot de passe via l'API Supabase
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
import base64
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
from typing import Dict, Any, Tuple, Optional

# Configuration de l'écosystème
APP_ID = "picdj"
APP_NAME = "PicDJ"
DEFAULT_AUTH_URL = "https://louisconumerique.ca/auth/authorize"
AUTH_GATEWAY_URL = os.environ.get("LOUISCO_AUTH_URL", DEFAULT_AUTH_URL)
OFFLINE_GRACE_DAYS = 30
GRACE_PERIOD_TOLERANCE_DAYS = 14

# ==============================================================================
# BASCULE DU SYSTÈME DE LICENCE
# Mettre à True pour désactiver entièrement la vérification de licence (mode gratuit).
# Mettre à False pour réactiver le système de licence standard.
# ==============================================================================
DISABLE_LICENSE_CHECK = True

# Configuration Supabase de LouisCo Numérique
SUPABASE_URL = "https://xvbmbnlxbioymuvqcgoi.supabase.co"
SUPABASE_ANON_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Inh2Ym1ibmx4YmlveW11dnFjZ29pIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODcyNDg3NzEsImV4cCI6MjEwMjgyNDc3MX0.582OWk7bIAQ30SBK5I4cP99gw5xD-o7DJPsEW7b8S4A"

# Sel d'intégrité (standard LouisCo Numérique)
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
    Retourne is_licensed=True si la licence est valide et non expirée (< 30 jours),
    ou si elle est dans la période de grâce de 14 jours pour un compte légitime.
    """
    if DISABLE_LICENSE_CHECK:
        return {
            "is_licensed": True,
            "status": "active",
            "message": "Système de licence désactivé (PicDJ en accès libre et gratuit).",
            "user": {
                "id": "free-mode",
                "email": "gratuit@louisconumerique.ca",
                "name": "Utilisateur PicDJ (Gratuit)",
                "tier": "free_unlimited",
            },
            "expires_at": "2099-12-31T23:59:59Z",
            "days_remaining": 99999,
        }

    license_file = _get_license_file_path()

    if not license_file.exists():
        dev_file = Path(__file__).resolve().parent / "license.json"
        if dev_file.exists():
            license_file = dev_file
        else:
            return {
                "is_licensed": False,
                "status": "missing",
                "message": "Aucune licence trouvée. Authentification membre requise.",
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
                "message": "Fichier de licence invalide ou modifié. Reconnexion requise.",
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

        # 3. Gestion de l'expiration et de la période de grâce de protection
        if remaining <= 0:
            days_expired = int(abs(remaining) // 86400)
            if days_expired <= GRACE_PERIOD_TOLERANCE_DAYS:
                return {
                    "is_licensed": True,
                    "status": "grace_period",
                    "message": f"Session expirée depuis {days_expired} jour(s). Période de grâce active.",
                    "user": {
                        "id": data.get("user_id"),
                        "email": data.get("email"),
                        "name": data.get("name", "Membre"),
                        "tier": data.get("tier", "beta_member"),
                    },
                    "expires_at": expires_at_str,
                    "days_remaining": 0,
                    "days_expired": days_expired,
                    "grace_remaining_days": max(0, GRACE_PERIOD_TOLERANCE_DAYS - days_expired),
                }

            return {
                "is_licensed": False,
                "status": "expired",
                "message": "Session de 30 jours expirée. Reconnexion requise.",
                "days_remaining": 0,
                "days_expired": days_expired,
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
    refresh_token: str = "",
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
        "refresh_token": str(refresh_token or ""),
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


def silent_refresh_license() -> bool:
    """
    Tente de renouveler silencieusement la licence locale via le refresh_token Supabase.
    Si le compte est toujours actif sur le site, la licence est prolongée de 30 jours sans popup.
    """
    if DISABLE_LICENSE_CHECK:
        return True

    license_file = _get_license_file_path()
    if not license_file.exists():
        return False

    try:
        with open(license_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        refresh_token = data.get("refresh_token")
        if not refresh_token:
            return False

        url = f"{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token"
        payload = json.dumps({"refresh_token": refresh_token}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"apikey": SUPABASE_ANON_KEY, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                res_data = json.loads(resp.read().decode("utf-8"))
                user = res_data.get("user", {})
                new_token = res_data.get("access_token", "")
                new_refresh_token = res_data.get("refresh_token", refresh_token)
                user_id = user.get("id") or data.get("user_id")
                user_email = user.get("email") or data.get("email")
                meta = user.get("user_metadata", {})
                display_name = meta.get("full_name") or meta.get("username") or data.get("name") or user_email.split("@")[0]
                role = meta.get("role", "user")
                tier = "admin" if role == "admin" else ("premium" if meta.get("is_pro") else "beta_member")

                save_license(
                    user_id=user_id,
                    email=user_email,
                    name=display_name,
                    tier=tier,
                    token=new_token,
                    refresh_token=new_refresh_token,
                    days_valid=OFFLINE_GRACE_DAYS,
                )
                print(f"[PicDJ License] Auto-renouvellement transparent réussi pour {user_email}.")
                return True
    except Exception:
        pass

    return False


def apply_activation_code(code_str: str) -> Tuple[bool, str]:
    """Valide et applique un code d'activation copié depuis le site web."""
    try:
        cleaned = code_str.strip()
        decoded_json = unquote(base64.b64decode(cleaned.encode("utf-8")).decode("utf-8"))
        payload = json.loads(decoded_json)

        token = payload.get("token", "")
        refresh_token = payload.get("refresh_token", "")
        user_id = payload.get("user_id", "")
        email = payload.get("email", "")
        name = payload.get("name", "Membre")
        tier = payload.get("tier", "beta_member")

        if not email and not token:
            return False, "Code d'activation invalide ou incomplet."

        save_license(
            user_id=user_id,
            email=email,
            name=name,
            tier=tier,
            token=token,
            refresh_token=refresh_token,
            days_valid=OFFLINE_GRACE_DAYS,
        )
        return True, f"Licence activée avec succès pour {name} ({email}) !"
    except Exception as e:
        return False, f"Format du code non reconnu : {e}"


class _AuthCallbackHandler(BaseHTTPRequestHandler):
    """Serveur HTTP éphémère pour capter le retour d'autorisation de louisconumerique.ca."""

    def log_message(self, format, *args):
        pass

    def do_OPTIONS(self):
        """Gérer le preflight CORS et Private Network Access des navigateurs modernes."""
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ["/callback", "/api/license/callback", "/"]:
            query_params = parse_qs(parsed.query)

            token = query_params.get("token", [""])[0]
            refresh_token = query_params.get("refresh_token", [""])[0]
            email = query_params.get("email", [""])[0]
            name = query_params.get("name", [""])[0]
            tier = query_params.get("tier", ["beta_member"])[0]
            user_id = query_params.get("user_id", [""])[0]

            if token or email:
                self.server.auth_data = {
                    "token": token,
                    "refresh_token": refresh_token,
                    "email": email,
                    "name": name,
                    "tier": tier,
                    "user_id": user_id,
                }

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
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))

                if hasattr(self.server, "auth_event"):
                    self.server.auth_event.set()
            else:
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b"<h1>Erreur : parametres manquants.</h1>")
        else:
            self.send_response(404)
            self.end_headers()


def start_browser_auth(timeout_seconds: int = 35) -> bool:
    """
    Démarre un serveur HTTP local temporaire et ouvre la passerelle d'autorisation web.
    Utilise explicitement 127.0.0.1 (IPv4) pour éviter tout conflit de résolution IPv6 (::1).
    """
    if DISABLE_LICENSE_CHECK:
        return True

    try:
        server = HTTPServer(("127.0.0.1", 0), _AuthCallbackHandler)
        port = server.server_address[1]
        server.auth_data = None
        server.auth_event = threading.Event()

        callback_url = f"http://127.0.0.1:{port}/callback"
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
                refresh_token=data.get("refresh_token", ""),
                days_valid=OFFLINE_GRACE_DAYS,
            )
            return True

        return False
    except Exception as e:
        print(f"[PicDJ License] Erreur lors de l'authentification web : {e}")
        return False


def direct_supabase_login(email: str, password: str) -> Tuple[bool, str]:
    """
    Authentification directe via l'API REST de Supabase LouisCo Numérique.
    Fonctionne sans navigateur, idéal en cas de restriction réseau ou bloqueur.
    """
    clean_email = (email or "").strip().lower()
    clean_password = password or ""

    if not clean_email or not clean_password:
        return False, "Veuillez saisir votre courriel et votre mot de passe."

    url = f"{SUPABASE_URL}/auth/v1/token?grant_type=password"
    payload = json.dumps({"email": clean_email, "password": clean_password}).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"apikey": SUPABASE_ANON_KEY, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            user = data.get("user", {})
            token = data.get("access_token", "")
            refresh_token = data.get("refresh_token", "")
            user_id = user.get("id", "")
            user_email = user.get("email", clean_email)
            meta = user.get("user_metadata", {})
            display_name = meta.get("full_name") or meta.get("username") or user_email.split("@")[0]
            role = meta.get("role", "user")
            tier = "admin" if role == "admin" else ("premium" if meta.get("is_pro") else "beta_member")

            save_license(
                user_id=user_id,
                email=user_email,
                name=display_name,
                tier=tier,
                token=token,
                refresh_token=refresh_token,
                days_valid=OFFLINE_GRACE_DAYS,
            )
            return True, f"Connexion réussie ! Bienvenue {display_name}."
    except urllib.error.HTTPError as e:
        try:
            err_json = json.loads(e.read().decode("utf-8"))
            msg = err_json.get("msg") or err_json.get("error_description") or "Courriel ou mot de passe incorrect."
            return False, msg
        except Exception:
            return False, f"Erreur d'authentification ({e.code})."
    except Exception as e:
        return False, f"Impossible de contacter le serveur : {e}"


def show_login_fallback_dialog(status: Dict[str, Any]) -> bool:
    """
    Affiche une interface Tkinter complète offrant :
    1. Connexion automatique via le navigateur
    2. Connexion directe par courriel et mot de passe
    3. Collage de code d'activation
    4. Période de grâce si disponible
    """
    if DISABLE_LICENSE_CHECK:
        try:
            from tkinter import messagebox
            messagebox.showinfo(
                "Compte & Licence PicDJ",
                "Le système de licence est actuellement désactivé.\nPicDJ fonctionne en accès libre et gratuit.",
            )
        except Exception:
            pass
        return True

    try:
        import tkinter as tk
        from tkinter import ttk, messagebox

        root = tk.Tk()
        root.title("PicDJ — Activation de Licence")
        root.geometry("480x560")
        root.resizable(False, False)
        root.configure(bg="#0b0f19")

        root.update_idletasks()
        w = 480
        h = 560
        x = (root.winfo_screenwidth() // 2) - (w // 2)
        y = (root.winfo_screenheight() // 2) - (h // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")

        success_flag = [False]

        # En-tête
        header_frame = tk.Frame(root, bg="#0b0f19", pady=12)
        header_frame.pack(fill=tk.X)

        icon_lbl = tk.Label(header_frame, text="🎵", font=("Segoe UI", 26), bg="#0b0f19", fg="#38bdf8")
        icon_lbl.pack()

        title_lbl = tk.Label(
            header_frame,
            text="Activation PicDJ — LouisCo Numérique",
            font=("Segoe UI", 13, "bold"),
            bg="#0b0f19",
            fg="#f8fafc",
        )
        title_lbl.pack(pady=(2, 2))

        sub_msg = status.get("message", "Connectez-vous avec votre compte membre pour déverrouiller PicDJ.")
        status_lbl = tk.Label(
            header_frame,
            text=sub_msg,
            font=("Segoe UI", 9),
            bg="#0b0f19",
            fg="#94a3b8",
            wraplength=440,
        )
        status_lbl.pack()

        # Conteneur principal
        content_frame = tk.Frame(root, bg="#121826", padx=20, pady=12, relief=tk.FLAT)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 10))

        # OPTION 1 : BOUTON NAVIGATEUR
        btn_nav = tk.Button(
            content_frame,
            text="🌐 Connexion via le navigateur (Recommandé)",
            font=("Segoe UI", 10, "bold"),
            bg="#0284c7",
            fg="#ffffff",
            activebackground="#0369a1",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            cursor="hand2",
            pady=8,
            command=lambda: _on_browser_click(),
        )
        btn_nav.pack(fill=tk.X, pady=(0, 8))

        nav_status = tk.Label(content_frame, text="", font=("Segoe UI", 8), bg="#121826", fg="#38bdf8")
        nav_status.pack()

        # Séparateur 1
        tk.Label(content_frame, text="— OU CONNEXION DIRECTE PAR MOT DE PASSE —", font=("Segoe UI", 8, "bold"), bg="#121826", fg="#64748b").pack(pady=4)

        # Formulaire direct
        tk.Label(content_frame, text="Courriel membre :", font=("Segoe UI", 8), bg="#121826", fg="#cbd5e1", anchor="w").pack(fill=tk.X)
        user_email_default = status.get("user", {}).get("email", "")
        email_entry = tk.Entry(content_frame, font=("Segoe UI", 9), bg="#1e293b", fg="#f8fafc", insertbackground="#f8fafc", relief=tk.FLAT)
        email_entry.pack(fill=tk.X, pady=(1, 6), ipady=2)
        if user_email_default:
            email_entry.insert(0, user_email_default)

        tk.Label(content_frame, text="Mot de passe :", font=("Segoe UI", 8), bg="#121826", fg="#cbd5e1", anchor="w").pack(fill=tk.X)
        pass_entry = tk.Entry(content_frame, font=("Segoe UI", 9), show="•", bg="#1e293b", fg="#f8fafc", insertbackground="#f8fafc", relief=tk.FLAT)
        pass_entry.pack(fill=tk.X, pady=(1, 6), ipady=2)

        direct_msg = tk.Label(content_frame, text="", font=("Segoe UI", 8), bg="#121826", fg="#ef4444", wraplength=420)
        direct_msg.pack()

        def _on_login_click():
            em = email_entry.get()
            pw = pass_entry.get()
            btn_login.config(state=tk.DISABLED, text="Connexion en cours...")
            root.update()

            ok, msg = direct_supabase_login(em, pw)
            if ok:
                success_flag[0] = True
                root.destroy()
            else:
                btn_login.config(state=tk.NORMAL, text="✓ Déverrouiller directement")
                direct_msg.config(text=msg, fg="#ef4444")

        btn_login = tk.Button(
            content_frame,
            text="✓ Déverrouiller directement",
            font=("Segoe UI", 9, "bold"),
            bg="#10b981",
            fg="#ffffff",
            activebackground="#059669",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            cursor="hand2",
            pady=5,
            command=_on_login_click,
        )
        btn_login.pack(fill=tk.X, pady=(2, 8))

        # Séparateur 2 : Code d'activation
        tk.Label(content_frame, text="— OU CODE D'ACTIVATION DU SITE —", font=("Segoe UI", 8, "bold"), bg="#121826", fg="#64748b").pack(pady=2)

        code_entry = tk.Entry(content_frame, font=("Segoe UI", 8), bg="#1e293b", fg="#94a3b8", insertbackground="#f8fafc", relief=tk.FLAT)
        code_entry.pack(fill=tk.X, pady=(1, 4), ipady=2)

        def _on_code_click():
            cd = code_entry.get()
            ok, msg = apply_activation_code(cd)
            if ok:
                success_flag[0] = True
                root.destroy()
            else:
                direct_msg.config(text=msg, fg="#ef4444")

        btn_code = tk.Button(
            content_frame,
            text="Appliquer le code d'activation",
            font=("Segoe UI", 8),
            bg="#334155",
            fg="#f8fafc",
            relief=tk.FLAT,
            cursor="hand2",
            command=_on_code_click,
        )
        btn_code.pack(fill=tk.X, pady=(0, 2))

        # Option Période de grâce
        is_grace = status.get("status") == "grace_period"
        if is_grace:
            grace_days = status.get("grace_remaining_days", 0)
            btn_grace = tk.Button(
                root,
                text=f"⚡ Continuer avec la période de grâce ({grace_days} j restants)",
                font=("Segoe UI", 9, "bold"),
                bg="#0284c7",
                fg="#f8fafc",
                relief=tk.FLAT,
                cursor="hand2",
                command=lambda: _on_grace_click(),
            )
            btn_grace.pack(fill=tk.X, padx=20, pady=(0, 10))

        def _on_grace_click():
            success_flag[0] = True
            root.destroy()

        def _on_browser_click():
            btn_nav.config(state=tk.DISABLED, text="En attente de validation sur le site...")
            nav_status.config(text="Onglet ouvert sur louisconumerique.ca. Connectez-vous sur le site.")
            root.update()

            def _auth_worker():
                res = start_browser_auth(timeout_seconds=60)
                if res:
                    success_flag[0] = True
                    root.after(0, root.destroy)
                else:
                    root.after(0, lambda: [
                        btn_nav.config(state=tk.NORMAL, text="🌐 Réessayer via le navigateur"),
                        nav_status.config(text="Délai dépassé. Vous pouvez aussi vous connecter directement ci-dessous.")
                    ])

            t = threading.Thread(target=_auth_worker, daemon=True)
            t.start()

        def _on_cancel():
            root.destroy()

        root.protocol("WM_DELETE_WINDOW", _on_cancel)
        root.mainloop()

        return success_flag[0]
    except Exception as e:
        print(f"[PicDJ License] Erreur dialogue secours : {e}")
        return False


def verify_license_or_login() -> bool:
    """
    Point d'entrée principal appelé au démarrage de PicDJ.
    1. Si licence active (< 30 jours) :
       - Si proche de l'expiration (< 5 jours) : tente un rafraîchissement silencieux en arrière-plan.
       - Retourne True immédiatement (< 1 ms).
    2. Si expirée ou en période de grâce :
       - Tente d'abord un auto-renouvellement silencieux via le refresh_token Supabase.
       - Si le compte est actif sur le site, licence renouvelée pour 30 jours instantanément.
    3. Si le renouvellement silencieux n'aboutit pas (ex: compte modifié, coupure réseau) :
       - Période de grâce de 14 jours active : autorise le lancement sans bloquer le membre.
       - Sinon, affiche le portail d'activation multi-canal.
    """
    if DISABLE_LICENSE_CHECK:
        return True

    status = get_license_status()

    # Cas 1 : Licence active et valide (99% du temps)
    if status.get("status") == "active":
        # Prolongation préventive en arrière-plan si moins de 5 jours restants
        if status.get("days_remaining", 30) <= 5:
            threading.Thread(target=silent_refresh_license, daemon=True).start()
        return True

    # Cas 2 : Tentative d'auto-renouvellement silencieux en tâche de fond (0.2s)
    if status.get("status") in ("expired", "grace_period"):
        renewed = silent_refresh_license()
        if renewed:
            return True

    # Cas 3 : Période de grâce de 14 jours pour compte membre déjà enregistré sur ce PC
    if status.get("status") == "grace_period":
        grace_days = status.get("grace_remaining_days", 0)
        print(f"[PicDJ] Période de grâce active : lancement autorisé ({grace_days} jours restants).")
        # Tentative non bloquante de renouvellement par navigateur en arrière-plan
        threading.Thread(target=lambda: start_browser_auth(timeout_seconds=20), daemon=True).start()
        return True

    # Cas 4 : Première activation ou expiration complète (> 14 jours)
    # Lancement du portail complet d'activation
    return show_login_fallback_dialog(status)


if __name__ == "__main__":
    print("--- Test du module de licence PicDJ ---")
    st = get_license_status()
    print(f"Statut actuel : {st}")
