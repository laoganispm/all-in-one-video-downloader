from pathlib import Path
import json
from source_policy import audit,public_files
root=Path(__file__).resolve().parents[1];issues=audit(root)
print(json.dumps(dict(passed=not issues,files=len(public_files(root)),issues=issues),ensure_ascii=False,indent=2))
raise SystemExit(1 if issues else 0)
