"""Check a running deployment from the outside (M6).

    python -m app.cli.smoke --base-url https://api.example.com

Signs in with SMOKE_EMAIL and SMOKE_PASSWORD (or registers a new account with --register), then:
streamed answer with a citation, calculation, invoice upload and extraction, report download.
It creates one conversation and two files, and deletes them at the end.
"""

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.fiscal.money import format_decimal
from app.fixtures import invoice_pdf, sample_invoice


class SmokeError(Exception):
    pass


@dataclass
class Answer:
    final: dict[str, Any]
    tools: dict[str, str]
    """Status of each tool that was used."""
    delta_times: list[float] = field(default_factory=list)


class Smoke:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.conversation = ""
        self.files: list[str] = []

    def call(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        response = self.client.request(method, url, **kwargs)
        if response.is_error:
            raise SmokeError(f"{method} {url} → {response.status_code} {response.text[:300]}")
        return response

    def sign_in(self, register: bool) -> str:
        email, password = os.environ.get("SMOKE_EMAIL"), os.environ.get("SMOKE_PASSWORD")
        if not email or not password:
            raise SmokeError("set SMOKE_EMAIL and SMOKE_PASSWORD")
        body = {"email": email, "password": password}
        if register:
            body["invite_code"] = os.environ.get("INVITE_CODE", "")
        token = self.call("POST", f"/auth/{'register' if register else 'login'}", json=body).json()
        self.client.headers["Authorization"] = f"Bearer {token['access_token']}"
        self.conversation = self.call("POST", "/conversations", json={}).json()["id"]
        return "signed in"

    def ask(self, text: str, files: list[str] | None = None) -> Answer:
        tools: dict[str, str] = {}
        times: list[float] = []
        event = ""
        url = f"/conversations/{self.conversation}/messages"
        body = {"content": text, "attachment_ids": files or []}
        with self.client.stream("POST", url, json=body) as response:
            if response.is_error:
                raise SmokeError(f"message refused: {response.status_code} {response.read()!r}")
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    data = json.loads(line.removeprefix("data: "))
                    if event == "delta":
                        times.append(time.perf_counter())
                    elif event == "tool_end":
                        tools[data["tool"]] = data["status"]
                    elif event == "error":
                        raise SmokeError(f"turn failed: {data['code']}")
                    elif event == "message_end":
                        return Answer(data, tools, times)
        raise SmokeError("the stream ended without a final event")

    def ready(self) -> str:
        return str(self.call("GET", "/ready").json()["checks"])

    def citation(self) -> str:
        answer = self.ask("Quelles opérations sont obligatoirement soumises à la taxe ?")
        citations = answer.final["citations"]
        if not citations:
            raise SmokeError("no citation: is the corpus ingested?")
        source = self.call("GET", f"/sources/{citations[0]['chunk_id']}").json()
        if len(answer.delta_times) < 3 or answer.delta_times[-1] - answer.delta_times[0] < 0.05:
            raise SmokeError("the answer arrived in one block: something buffers the stream")
        return f"{len(citations)} citation(s), first: {source['title']}, {source['location']}"

    def calculation(self) -> str:
        line = sample_invoice().lines[0]
        rate = format_decimal(line.rate_percent)
        answer = self.ask(f"Calcule la TVA sur {line.amount_ht} DH HT au taux de {rate} %.")
        if "calculate_vat" not in answer.tools:
            raise SmokeError(f"calculate_vat was not used (tools: {answer.tools})")
        if answer.tools["calculate_vat"] != "ok":
            raise SmokeError(
                "the calculation was refused. In production this is expected until a person has "
                f"verified rules/vat.yaml. Answer: {answer.final['content'][:300]}"
            )
        return "calculate_vat succeeded"

    def extraction(self) -> str:
        invoice = sample_invoice()
        upload = {"file": ("facture-fictive.pdf", invoice_pdf(invoice), "application/pdf")}
        file = self.call("POST", "/files", files=upload).json()["id"]
        self.files.append(file)
        answer = self.ask("Vérifie cette facture.", [file])
        found = [a for a in answer.final["attachments"] if a["kind"] == "extraction"]
        if not found or found[0]["data"]["invoice_number"] != invoice.number:
            raise SmokeError("the invoice was not extracted correctly")
        return f"invoice read, {len(found[0]['issues'])} issue(s)"

    def report(self) -> str:
        answer = self.ask("Je confirme les données. Génère le rapport PDF de cette facture.")
        found = [a for a in answer.final["attachments"] if a["kind"] == "report"]
        if not found:
            raise SmokeError("no report was produced")
        self.files.append(found[0]["file_id"])
        data = self.call("GET", f"/files/{found[0]['file_id']}/download").content
        if not data.startswith(b"%PDF-"):
            raise SmokeError("the report is not a PDF")
        return f"report downloaded ({len(data)} bytes)"

    def clean_up(self) -> None:
        urls = [f"/files/{file}" for file in self.files]
        if self.conversation:
            urls.append(f"/conversations/{self.conversation}")
        for url in urls:
            try:
                self.client.delete(url)
            except httpx.HTTPError as exc:
                print(f"note  could not delete {url}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test of a running deployment.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--register", action="store_true", help="create the account first")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=200) as client:
        smoke = Smoke(client)
        steps = [
            ("ready", smoke.ready),
            ("sign in", lambda: smoke.sign_in(args.register)),
            ("streamed answer with a citation", smoke.citation),
            ("calculation", smoke.calculation),
            ("upload and extraction", smoke.extraction),
            ("report", smoke.report),
        ]
        name = ""
        try:
            for name, step in steps:
                print(f"ok    {name}: {step()}")
        except (SmokeError, httpx.HTTPError) as exc:
            print(f"FAIL  {name}: {exc}")
            sys.exit(1)
        finally:
            smoke.clean_up()
    print("Smoke test passed.")


if __name__ == "__main__":
    main()
