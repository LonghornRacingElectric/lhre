"""The page without a browser, for tests and scripts. No ROS."""

import asyncio
import json
import re
import uuid

from aiohttp import ClientSession
from aiortc import RTCPeerConnection, RTCSessionDescription


async def until(condition, seconds=10.0):
    """Wait for the condition. Raise TimeoutError when it does not come."""
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError('It did not come in time')


def hide(sdp):
    """Return the offer without the addresses of this computer, as Chrome sends it."""
    return re.sub(
        r'(?m)^(a=candidate:\S+ \d+ \S+ \d+) \S+', lambda m: f'{m[1]} {uuid.uuid4()}.local', sdp)


class PageClient:
    """
    One page.

    connect() asks for the link, send() sends one message, and watch() asks for
    the picture. states holds what the car said, and frames counts the pictures.
    """

    def __init__(self, port, page='client'):
        self.url = f'http://localhost:{port}'
        self.page = page
        self.peer = None
        self.channel = None
        self.states = []
        self.frames = 0
        self.size = None
        self._peers = []
        self._tasks = []

    async def post(self, path, headers=None, **body):
        async with ClientSession() as http:
            async with http.post(self.url + path, headers=headers, **body) as response:
                return response.status, await response.text()

    async def connect(self):
        """Return the HTTP status of the answer. 200 gives an open channel."""
        self.peer = RTCPeerConnection()
        self._peers.append(self.peer)
        channel = self.peer.createDataChannel('teleop', ordered=False, maxRetransmits=0)
        channel.on('message', lambda text: self.states.append(json.loads(text)))
        await self.peer.setLocalDescription(await self.peer.createOffer())
        offer = self.peer.localDescription
        status, text = await self.post(
            '/session', json={'sdp': hide(offer.sdp), 'type': offer.type, 'page': self.page})
        if status == 200:
            answer = json.loads(text)
            await self.peer.setRemoteDescription(
                RTCSessionDescription(answer['sdp'], answer['type']))
            await until(lambda: channel.readyState == 'open')
            self.channel = channel
        return status

    def send(self, time_ms, speed=None, steer=None):
        fields = {'t': time_ms}
        if speed is not None:
            fields.update(speed=speed, steer=steer)
        self.channel.send(json.dumps(fields))

    async def watch(self):
        """Ask for the picture, and count its frames."""
        peer = RTCPeerConnection()
        self._peers.append(peer)
        peer.addTransceiver('video', direction='recvonly')

        @peer.on('track')
        def track(picture):
            self._tasks.append(asyncio.ensure_future(self._count(picture)))

        await peer.setLocalDescription(await peer.createOffer())
        status, text = await self.post(
            '/video', data=hide(peer.localDescription.sdp),
            headers={'Content-Type': 'application/sdp'})
        if status != 201:
            raise RuntimeError(f'No picture: {text}')
        await peer.setRemoteDescription(RTCSessionDescription(text, 'answer'))
        return peer

    async def _count(self, picture):
        while True:
            frame = await picture.recv()
            self.size = (frame.width, frame.height)
            self.frames += 1

    async def close(self):
        for task in self._tasks:
            task.cancel()
        for peer in self._peers:
            await peer.close()
