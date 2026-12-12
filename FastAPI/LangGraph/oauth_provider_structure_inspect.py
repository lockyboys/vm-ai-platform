"""Inspect OAuth provider implementation without reading secret values."""
from pathlib import Path
p=Path("/data/vm_project/harness/mcp/oauth_provider.py")
lines=p.read_text(encoding="utf-8").splitlines()
for a,b in [(215,235),(275,352),(460,545)]:
 print("SECTION",a,b)
 for n in range(a,min(b,len(lines))+1):
  line=lines[n-1]
  if any(x in line.lower() for x in ("secret","password","token=")): print(n, "[sensitive-line-redacted]")
  else: print(n,line[:180])
