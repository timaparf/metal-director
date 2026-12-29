"""ATEM control interface and local HTTP/SSE transport."""
import asyncio
from dataclasses import dataclass, field, replace
import json
from typing import Callable, Protocol

import httpx


@dataclass(frozen=True)
class Switcher:
    connected: bool = False
    program: int | None = None
    preview: int | None = None
    transitioning: bool = False
    simulated: bool = False
    guard: str = ""
    received: float | None = None
    contact_age: float = 0
    liveness: str = "—"
    busy: bool = False
    suppress_next: bool = False
    program_intent: int | None = None
    transition_supported: bool = False
    transition_note: str = "Waiting for switcher state"
    model: str = "ATEM Television Studio HD"
    api_version: str | None = None
    video_mode: str | None = None
    sources: dict[int, str] = field(default_factory=dict)
    ip: str | None = None


class Control(Protocol):
    async def events(self, callback: Callable[[Switcher], None]): ...
    async def command(self, action: str, source: int, before: Switcher): ...


class Bridge:
    def __init__(self, endpoint, clock):
        self.clock = clock
        self.client = httpx.AsyncClient(base_url=endpoint, timeout=3.2, trust_env=False)

    async def events(self, callback):
        last = Switcher()
        while True:
            try:
                async with self.client.stream("GET", "/events") as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            data = json.loads(line[6:])
                            last = Switcher(
                                connected=data["connected"], program=data["program"], preview=data["preview"],
                                transitioning=data["transitioning"], simulated=data["simulated"],
                                guard=data["guard"], received=self.clock(), contact_age=data["contactAge"],
                                liveness=data["liveness"],
                                busy=data["busy"], suppress_next=data["suppressNext"],
                                program_intent=data["programIntent"], transition_supported=data["transitionSupported"],
                                transition_note=data["transitionNote"], model=data["model"], api_version=data["apiVersion"],
                                video_mode=data["videoMode"], sources={int(k): v for k, v in data["sources"].items()},
                                ip=data.get("ip"),
                            )
                            callback(last)
            except (httpx.HTTPError, ValueError, KeyError):
                pass
            callback(replace(last, connected=False, busy=False, transition_supported=False,
                             transition_note="Control bridge disconnected"))
            await asyncio.sleep(.30)

    async def _post(self, path, payload):
        try:
            response = await self.client.post(path, json=payload)
        except httpx.HTTPError as exc:
            raise RuntimeError("Control bridge command unavailable or timed out") from exc
        if response.is_error:
            raise RuntimeError(response.json().get("error", "Control bridge rejected command"))

    async def command(self, action, source, before):
        await self._post("/command", {
            "action": action, "source": source, "expectedProgram": before.program,
            "expectedPreview": before.preview, "guard": before.guard,
        })

    async def simulate(self, action, source):
        await self._post("/simulate", {"action": action, "source": source})

    async def connect(self, ip: str):
        await self._post("/connect", {"ip": ip})

    async def close(self):
        await self.client.aclose()
