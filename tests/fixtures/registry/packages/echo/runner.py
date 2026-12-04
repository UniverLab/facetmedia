"""The echo fixture package's runner, written on the runner SDK.

`run` writes ``echo.txt`` holding ``text`` repeated ``repeat`` times;
``verify`` passes when the file's content equals the expected text;
``preview`` writes the text preview file; ``doctor`` answers at both depths:
``quick`` imports and reports without writing, ``full`` also writes one
throwaway word into the temp directory.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from facet_lib import textnorm
from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    text = textnorm.normalize(str(req.inputs["text"]))
    repeat = int(req.inputs.get("repeat", 1))
    (req.out_dir / "echo.txt").write_text(text * repeat, encoding="utf-8")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "echo.txt",
                "name": "echo",
                "kind": "text",
                "mime": "text/plain",
                "properties": {"chars": len(text) * repeat},
                "params": dict(req.inputs),
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("verify")
def verify(req: Request) -> dict[str, Any]:
    expected = str(req.inputs["text"]) * int(req.inputs.get("repeat", 1))
    entries = []
    for path in req.assets:
        matched = path.read_text(encoding="utf-8") == expected
        entries.append(
            {
                "file": path.name,
                "passed": matched,
                "metrics": {"match": 1 if matched else 0},
                "thresholds": {},
                "verifier": "echo-content",
            }
        )
    return {"assets": entries}


@runner.verb("preview")
def preview(req: Request) -> dict[str, Any]:
    entries = []
    for path in req.assets:
        content = path.read_text(encoding="utf-8")
        name = f"{path.name}.preview.json"
        preview_file = req.out_dir / name
        preview_file.write_text(
            json.dumps(
                {
                    "preview": 1,
                    "kind": "text",
                    "summary": content[:80],
                    "chars": len(content),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        entries.append({"file": path.name, "preview": name, "images": []})
    return {"assets": entries}


@runner.verb("serve")
def serve(req: Request) -> dict[str, Any]:
    port = int(req.inputs["port"])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
            else:
                self.send_response(404)
                self.send_header("Content-Length", "9")
                self.end_headers()
                self.wfile.write(b"not found")

        def log_message(self, *args: object) -> None:
            pass

    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
    return {}


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    checks: list[dict[str, Any]] = [
        {
            "name": "imports",
            "ok": True,
            "detail": f"{req.capability} echo runner imports ({req.depth})",
            "fix": "",
        }
    ]
    if req.depth == "full":
        (req.out_dir / "doctor-word.txt").write_text("echo\n", encoding="utf-8")
        checks.append(
            {"name": "synthesis", "ok": True, "detail": "wrote one throwaway word", "fix": ""}
        )
    return {"checks": checks}


runner.main()
