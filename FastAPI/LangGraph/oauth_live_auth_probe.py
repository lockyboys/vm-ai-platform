"""Read-only OAuth live configuration and client-auth probe; print no credentials."""
import os, json, urllib.request, urllib.error
from pathlib import Path
import secrets
REG=Path("/data/sps-harness-runtime/sps_oauth_clients.json")
OLD=REG.with_suffix(".json.pre_rotate.bak")
NEW=REG.with_suffix(".json.next_secret.private")
ID="00914338-4226-46c0-80dc-5ac1b00f13d5"
def client(p):
 data=json.loads(p.read_text(encoding="utf-8"))
 found=[x for x in data if isinstance(x,dict) and x.get("client_id")==ID]
 if len(found)!=1: raise ValueError("target count mismatch")
 return found[0]
def main():
 print("env_registry_path_match:", os.getenv("SPS_MCP_OAUTH_CLIENT_REGISTRY_PATH","")==str(REG))
 print("files_exist:",all(p.exists() for p in (REG,OLD,NEW)))
 latest=client(REG); prev=client(OLD)
 fresh=NEW.read_text(encoding="utf-8").strip()
 print("file_old_mismatch:",not secrets.compare_digest(latest["client_secret"],prev["client_secret"]))
 print("file_new_match:",secrets.compare_digest(latest["client_secret"],fresh))
 print("auth_method:",latest.get("token_endpoint_auth_method","unspecified"))
 print("oauth_scopes:",[x for x in latest.get("scope","").split() if x in ("mcp:tools",)])
 print("registry_client_count:",len(json.loads(REG.read_text(encoding="utf-8"))))
 print("LIVE_TOKEN_HTTP_TEST: NOT_RUN")
if __name__=="__main__":main()
