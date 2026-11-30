"""Verify the installed editor's import, storage and ZIP export for FINAL V2 references."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

origin = os.environ["STUDIO_TEST_ORIGIN"]
specification = Path(os.environ["STUDIO_SPECIFICATION"]).read_text(encoding="utf-8")
references = re.findall(r"^\d+\. (https://\S+)\s*$", specification, re.MULTILINE)
if len(set(references)) != 17 or len(references) != 17:
    raise ValueError("Expected the 17 distinct FINAL V2 reference URLs")


def api(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(origin + path, data=data, headers={
        "Content-Type": "application/json", "Origin": origin, "X-Studio": "1",
    })
    with urlopen(request, timeout=90) as response:
        return response.read()


def verify(source):
    try:
        imported = json.loads(api("/api/import-url", {"url": source}))
        saved = json.loads(api("/api/project/" + imported["id"]))
        if not saved.get("title") or not saved.get("blocks"):
            raise ValueError("Project has no editable content")
        with ZipFile(BytesIO(api("/api/export", saved))) as archive:
            if not archive.read("index.html") or not archive.read("site.css") or archive.testzip():
                raise ValueError("Export is incomplete")
            print(source, len(saved["blocks"]), "blocks,", len(archive.namelist()), "files", flush=True)
        return True
    except Exception as error:
        detail = error.read(500).decode(errors="replace") if isinstance(error, HTTPError) else ""
        print(source, str(error), detail, flush=True)
        return False


with ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(verify, references))
print(f"{sum(results)}/{len(results)} reference imports reopened and exported")
raise SystemExit(int(not all(results)))
