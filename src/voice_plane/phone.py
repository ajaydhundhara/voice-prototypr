"""Phone calls through a Twilio Elastic SIP trunk and LiveKit SIP (docs/telephony.md).

    python -m voice_plane.phone setup            create the LiveKit trunks and dispatch rule
    python -m voice_plane.phone status           show what LiveKit has for this project
    python -m voice_plane.phone dial +919876543210 [--call follow-up]

`setup` replaces the trunks and rule it created before (matched by name), so it can be run
again after changing the settings. `dial` asks the local API to place an outgoing call; the
API only accepts it from this machine, and only to a number in PHONE_ALLOWED_NUMBERS.
"""

import argparse
import asyncio
import sys

import httpx
from livekit import api

from .config import Settings

AGENT_NAME = "voice-plane"
INBOUND_TRUNK = "voice-prototypr-inbound"
OUTBOUND_TRUNK = "voice-prototypr-outbound"
DISPATCH_RULE = "voice-prototypr-inbound"
# Rooms for incoming calls; the dispatch rule appends the caller's number and a random suffix.
INBOUND_PREFIX = "inbound-"
# Rooms for outgoing calls are this prefix plus the session id, as browser rooms use "voice-".
OUTBOUND_PREFIX = "phone-"


def livekit(s: Settings) -> api.LiveKitAPI:
    return api.LiveKitAPI(s.livekit_url, s.livekit_api_key, s.livekit_api_secret)


async def outbound_trunk_id(client: api.LiveKitAPI) -> str | None:
    trunks = await client.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())
    return next((t.sip_trunk_id for t in trunks.items if t.name == OUTBOUND_TRUNK), None)


def setup_problems(s: Settings) -> list[str]:
    problems = [p for p in s.missing() if p.startswith(("phone", "twilio"))]
    for key in ("livekit_url", "livekit_api_key", "livekit_api_secret", "phone_number"):
        if not getattr(s, key):
            problems.append(key)
    if not s.phone_allowed():
        problems.append("phone_allowed_numbers (at least one number)")
    return problems


async def setup(s: Settings, client: api.LiveKitAPI) -> list[str]:
    """Create the inbound trunk, its dispatch rule, and (with Twilio credentials) the outbound
    trunk, replacing earlier ones with the same names. Returns a line per object created."""
    rules = await client.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())
    for rule in rules.items:
        if rule.name == DISPATCH_RULE:
            await client.sip.delete_dispatch_rule(
                api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=rule.sip_dispatch_rule_id)
            )
    inbound = await client.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())
    outbound = await client.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())
    for trunk in [*inbound.items, *outbound.items]:
        if trunk.name in {INBOUND_TRUNK, OUTBOUND_TRUNK}:
            request = api.DeleteSIPTrunkRequest(sip_trunk_id=trunk.sip_trunk_id)
            await client.sip.delete_trunk(request)

    allowed = sorted(s.phone_allowed())
    trunk = await client.sip.create_inbound_trunk(
        api.CreateSIPInboundTrunkRequest(
            trunk=api.SIPInboundTrunkInfo(
                name=INBOUND_TRUNK,
                numbers=[s.phone_number],
                # LiveKit refuses other callers before a room or the worker is involved.
                allowed_numbers=allowed,
            )
        )
    )
    rule = await client.sip.create_dispatch_rule(
        api.CreateSIPDispatchRuleRequest(
            name=DISPATCH_RULE,
            trunk_ids=[trunk.sip_trunk_id],
            rule=api.SIPDispatchRule(
                dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix=INBOUND_PREFIX)
            ),
            room_config=api.RoomConfiguration(
                max_participants=2,
                empty_timeout=30,
                departure_timeout=15,
                agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME)],
            ),
        )
    )
    done = [
        f"inbound trunk {trunk.sip_trunk_id}: {s.phone_number}, callers {', '.join(allowed)}",
        f"dispatch rule {rule.sip_dispatch_rule_id}: rooms {INBOUND_PREFIX}*, agent {AGENT_NAME}",
    ]
    if s.twilio_termination_uri:
        out = await client.sip.create_outbound_trunk(
            api.CreateSIPOutboundTrunkRequest(
                trunk=api.SIPOutboundTrunkInfo(
                    name=OUTBOUND_TRUNK,
                    address=s.twilio_termination_uri,
                    numbers=[s.phone_number],
                    auth_username=s.twilio_sip_username,
                    auth_password=s.twilio_sip_password,
                )
            )
        )
        done.append(f"outbound trunk {out.sip_trunk_id}: via {s.twilio_termination_uri}")
    else:
        done.append("outbound trunk skipped: TWILIO_TERMINATION_URI is empty")
    return done


async def status(client: api.LiveKitAPI) -> list[str]:
    inbound = await client.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())
    outbound = await client.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())
    rules = await client.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())
    lines = [
        f"inbound trunk {t.name} ({t.sip_trunk_id}): numbers {list(t.numbers)}, "
        f"callers {list(t.allowed_numbers) or 'any'}"
        for t in inbound.items
    ]
    lines += [
        f"outbound trunk {t.name} ({t.sip_trunk_id}): {t.address}, numbers {list(t.numbers)}"
        for t in outbound.items
    ]
    lines += [
        f"dispatch rule {r.name} ({r.sip_dispatch_rule_id}): trunks {list(r.trunk_ids) or 'all'}, "
        f"agents {[a.agent_name for a in r.room_config.agents]}"
        for r in rules.items
    ]
    return lines or ["No SIP trunks or dispatch rules in this LiveKit project."]


def dial(s: Settings, number: str, call: str, transport=None) -> str:
    """Ask the local API to call `number`; returns the session id."""
    with httpx.Client(timeout=30, trust_env=False, transport=transport) as client:
        response = client.post(
            s.internal_api_url + "/internal/phone/dial",
            headers={"Authorization": "Bearer " + s.internal_secret},
            json={"number": number, "call": call},
        )
    if response.status_code != 201:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise SystemExit(f"Dial refused ({response.status_code}): {detail}")
    return response.json()["id"]


async def _with_livekit(s: Settings, work):
    client = livekit(s)
    try:
        return await work(client)
    finally:
        await client.aclose()


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        prog="python -m voice_plane.phone",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create the LiveKit trunks and dispatch rule")
    commands.add_parser("status", help="list LiveKit SIP trunks and dispatch rules")
    dialing = commands.add_parser("dial", help="place an outgoing test call")
    dialing.add_argument("number", help="E.164 number, e.g. +919876543210")
    dialing.add_argument("--call", default="", help="call type id; empty uses the default")
    args = parser.parse_args(argv)
    s = Settings()
    if args.command == "setup":
        problems = setup_problems(s)
        if problems:
            raise SystemExit("Phone setup needs:\n" + "\n".join(f"- {p}" for p in problems))
        lines = asyncio.run(_with_livekit(s, lambda c: setup(s, c)))
    elif args.command == "status":
        lines = asyncio.run(_with_livekit(s, status))
    else:
        lines = [f"Dialing {args.number}: session {dial(s, args.number, args.call)}"]
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
