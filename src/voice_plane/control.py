import asyncio
import secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta

from google.protobuf.duration_pb2 import Duration
from livekit import api

from .config import Settings


@dataclass
class Reservation:
    id: str
    owner: str
    created: float
    seen: float
    joined: bool = False
    worker_seen: float = 0
    events: list[dict] = field(default_factory=list)
    engine: object = None
    ending: bool = False
    # Which call type the operator selected; the worker reads it from the dispatch metadata.
    call: str = ""
    # A phone call placed through the SIP trunk: there is no browser to send heartbeats.
    phone: bool = False


class Sessions:
    def __init__(self, settings: Settings, clock=time.monotonic):
        self.s, self.clock = settings, clock
        self.lock = asyncio.Lock()
        self.current: Reservation | None = None

    async def reserve(self, owner: str, phone: bool = False) -> Reservation:
        async with self.lock:
            if self.current:
                raise RuntimeError("busy")
            now = self.clock()
            self.current = Reservation(secrets.token_hex(16), owner, now, now, phone=phone)
            return self.current

    def expired(self, r: Reservation) -> bool:
        now = self.clock()
        if r.ending:
            return True
        if not r.joined:
            # A phone has to ring and be answered before anyone joins.
            return now - r.created >= (75 if r.phone else 30)
        if r.phone:
            return now - r.worker_seen >= 15
        return now - r.seen >= 15 or (self.s.voice_mode == "live" and now - r.worker_seen >= 15)


class LiveRooms:
    def __init__(self, s: Settings):
        self.s = s
        self.client = api.LiveKitAPI(s.livekit_url, s.livekit_api_key, s.livekit_api_secret)

    async def create(self, session: Reservation) -> dict:
        room = "voice-" + session.id
        await self.client.room.create_room(
            api.CreateRoomRequest(
                name=room,
                max_participants=2,
                empty_timeout=30,
                departure_timeout=15,
            )
        )
        await self.client.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(
                agent_name="voice-plane",
                room=room,
                metadata=session.id + (f":{session.call}" if session.call else ""),
            )
        )
        if session.phone:
            return {}
        token = (
            api.AccessToken(self.s.livekit_api_key, self.s.livekit_api_secret)
            .with_identity("browser-" + session.id)
            .with_ttl(timedelta(seconds=60))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=False,
                    can_publish_sources=["microphone"],
                )
            )
            .to_jwt()
        )
        return {"url": self.s.livekit_url, "token": token}

    async def dial(self, session: Reservation, to: str):
        """Ring `to` through the SIP trunk and return once the call is answered.

        Raises api.SipCallError when it is busy, rejected, unanswered, or the trunk fails.
        """
        await self.client.sip.create_sip_participant(
            api.CreateSIPParticipantRequest(
                sip_trunk_id=self.s.sip_trunk_id,
                sip_call_to=to,
                room_name="voice-" + session.id,
                participant_identity="phone-" + session.id,
                participant_name="Phone",
                ringing_timeout=Duration(seconds=40),
                wait_until_answered=True,
            )
        )

    async def delete(self, session: Reservation):
        try:
            await self.client.room.delete_room(api.DeleteRoomRequest(room="voice-" + session.id))
        except api.TwirpError as exc:
            if exc.code != "not_found":
                raise

    async def close(self):
        await self.client.aclose()
