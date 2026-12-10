"""Interface de démonstration servie sur la boucle locale."""

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .inputs import read_json
from .pipeline import FRAUD_THRESHOLD, process

STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_REQUEST_BYTES = 1_000_000


def create_server(claims: Path, policies: Path, contract: Path, port: int):
    case_ids = [claim["claim_id"] for claim in read_json(claims)]

    class Handler(BaseHTTPRequestHandler):
        def send_data(self, status, media_type, content):
            self.send_response(status)
            self.send_header("Content-Type", f"{media_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, status, content):
            self.send_data(status, "application/json", json.dumps(content, ensure_ascii=False).encode("utf-8"))

        def do_GET(self):
            if self.path == "/api/cases":
                self.send_json(HTTPStatus.OK, {"cases": case_ids})
            elif self.path in FILES:
                filename, media_type = FILES[self.path]
                self.send_data(HTTPStatus.OK, media_type, (STATIC / filename).read_bytes())
            else:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Page introuvable."})

        def do_POST(self):
            if self.path != "/api/analyze":
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Page introuvable."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < length <= MAX_REQUEST_BYTES:
                    raise ValueError("La requête doit contenir un dossier JSON de moins de 1 Mo.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Le dossier transmis doit être un objet JSON.")
                started = perf_counter()
                if "case_id" in data:
                    if data["case_id"] not in case_ids:
                        raise ValueError("Ce dossier de démonstration est inconnu.")
                    outcome = process(claims, policies, contract, data["case_id"])
                else:
                    outcome = self.analyze_upload(data)
                self.send_json(HTTPStatus.OK, {
                    "decision": outcome.decision.model_dump() if outcome.decision else None,
                    "evidence": outcome.store.model_dump(),
                    "error": outcome.error,
                    "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                    "fraud_threshold": FRAUD_THRESHOLD,
                })
            except (OSError, ValueError) as error:
                message = str(error) if isinstance(error, ValueError) else "Lecture du dossier impossible."
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})

        @staticmethod
        def analyze_upload(data):
            form = data.get("form")
            estimate = data.get("estimate")
            if not isinstance(form, dict) or (estimate is not None and not isinstance(estimate, str)):
                raise ValueError("Sélectionne un formulaire JSON individuel et, si disponible, un devis TXT.")
            if estimate is not None:
                # Associe le fichier choisi dans l'interface sans ouvrir les chemins du formulaire importé.
                form["attachments"] = ["devis.txt"]
            else:
                form["attachments"] = []
            with TemporaryDirectory(prefix="vericlaim-") as directory:
                form_file = Path(directory) / "formulaire.json"
                form_file.write_text(json.dumps(form, ensure_ascii=False), encoding="utf-8")
                if estimate is not None:
                    form_file.with_name("devis.txt").write_text(estimate, encoding="utf-8")
                return process(form_file, policies, contract, None)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(claims: Path, policies: Path, contract: Path, port: int):
    with create_server(claims, policies, contract, port) as server:
        print(f"VeriClaim : http://127.0.0.1:{server.server_port}  (Ctrl+C pour arrêter)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
