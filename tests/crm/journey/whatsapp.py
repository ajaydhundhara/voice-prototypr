"""A stand-in for Meta's WhatsApp Cloud API.

The backend's Meta adapter sends every Graph API request through `FakeWhatsApp.transport`, so
the journey runs the real adapter without reaching Meta. Webhooks are built in Meta's format
and signed with the app secret the way Meta signs them. Nothing here reaches a phone.
"""

import hashlib
import hmac
import itertools
import json
import secrets
from dataclasses import dataclass
from datetime import datetime

import httpx

from .core import check

GRAPH_HOST = "graph.facebook.com"
UNDELIVERABLE = 131026  # Meta's error code for a message that could not be delivered


def digits(number: str) -> str:
    """A number as Meta writes it: E.164 without the plus."""
    return number.removeprefix("+")


@dataclass(frozen=True)
class SentMessage:
    id: str
    body: dict

    @property
    def to(self) -> str:
        return digits(self.body.get("to", ""))

    @property
    def type(self) -> str:
        return self.body.get("type", "")

    @property
    def template(self) -> str | None:
        return (self.body.get("template") or {}).get("name")


def default_templates() -> list[dict]:
    """The two approved templates the first journey sends, as Meta lists them."""
    return [
        {
            "id": "3000000000001",
            "name": "brochure_send",
            "language": "en",
            "status": "APPROVED",
            "category": "UTILITY",
            "components": [
                {"type": "HEADER", "format": "DOCUMENT"},
                {
                    "type": "BODY",
                    "text": "Thank you for your interest in {{1}}. Here is the brochure.",
                },
            ],
        },
        {
            "id": "3000000000002",
            "name": "visit_confirmation",
            "language": "en",
            "status": "APPROVED",
            "category": "UTILITY",
            "components": [{"type": "BODY", "text": "Your visit to {{1}} is confirmed for {{2}}."}],
        },
    ]


class FakeWhatsApp:
    phone_number_id = "100000000000001"
    business_account_id = "200000000000001"
    display_number = "+911140000000"

    def __init__(self, templates: list[dict] | None = None):
        self.app_secret = secrets.token_hex(16)
        self.verify_token = secrets.token_hex(8)
        self.access_token = secrets.token_hex(16)
        self.templates = default_templates() if templates is None else templates
        self.requests: list[httpx.Request] = []
        self.sent: list[SentMessage] = []
        self.uploads: list[str] = []
        self.transport = httpx.MockTransport(self._handle)
        self._ids = itertools.count(1)

    # The Graph API, as the backend's adapter sees it.

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != GRAPH_HOST:
            raise RuntimeError(f"the WhatsApp adapter called {request.url.host}, not the Graph API")
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {self.access_token}":
            return _graph_error(401, 190, "Invalid OAuth access token")
        parts = request.url.path.strip("/").split("/")
        if parts and parts[0].startswith("v"):
            parts = parts[1:]  # the API version, for example v21.0
        if request.method == "POST" and parts == [self.phone_number_id, "messages"]:
            return self._send(json.loads(request.content))
        if request.method == "POST" and parts == [self.phone_number_id, "media"]:
            media_id = f"media.fake.{next(self._ids)}"
            self.uploads.append(media_id)
            return httpx.Response(200, json={"id": media_id})
        if request.method == "GET" and parts == [self.business_account_id, "message_templates"]:
            return httpx.Response(200, json={"data": self.templates, "paging": {"cursors": {}}})
        return _graph_error(400, 100, f"Unsupported request {request.method} {request.url.path}")

    def _send(self, body: dict) -> httpx.Response:
        if (
            body.get("messaging_product") != "whatsapp"
            or not body.get("to")
            or not body.get("type")
        ):
            return _graph_error(400, 100, "messaging_product, to and type are required")
        message = SentMessage(id=f"wamid.fake.{next(self._ids)}", body=body)
        self.sent.append(message)
        return httpx.Response(
            200,
            json={
                "messaging_product": "whatsapp",
                "contacts": [{"input": body["to"], "wa_id": digits(body["to"])}],
                "messages": [{"id": message.id}],
            },
        )

    def sent_to(self, number: str, *, template: str | None = None) -> list[SentMessage]:
        return [
            m
            for m in self.sent
            if m.to == digits(number) and (template is None or m.template == template)
        ]

    # Webhooks, as Meta sends them to the backend.

    def status(
        self, message_id: str, status: str, *, recipient: str, at: datetime, error: int = 0
    ) -> dict:
        report = {
            "id": message_id,
            "status": status,
            "timestamp": str(int(at.timestamp())),
            "recipient_id": digits(recipient),
        }
        if error:
            report["errors"] = [{"code": error, "title": "Message undeliverable"}]
        return self._envelope({"statuses": [report]})

    def incoming_text(
        self, *, sender: str, name: str, text: str, at: datetime, referral: dict | None = None
    ) -> dict:
        message = {
            "from": digits(sender),
            "id": f"wamid.in.{next(self._ids)}",
            "timestamp": str(int(at.timestamp())),
            "type": "text",
            "text": {"body": text},
        }
        if referral:
            message["referral"] = referral
        return self._envelope(
            {
                "contacts": [{"profile": {"name": name}, "wa_id": digits(sender)}],
                "messages": [message],
            }
        )

    def _envelope(self, value: dict) -> dict:
        return {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": self.business_account_id,
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": digits(self.display_number),
                                    "phone_number_id": self.phone_number_id,
                                },
                                **value,
                            },
                        }
                    ],
                }
            ],
        }

    def signature(self, raw: bytes) -> str:
        """The X-Hub-Signature-256 header Meta sends: an HMAC of the raw body."""
        digest = hmac.new(self.app_secret.encode(), raw, hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    async def deliver(self, api, payload: dict) -> object:
        raw = json.dumps(payload, separators=(",", ":")).encode()
        headers = {"content-type": "application/json", "x-hub-signature-256": self.signature(raw)}
        return await api.post("/webhooks/whatsapp", content=raw, headers=headers)

    async def verify_webhook(self, api) -> None:
        """Meta's one-time check of the webhook address."""
        challenge = secrets.token_hex(4)
        answer = await api.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": self.verify_token,
                "hub.challenge": challenge,
            },
        )
        check(str(answer).strip() == challenge, "the webhook check answered with Meta's challenge")


def ad_referral(*, ad_id: str, headline: str, body: str) -> dict:
    """What a Click-to-WhatsApp ad adds to the first message it brings in."""
    return {
        "source_url": "https://fb.me/synthetic-test-ad",
        "source_id": ad_id,
        "source_type": "ad",
        "headline": headline,
        "body": body,
        "media_type": "video",
        "ctwa_clid": f"synthetic-click-{ad_id}",
    }


def _graph_error(status: int, code: int, message: str) -> httpx.Response:
    return httpx.Response(
        status, json={"error": {"message": message, "type": "OAuthException", "code": code}}
    )
