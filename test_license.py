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

        print("==================================================")
        print("TOUS LES TESTS DE SÉCURITÉ SONT PASSÉS AVEC SUCCÈS !")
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
