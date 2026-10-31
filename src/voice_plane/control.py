import asyncio
import secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta

from google.protobuf.duration_pb2 import Duration
from livekit import api

from .config import Settings
from .phone import AGENT_NAME, OUTBOUND_PREFIX, outbound_trunk_id

# How long a dialled phone rings before LiveKit gives up.
RING_S = 45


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
    # "browser", or "inbound"/"outbound" for a phone call, which has no browser heartbeat.
    channel: str = "browser"
    # The LiveKit room; deleting it ends the call.
    room: str = ""

    @property
    def phone(self) -> bool:
        return self.channel != "browser"


class Sessions:
    def __init__(self, settings: Settings, clock=time.monotonic):
        self.s, self.clock = settings, clock
        self.lock = asyncio.Lock()
        self.current: Reservation | None = None

    async def reserve(self, owner: str, channel: str = "browser") -> Reservation:
        async with self.lock:
            if self.current:
                raise RuntimeError("busy")
            now = self.clock()
            sid = secrets.token_hex(16)
            room = (OUTBOUND_PREFIX if channel == "outbound" else "voice-") + sid
            self.current = Reservation(sid, owner, now, now, channel=channel, room=room)
            return self.current

    def expired(self, r: Reservation) -> bool:
        now = self.clock()
        if r.ending:
            return True
        if r.phone:
            # Only the worker reports on a phone call; its heartbeat stops when the call ends
            # or the worker dies.
            if r.worker_seen:
                return now - r.worker_seen >= 15
            return now - r.created >= 30
        if not r.joined:
            return now - r.created >= 30
        return now - r.seen >= 15 or (self.s.voice_mode == "live" and now - r.worker_seen >= 15)


class LiveRooms:
    def __init__(self, s: Settings):
        self.s = s
        self.client = api.LiveKitAPI(s.livekit_url, s.livekit_api_key, s.livekit_api_secret)

    async def _room_with_worker(self, session: Reservation):
        room = session.room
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
                agent_name=AGENT_NAME,
                room=room,
                metadata=session.id + (f":{session.call}" if session.call else ""),
            )
        )

    async def create(self, session: Reservation) -> dict:
        room = session.room
        await self._room_with_worker(session)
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

    async def dial(self, session: Reservation, number: str):
        """Ring `number` into a new room the worker joins; the worker opens once it answers."""
        trunk = await outbound_trunk_id(self.client)
        if not trunk:
            raise RuntimeError("outbound_trunk_missing")
        await self._room_with_worker(session)
        await self.client.sip.create_sip_participant(
            api.CreateSIPParticipantRequest(
                sip_trunk_id=trunk,
                sip_call_to=number,
                room_name=session.room,
                participant_identity=session.room,
                participant_name="Phone caller",
                ringing_timeout=Duration(seconds=RING_S),
            )
        )

    async def delete(self, session: Reservation):
        try:
            await self.client.room.delete_room(api.DeleteRoomRequest(room=session.room))
        except api.TwirpError as exc:
            if exc.code != "not_found":
                raise

    async def close(self):
        await self.client.aclose()
