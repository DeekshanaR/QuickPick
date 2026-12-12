"""Inlines data.json and brand assets into docs/index.src.html -> docs/index.html (run after editing data)."""
import json, pathlib, sys, urllib.parse
r = pathlib.Path(__file__).parent
sys.path.insert(0, str(r))
from whatsorder.brand import LOGO, SEAL
data = json.loads((r / "whatsorder/data.json").read_text(encoding="utf-8"))
src = (r / "docs/index.src.html").read_text(encoding="utf-8")
out = (src.replace("__DATA__", json.dumps(data, ensure_ascii=False)).replace("__LOGO__", LOGO)
       .replace("__SEAL__", SEAL).replace("__FAVICON__", urllib.parse.quote(LOGO)))
(r / "docs/index.html").write_text(out, encoding="utf-8")
(r / "docs/logo.svg").write_text(LOGO, encoding="utf-8")
(r / "docs/seal.svg").write_text(SEAL, encoding="utf-8")
