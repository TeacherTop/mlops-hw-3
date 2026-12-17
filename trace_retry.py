import asyncio
import os
from uuid import uuid4

import httpx

import telemetry
from agent import app
from generation import Model

original = Model.read


async def fail_once(self, payload, stream):
    if self.calls == 1:
        telemetry.record(simulated_fault="503")
        request = httpx.Request("POST", "http://model")
        httpx.Response(503, request=request).raise_for_status()
    return await original(self, payload, stream)


async def main():
    telemetry.setup()
    Model.read = fail_once
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        response = await client.post(
            f"http://agent/sessions/{uuid4().hex}/chat",
            headers={"Authorization": "Bearer " + os.environ["ALICE_TOKEN"]},
            json={"text": "Какой у моей организации сейчас тариф?"},
        )
        print(response.headers["x-trace-id"], response.json()["text"])
    telemetry.provider.force_flush()


if __name__ == "__main__":
    asyncio.run(main())
