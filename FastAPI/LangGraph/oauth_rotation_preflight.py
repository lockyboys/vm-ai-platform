"""Read-only OAuth rotation preflight; never prints credential values."""
from pathlib import Path
import json
import os
import stat

ROOT = Path("/data/vm_project")
RUNTIME = Path("/data/sps-harness-runtime/sps_oauth_clients.json")
PROVIDER = ROOT / "harness/mcp/oauth_provider.py"
TARGET_ID = "00914338-4226-46c0-80dc-5ac1b00f13d5"

def inspect():
    print("provider_exists:", PROVIDER.is_file())
    if PROVIDER.is_file():
        source = PROVIDER.read_text(encoding="utf-8")
        print("provider_contains_secret_validation:", "client_secret" in source)
        print("provider_contains_constant_time_compare:", "compare_digest" in source)
        print("provider_contains_clients_persistence:", "_save" in source or "write_text" in source)
    print("runtime_exists:", RUNTIME.is_file())
    if not RUNTIME.is_file():
        return
    s = RUNTIME.stat()
    print("runtime_permissions:", oct(stat.S_IMODE(s.st_mode)))
    print("runtime_owner_uid:", s.st_uid)
    print("runtime_readable:", os.access(RUNTIME, os.R_OK))
    print("runtime_writable:", os.access(RUNTIME, os.W_OK))
    raw = json.loads(RUNTIME.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        clients = raw
        shape = "list"
    elif isinstance(raw, dict):
        shape = "dict"
        clients = list(raw.values())
        if isinstance(raw.get("clients"), list):
            clients = raw["clients"]
            shape = "dict.clients_list"
    else:
        clients, shape = [], type(raw).__name__
    hits = [x for x in clients if isinstance(x, dict) and x.get("client_id")==TARGET_ID]
    print("client_container_shape:",shape)
    print("target_client_count:",len(hits))
    if hits:
        c=hits[0]
        print("target_has_client_secret:",bool(c.get("client_secret")))
        print("target_has_secret_hash:",any(k in c for k in ("client_secret_hash","secret_hash")))
        print("redirect_uri_count:",len(c.get("redirect_uris",[])))
    print("PREFLIGHT_READ_ONLY_COMPLETE")

if __name__ == "__main__":
    inspect()
