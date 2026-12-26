"""
The web server of the operator's page, and its link to the browser. No ROS.

The commands come on a WebRTC data channel without order and without repeats,
so a lost command never holds up a newer one. The picture goes out as WHEP,
the same protocol that MediaMTX has.
"""

import asyncio
from fractions import Fraction
import json
import logging
from pathlib import Path
import re
import time
from typing import Callable, Optional

from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame
from lhr_teleop_page.messages import Message, parse

# The server listens only on its own computer. The operator comes through ssh.
HOST = '127.0.0.1'
STATE_PERIOD_S = 0.1
# A page that was silent for this long does not keep the next one out.
SILENT_S = 2.0
VIDEO_CLOCK_HZ = 90000

log = logging.getLogger('teleop_page')


@web.middleware
async def _own_page_only(request, handler):
    """
    Refuse what another web page sends.

    ssh opens the port on the laptop of the operator. Each page in that browser
    can send to it, and a name server can give any name this address.
    """
    host = request.headers.get('Host', '')
    if host.rsplit(':', 1)[0] not in ('localhost', '127.0.0.1'):
        raise web.HTTPForbidden(text='Open the page as http://localhost')
    if request.headers.get('Origin', f'http://{host}') != f'http://{host}':
        raise web.HTTPForbidden(text='Only the page of the operator can use this')
    response = await handler(request)
    # The next start of the car can have a newer page.
    response.headers['Cache-Control'] = 'no-store'
    return response


def _wait_for_browser(sdp: str) -> str:
    """
    Give each hidden address in the offer a value that never answers.

    Chrome puts random names such as 1b9d.local in the place of its addresses.
    Only its own network can find them, and the operator is on another one.
    Without an address, aiortc gives up at once. With this one, it keeps
    trying, and it takes the real address from the first packet of the browser.
    The port must change too: a browser on this computer answers on its own
    port, but from another address, and that also ends the connection.
    """
    return re.sub(r'\S+\.local \d+', '127.0.0.1 9', sdp)


class Session:
    """The one page that has the link."""

    def __init__(self, peer: RTCPeerConnection, page: str, clock: Callable[[], float]):
        self.peer = peer
        self.page = page
        self.heard_s = clock()
        self.newest: Optional[Message] = None
        self.sender: Optional[asyncio.Task] = None
        self._clock = clock
        self._first = None  # the time of the first message, on both clocks

    def receive(self, text) -> Optional[Message]:
        """Return the message, or None for a bad one and for one that is not newer."""
        message = parse(text)
        if message is None:
            return None
        if self.newest is not None and message.time_ms <= self.newest.time_ms:
            return None
        self.heard_s = self._clock()
        self.newest = message
        if self._first is None:
            self._first = (message.time_ms, self.heard_s)
        return message

    def sent_s(self) -> float:
        """
        Return when the page sent its newest message, as a time on our clock.

        The first message counts as sent at its arrival. So the stamps of two
        pages, each with its own clock, never go back.
        """
        first_ms, arrival_s = self._first
        return arrival_s + (self.newest.time_ms - first_ms) / 1000

    async def close(self):
        if self.sender is not None:
            self.sender.cancel()
        await self.peer.close()


class Picture(VideoStreamTrack):
    """The newest picture, for one viewer. No new picture means no new frame."""

    def __init__(self):
        super().__init__()
        self._frame: Optional[VideoFrame] = None
        self._new = asyncio.Event()

    def show(self, frame: VideoFrame):
        self._frame = frame
        self._new.set()

    async def recv(self) -> VideoFrame:
        await self._new.wait()
        self._new.clear()
        return self._frame


class PageServer:
    """
    Serve the page, and pass its commands on.

    on_command(sent_s, speed, steer) gets each good command, with the time on
    the clock of this server. state() gives the dict that the page shows.
    config is the dict that the page reads once.
    """

    def __init__(self, folder: Path, config: dict, on_command, state,
                 clock: Callable[[], float] = time.monotonic):
        # colcon installs a link to each file, and aiohttp serves no links. Its option to
        # follow them also gives files outside the folder, so this takes the real folder.
        self._folder = (Path(folder) / 'index.html').resolve().parent
        self._config = config
        self._on_command = on_command
        self._state = state
        self._clock = clock
        self._session: Optional[Session] = None
        self._viewers = {}  # RTCPeerConnection -> Picture
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._runner: Optional[web.AppRunner] = None
        self.port: Optional[int] = None

    async def start(self, port: int):
        self._loop = asyncio.get_running_loop()
        app = web.Application(middlewares=[_own_page_only])
        app.router.add_get('/', self._index)
        app.router.add_get('/config', self._get_config)
        app.router.add_post('/session', self._post_session)
        app.router.add_post('/video', self._post_video)
        app.router.add_static('/', self._folder)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, HOST, port).start()
        self.port = self._runner.addresses[0][1]

    async def stop(self):
        if self._session is not None:
            await self._session.close()
        for peer in list(self._viewers):
            await peer.close()
        if self._runner is not None:
            await self._runner.cleanup()

    @property
    def watched(self) -> bool:
        """Whether a viewer wants the picture, so that nobody pays for it without one."""
        return bool(self._viewers)

    def show(self, frame: VideoFrame):
        """
        Send a picture to the viewers. Any thread can call this.

        The viewers share the frame, and each one encodes it in its own thread.
        So nobody may change it after this. An encoder that converted the
        colors itself crashed the process with two viewers.
        """
        frame = frame.reformat(format='yuv420p')
        frame.pts = int(time.monotonic() * VIDEO_CLOCK_HZ)
        frame.time_base = Fraction(1, VIDEO_CLOCK_HZ)
        self._loop.call_soon_threadsafe(self._share, frame)

    def _share(self, frame: VideoFrame):
        for picture in self._viewers.values():
            picture.show(frame)

    # ------------------------------------------------------------------
    async def _index(self, request):
        return web.FileResponse(self._folder / 'index.html')

    async def _get_config(self, request):
        return web.json_response(self._config)

    async def _post_session(self, request):
        try:
            fields = await request.json()
            offer = RTCSessionDescription(fields['sdp'], fields['type'])
            page = fields['page']
        except (ValueError, KeyError, TypeError) as error:
            raise web.HTTPBadRequest(text='Not a WebRTC offer') from error
        old = self._session
        # The same page can always come back after it lost the link.
        if old is not None and old.page != page and self._clock() - old.heard_s < SILENT_S:
            raise web.HTTPConflict(text='Another page has control')
        # Before the first await, so that two pages cannot both get it.
        session = self._session = Session(RTCPeerConnection(), page, self._clock)
        if old is not None:
            await old.close()

        @session.peer.on('datachannel')
        def opened(channel):
            if session.sender is not None:
                return
            session.sender = asyncio.ensure_future(self._send_state(session, channel))
            log.info('A page has the link')

            @channel.on('message')
            def message(text):
                self._receive(session, text)

        return web.json_response(await self._answer(session.peer, offer))

    async def _post_video(self, request):
        try:
            offer = RTCSessionDescription(await request.text(), 'offer')
        except ValueError as error:
            raise web.HTTPBadRequest(text='Not a WebRTC offer') from error
        peer, picture = RTCPeerConnection(), Picture()
        transport = peer.addTrack(picture).transport

        # aiortc still says connected after the other side closed. Its transport knows better.
        @peer.on('connectionstatechange')
        @transport.on('statechange')
        async def changed():
            if {peer.connectionState, transport.state} & {'failed', 'closed'}:
                self._viewers.pop(peer, None)
                await peer.close()

        answer = await self._answer(peer, offer)
        # The connection starts only after the answer.
        self._viewers[peer] = picture
        return web.Response(status=201, text=answer['sdp'], content_type='application/sdp')

    @staticmethod
    async def _answer(peer: RTCPeerConnection, offer: RTCSessionDescription) -> dict:
        try:
            await peer.setRemoteDescription(
                RTCSessionDescription(_wait_for_browser(offer.sdp), offer.type))
            await peer.setLocalDescription(await peer.createAnswer())
        except Exception as error:  # aiortc has no class of its own for a bad offer
            await peer.close()
            log.warning('Refused an offer: %r', error)
            raise web.HTTPBadRequest(text='This WebRTC offer does not work here') from error
        return {'sdp': peer.localDescription.sdp, 'type': peer.localDescription.type}

    def _receive(self, session: Session, text):
        # A page that lost the link to another one must not drive.
        if session is not self._session:
            return
        message = session.receive(text)
        if message is not None and message.speed is not None:
            self._on_command(session.sent_s(), message.speed, message.steer)

    async def _send_state(self, session: Session, channel):
        """Send the state, with what the page needs to measure the round trip."""
        while channel.readyState != 'closed':
            # The newest state counts. Do not queue behind an old one.
            if channel.readyState == 'open' and channel.bufferedAmount == 0:
                echo = None
                if session.newest is not None:
                    held_ms = (self._clock() - session.heard_s) * 1000
                    echo = {'t': session.newest.time_ms, 'held': held_ms}
                channel.send(json.dumps({**self._state(), 'echo': echo}))
            await asyncio.sleep(STATE_PERIOD_S)
