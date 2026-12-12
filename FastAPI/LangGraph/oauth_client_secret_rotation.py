"""Safely rotate a single OAuth client credential after verified private backup.

The new secret is never emitted to stdout or Git; retrieve it locally on server.
Usage: python oauth_client_secret_rotation.py prepare|apply|verify
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import tempfile
from datetime import datetime, timezone
import fcntl

REGISTRY = Path("/data/sps-harness-runtime/sps_oauth_clients.json")
TARGET = "00914338-4226-46c0-80dc-5ac1b00f13d5"
BACKUP = REGISTRY.with_suffix(".json.pre_rotate.bak")
PENDING = REGISTRY.with_suffix(".json.next_secret.private")
STATE = REGISTRY.with_suffix(".json.rotate_state.private")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def private_write(path, data):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise

def load(data):
    doc = json.loads(data)
    if not isinstance(doc, list):
        raise ValueError("OAuth registry must be a JSON list")
    matches = [c for c in doc if isinstance(c, dict) and c.get("client_id") == TARGET]
    if len(matches) != 1 or not isinstance(matches[0].get("client_secret"), str) or not matches[0]["client_secret"]:
        raise ValueError("Expected exactly one client with an existing secret")
    return doc, matches[0]

def prepare():
    if not REGISTRY.is_file() or stat.S_IMODE(REGISTRY.stat().st_mode) != 0o600:
        raise RuntimeError("Registry missing or not chmod 0600")
    if any(x.exists() for x in (BACKUP, PENDING, STATE)):
        raise RuntimeError("Rotation artifacts already exist; abort to preserve previous work")
    source = REGISTRY.read_bytes()
    doc, client = load(source)
    fresh = secrets.token_urlsafe(48)
    if secrets.compare_digest(fresh, client["client_secret"]):
        raise RuntimeError("New credential must differ")
    prospective = copy.deepcopy(doc)
    matches = [c for c in prospective if isinstance(c, dict) and c.get("client_id") == TARGET]
    matches[0]["client_secret"] = fresh
    if len(prospective) != len(doc) or [dict(c, client_secret="REDACTED") if isinstance(c,dict) and "client_secret" in c else c for c in prospective] != [dict(c, client_secret="REDACTED") if isinstance(c,dict) and "client_secret" in c else c for c in doc]:
        raise AssertionError("Unexpected changes outside target secret")
    json.dumps(prospective, ensure_ascii=False).encode("utf-8")
    private_write(BACKUP, source)
    if digest(BACKUP.read_bytes()) != digest(source):
        raise AssertionError("Backup failed SHA256 verification")
    private_write(PENDING, (fresh + "\n").encode("utf-8"))
    private_write(STATE, json.dumps({"original_sha256":digest(source),"backup_sha256":digest(BACKUP.read_bytes()),"prepared_at":datetime.now(timezone.utc).isoformat()}).encode("utf-8"))
    print("PREPARE_OK backup_sha256:",digest(source))
    print("BACKUP_PATH:", BACKUP)
    print("NEW_SECRET_PATH_PRIVATE:",PENDING)
    print("DRYRUN_OK target_only_change: true; original_registry_unchanged:", digest(REGISTRY.read_bytes()) == digest(source))

def apply():
    if not all(x.is_file() for x in (BACKUP, PENDING, STATE)):
        raise RuntimeError("Missing verified prepare artifacts")
    state = json.loads(STATE.read_text(encoding="utf-8"))
    original = REGISTRY.read_bytes()
    if digest(original) != state["original_sha256"] or digest(BACKUP.read_bytes()) != state["backup_sha256"]:
        raise RuntimeError("Registry or backup changed since dry run")
    doc, c = load(original)
    old = c["client_secret"]
    fresh = PENDING.read_text(encoding="utf-8").strip()
    if len(fresh)<48 or secrets.compare_digest(old,fresh):
        raise RuntimeError("New secret invalid or unchanged")
    c["client_secret"] = fresh
    payload = (json.dumps(doc, ensure_ascii=False, indent=2)+"\n").encode("utf-8")
    # Validate OAuth client model before committing.
    from mcp.shared.auth import OAuthClientInformationFull
    for item in json.loads(payload):
        OAuthClientInformationFull.model_validate(item)
    fd, tmp = tempfile.mkstemp(prefix=".oauth-client-rotate-",dir=str(REGISTRY.parent))
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(payload); f.flush(); os.fsync(f.fileno())
        if digest(REGISTRY.read_bytes()) != state["original_sha256"]:
            raise RuntimeError("Registry changed during apply")
        os.replace(tmp,REGISTRY)
        dirfd = os.open(str(REGISTRY.parent),os.O_DIRECTORY)
        try: os.fsync(dirfd)
        finally: os.close(dirfd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    now, found = load(REGISTRY.read_bytes())
    assert secrets.compare_digest(found["client_secret"],fresh)
    assert not secrets.compare_digest(found["client_secret"],old)
    assert stat.S_IMODE(REGISTRY.stat().st_mode)==0o600
    print("APPLY_OK registry_sha256:",digest(REGISTRY.read_bytes()))
    print("NEW_SECRET_LOCAL_ONLY:",PENDING)
    print("OLD_SECRET_REJECTED_BY_NEW_REGISTRY_MODEL: true")
    print("LIVE_HTTP_AND_PROCESS_RELOAD: NOT_TESTED")

def verify():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    original = BACKUP.read_bytes()
    _, old_client = load(original)
    _, new_client = load(REGISTRY.read_bytes())
    new = PENDING.read_text(encoding="utf-8").strip()
    assert digest(original)==state["backup_sha256"]
    assert secrets.compare_digest(new_client["client_secret"],new)
    assert not secrets.compare_digest(new_client["client_secret"],old_client["client_secret"])
    print("VERIFY_OK backup_match=true new_secret_match=true old_secret_mismatch=true")
    print("LIVE_AUTHENTICATION: NOT_TESTED")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["prepare","apply","verify"])
    args=parser.parse_args()
    {"prepare":prepare,"apply":apply,"verify":verify}[args.mode]()

if __name__=="__main__": main()
