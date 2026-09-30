"""
test_license.py - Script de test automatisé des règles de sécurité et de résilience pour PicDJ.
"""

import os
import sys
import json
import time
from pathlib import Path

from license_checker import (
    get_license_status,
    save_license,
    get_machine_fingerprint,
    _compute_checksum,
    _get_license_file_path,
)

def run_tests():
    print("=== DÉBUT DES TESTS DE SÉCURITÉ & DE LICENCE PICDJ ===\n")
    license_file = _get_license_file_path()
    backup_file = license_file.with_suffix(".json.bak")

    # 1. Sauvegarde d'un éventuel fichier existant
    if license_file.exists():
        license_file.rename(backup_file)

    try:
        # TEST 1 : Fichier manquant
        print("[TEST 1] Vérification quand aucun fichier n'existe...")
        st = get_license_status()
        assert st["is_licensed"] is False, "Le statut devrait être non licencié"
        assert st["status"] == "missing"
        print("  -> SUCCÈS : Détection correcte de l'absence de licence.\n")

        # TEST 2 : Création d'une licence valide (30 jours)
        print("[TEST 2] Création d'une licence valide pour l'utilisateur...")
        saved = save_license(
            user_id="208a1174-d2da-4368-b2f0-b23daf6d58b5",
            email="test@louisconumerique.ca",
            name="Lewis",
            tier="beta_member",
            token="mock_supabase_token",
            days_valid=30
        )
        st = get_license_status()
        assert st["is_licensed"] is True, "La licence devrait être active"
        assert st["status"] == "active"
        assert st["days_remaining"] == 29 or st["days_remaining"] == 30
        print(f"  -> SUCCÈS : Licence active ({st['days_remaining']} jours restants) pour {st['user']['name']}.\n")

        # TEST 3 : Tentative de falsification manuelle (Anti-tampering)
        print("[TEST 3] Tentative de falsification (modification de la date dans le fichier)...")
        with open(license_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        # L'attaquant essaie de mettre l'expiration en 2099 sans recalculer la signature
        data["expires_at"] = "2099-01-01T00:00:00+00:00"
        with open(license_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        st = get_license_status()
        assert st["is_licensed"] is False, "La licence falsifiée DOIT être rejetée"
        assert st["status"] == "tampered", "Le statut doit être 'tampered'"
        print("  -> SUCCÈS : Tentative de modification détectée et bloquée (statut: tampered) !\n")

        # TEST 4 : Auto-réparation / Réactivation
        print("[TEST 4] Test de régénération / auto-réparation...")
        save_license(
            user_id="208a1174-d2da-4368-b2f0-b23daf6d58b5",
            email="test@louisconumerique.ca",
            name="Lewis",
            tier="beta_member",
            token="mock_supabase_token",
            days_valid=30
        )
        st = get_license_status()
        assert st["is_licensed"] is True
        assert st["status"] == "active"
        print("  -> SUCCÈS : Licence réparée et active pour 30 jours.\n")

        # TEST 5 : Empreinte machine
        print("[TEST 5] Empreinte matérielle unique...")
        machine_id = get_machine_fingerprint()
        assert len(machine_id) == 32
        print(f"  -> SUCCÈS : Empreinte machine générée = {machine_id}\n")

        # TEST 6 : Période de grâce active (expirée de 2 jours mais authentique)
        print("[TEST 6] Protection compte actif : Période de grâce (licence expirée de 2 jours)...")
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        expired_date = (now - timedelta(days=2)).isoformat()
        with open(license_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["expires_at"] = expired_date
        data["checksum"] = _compute_checksum(data, machine_id)
        with open(license_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        st = get_license_status()
        assert st["is_licensed"] is True, "Le compte actif sous période de grâce doit être autorisé"
        assert st["status"] == "grace_period"
        assert st["grace_remaining_days"] >= 11
        print(f"  -> SUCCÈS : Période de grâce reconnue ({st['grace_remaining_days']} jours restants) !\n")

        # TEST 7 : Expiration complète au-delà de la période de grâce (20 jours)
        print("[TEST 7] Expiration complète au-delà de la période de grâce (20 jours)...")
        expired_far = (now - timedelta(days=20)).isoformat()
        data["expires_at"] = expired_far
        data["checksum"] = _compute_checksum(data, machine_id)
        with open(license_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        st = get_license_status()
        assert st["is_licensed"] is False, "Au-delà de la grâce, la licence doit être refusée"
        assert st["status"] == "expired"
        print("  -> SUCCÈS : Expiration totale correctement détectée et bloquée.\n")

        # TEST 8 : Changement de compte utilisateur (User A -> User B)
        print("[TEST 8] Changement de compte utilisateur (nouvel utilisateur ou compte modifié)...")
        saved_new = save_license(
            user_id="user-switch-999",
            email="nouveau.membre@louisconumerique.ca",
            name="NouveauMembre",
            tier="premium",
            token="token-nouveau-compte",
            refresh_token="ref-nouveau-compte",
            days_valid=30
        )
        st = get_license_status()
        assert st["is_licensed"] is True
        assert st["user"]["email"] == "nouveau.membre@louisconumerique.ca"
        assert st["user"]["tier"] == "premium"
        assert st["days_remaining"] >= 29
        print(f"  -> SUCCÈS : Changement de compte validé pour {st['user']['email']} (Tier: {st['user']['tier']}).\n")

        # TEST 9 : Application d'un code d'activation (Secours sans navigateur)
        print("[TEST 9] Activation par code d'activation copié du site web...")
        from license_checker import apply_activation_code
        import base64
        from urllib.parse import quote
        raw_code = quote(json.dumps({
            "token": "tok_code_secours",
            "refresh_token": "ref_code_secours",
            "user_id": "user-code-abc",
            "email": "abonne.site@louisco.local",
            "name": "AbonneSite",
            "tier": "beta_member",
            "app_id": "picdj"
        }))
        code_b64 = base64.b64encode(raw_code.encode("utf-8")).decode("utf-8")
        ok, msg = apply_activation_code(code_b64)
        assert ok is True, f"L'activation par code a échoué: {msg}"
        st = get_license_status()
        assert st["is_licensed"] is True
        assert st["user"]["email"] == "abonne.site@louisco.local"
        print(f"  -> SUCCÈS : Code d'activation validé ({msg}) !\n")

        print("==================================================")
        print("TOUS LES 9 TESTS DE SÉCURITÉ SONT PASSÉS AVEC SUCCÈS !")
        print("==================================================")

    finally:
        # Nettoyage
        if backup_file.exists():
            if license_file.exists():
                license_file.unlink()
            backup_file.rename(license_file)
        else:
            if license_file.exists():
                license_file.unlink()

if __name__ == "__main__":
    run_tests()
