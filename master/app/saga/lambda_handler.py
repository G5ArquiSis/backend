"""Adaptador runtime Lambda"""

import asyncio
import os

import httpx

from app.saga.tasks import SagaContractError
from app.saga.tasks import handler as run
from app.wallet.client import WalletClient
from app.wallet.token import cache_for, jwks_url


class MasterClient:
    def __init__(self, client):
        self.client = client

    async def post(self, path, payload):
        response = await self.client.post(path, json=payload)
        response.raise_for_status()
        return response.json()


async def dispatch(event):
    url, key = os.environ["WALLET_BASE_URL"], os.environ["WALLET_API_KEY"]
    master_url = os.environ["SAGA_MASTER_URL"].rstrip("/") + "/"
    token = os.environ.get("SAGA_MASTER_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with (
        httpx.AsyncClient(base_url=master_url, timeout=20, headers=headers) as client,
        WalletClient(url, key, max_attempts=1) as wallet,
    ):
        return await run(
            event, wallet=wallet, master=MasterClient(client), jwks=cache_for(jwks_url(url))
        )


def handler(event, context=None):
    try:
        return asyncio.run(dispatch(event))
    except KeyError as error:
        raise SagaContractError(
            f"Configuración o input ausente: {error}") from error
