import datetime
import json
import os
from typing import Any, Dict, Optional, Tuple


class AlanBackupManager:
    """
    Full JSON Backup & Restore manager for Alan-RIP-Dpi Desktop.
    Exports and atomically restores: profiles, subscriptions, all engine/NetOps/DNS/Routing
    settings (including Strict Method Lock), verified outputs, carrier memory, and custom DoH list.
    """

    SCHEMA_VERSION = 2

    def __init__(self, configs_dir: str):
        self.configs_dir = configs_dir

    def build_backup_payload(
        self,
        app_version: str,
        profiles: list,
        subscriptions: list,
        settings: dict,
        verified_outputs: Optional[list] = None,
        carrier_memory: Optional[dict] = None,
        custom_doh: Optional[list] = None,
    ) -> Dict[str, Any]:
        return {
            "product": "Alan-RIP-Dpi-Windows",
            "schema_version": self.SCHEMA_VERSION,
            "app_version": str(app_version or "1.7.0"),
            "exported_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "profiles": list(profiles or []),
            "subscriptions": list(subscriptions or []),
            "settings": dict(settings or {}),
            "verified_outputs": list(verified_outputs or []),
            "carrier_memory": dict(carrier_memory or {}),
            "custom_doh": list(custom_doh or []),
        }

    def export_to_file(self, file_path: str, payload: Dict[str, Any]) -> str:
        target = os.path.abspath(file_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, target)
        return target

    @staticmethod
    def parse_backup(raw_json_or_path: str) -> Tuple[bool, Dict[str, Any], str]:
        src = str(raw_json_or_path or "").strip()
        if not src:
            return False, {}, "Empty backup input."
        try:
            if os.path.isfile(src):
                with open(src, "r", encoding="utf-8-sig") as fh:
                    obj = json.load(fh)
            else:
                obj = json.loads(src)
        except Exception as exc:
            return False, {}, f"Invalid JSON backup: {exc}"

        if not isinstance(obj, dict):
            return False, {}, "Backup root must be a JSON object."

        valid_keys = {"profiles", "subscriptions", "settings", "carrier_memory", "custom_doh", "verified_outputs"}
        if not (set(obj.keys()) & valid_keys):
            return False, {}, "JSON does not look like an Alan-RIP-Dpi backup."

        return True, obj, "OK"
