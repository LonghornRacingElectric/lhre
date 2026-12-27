"""The server against a real WebRTC client: who drives, which command counts, the picture."""

import asyncio
from pathlib import Path
import time

from aiohttp import ClientConnectorError, ClientSession
from av import VideoFrame
from lhr_teleop_page.client import PageClient, until
from lhr_teleop_page.server import PageServer, Picture
import numpy as np
import pytest
from yarl import URL

WEB = Path(__file__).parents[1] / 'web'


class Car:
    """A server on a free port, and what it passes on."""

    def __init__(self):
        self.commands = []
        self.server = PageServer(
            WEB, {'max_speed': 1.4}, lambda *command: self.commands.append(command),
            lambda: {'mission': 'READY'})
        self.pages = []

    def page(self, name='a'):
        self.pages.append(PageClient(self.server.port, name))
        return self.pages[-1]


def with_car(test):
    """Run the coroutine with a car, and close everything after it."""
    def run():
        async def body():
            car = Car()
            await car.server.start(0)
            try:
                await asyncio.wait_for(test(car), 60)
            finally:
                for page in car.pages:
                    await page.close()
                await car.server.stop()
        asyncio.run(body())
    run.__name__, run.__doc__ = test.__name__, test.__doc__
    return run


@with_car
async def test_a_command_arrives_and_the_state_comes_back(car):
    page = car.page()
    assert await page.connect() == 200
    page.send(1000, 0.7, -0.1)
    await until(lambda: car.commands)
    assert car.commands[0][1:] == (0.7, -0.1)
    await until(lambda: page.states and page.states[-1]['echo'])
    state = page.states[-1]
    assert state['mission'] == 'READY' and state['echo']['t'] == 1000
    # The page takes this time off the round trip.
    begin = time.monotonic()
    await asyncio.sleep(0.5)
    page.states.clear()
    await until(lambda: page.states)
    held = page.states[-1]['echo']['held'] - state['echo']['held']
    assert 400 < held < (time.monotonic() - begin) * 1000 + 100


@with_car
async def test_only_newer_messages_count(car):
    page = car.page()
    await page.connect()
    # The third is late, and the fourth is a copy.
    for message in (
            (1000, 0.1, 0), (1050, 0.2, 0), (1020, 0.9, 0), (1050, 0.9, 0), (1100, 0.3, 0)):
        page.send(*message)
    await until(lambda: len(car.commands) >= 3)
    await asyncio.sleep(0.2)
    assert [speed for _, speed, _ in car.commands] == [0.1, 0.2, 0.3]
    # The times keep the distance that they had on the clock of the page.
    first, second, third = (sent for sent, _, _ in car.commands)
    assert (second - first, third - first) == pytest.approx((0.05, 0.1))


@with_car
async def test_a_sign_of_life_and_a_bad_message_are_no_commands(car):
    page = car.page()
    await page.connect()
    page.send(1000)
    page.channel.send('nonsense')
    page.channel.send(b'\xff\x00')
    page.send(1010, float('nan'), 0)
    page.send(1020, 0.5, 0)
    await until(lambda: car.commands)
    assert [speed for _, speed, _ in car.commands] == [0.5]


@with_car
async def test_a_second_page_waits_until_the_first_one_is_silent(car):
    first, second = car.page('first'), car.page('second')
    assert await first.connect() == 200
    first.send(1000, 0.5, 0)
    await until(lambda: car.commands)
    old = car.server._session
    assert await second.connect() == 409
    # It keeps the link for as long as it sends.
    for time_ms in range(1100, 3500, 100):
        first.send(time_ms)
        await asyncio.sleep(0.1)
    assert await second.connect() == 409
    # The first one lost its link and did not close anything.
    await asyncio.sleep(2.1)
    assert await second.connect() == 200
    # The clock of the second page is far behind.
    second.send(5, 0.6, 0)
    await until(lambda: len(car.commands) == 2)
    assert car.commands[1][0] > car.commands[0][0]
    # The first one comes back too late.
    await until(lambda: first.channel.readyState == 'closed')
    car.server._receive(old, '{"t": 9000, "speed": 1, "steer": 0}')
    assert len(car.commands) == 2
    assert await first.connect() == 409


@with_car
async def test_the_same_page_comes_back_at_once(car):
    page = car.page()
    await page.connect()
    page.send(1000, 0.5, 0)
    await until(lambda: car.commands)
    assert await page.connect() == 200
    page.send(1500, 0.6, 0)
    await until(lambda: len(car.commands) == 2)


@with_car
async def test_the_picture_stops_when_the_camera_stops(car):
    page = car.page()
    assert not car.server.watched
    viewer = await page.watch()
    assert car.server.watched
    pixels = np.zeros((90, 160, 3), np.uint8)
    for value in range(200):
        pixels[:] = value
        car.server.show(VideoFrame.from_ndarray(pixels, format='rgb24'))
        await asyncio.sleep(0.03)
        if page.frames >= 20:
            break
    assert page.frames >= 20 and page.size == (160, 90)
    await asyncio.sleep(0.5)
    shown = page.frames
    await asyncio.sleep(1)
    assert page.frames == shown
    # The camera node must not work for a page that is gone.
    await viewer.close()
    await until(lambda: not car.server.watched)


def test_each_picture_goes_out_once():
    async def test():
        picture = Picture()
        frame = VideoFrame(64, 48, 'yuv420p')
        picture.show(frame)
        assert await picture.recv() is frame
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(picture.recv(), 0.1)
    asyncio.run(test())


@with_car
async def test_a_state_does_not_wait_behind_an_old_one(car):
    class Channel:
        readyState, bufferedAmount, sent = 'open', 100, 0  # noqa: N815

        def send(self, _):
            self.sent += 1

    page, channel = car.page(), Channel()
    await page.connect()
    sender = asyncio.ensure_future(car.server._send_state(car.server._session, channel))
    await asyncio.sleep(0.3)
    assert channel.sent == 0
    channel.bufferedAmount = 0
    await until(lambda: channel.sent)
    channel.readyState = 'closed'
    await asyncio.wait_for(sender, 1)


@with_car
async def test_several_viewers_at_once(car):
    """Their encoders run in threads and share each picture. That crashed the process once."""
    pages = [car.page(str(number)) for number in range(4)]
    for page in pages:
        await page.watch()
    pixels = np.zeros((360, 640, 3), np.uint8)
    for value in range(150):
        pixels[:] = value
        car.server.show(VideoFrame.from_ndarray(pixels, format='rgb24'))
        await asyncio.sleep(0.02)
    assert all(page.frames >= 50 for page in pages), [page.frames for page in pages]


@with_car
async def test_only_this_computer_reaches_the_server(car):
    async with ClientSession() as http:
        for name in ('localhost', '127.0.0.1'):
            async with http.get(f'http://{name}:{car.server.port}/config') as response:
                assert response.status == 200
        # A second address of this computer stands for its address in the network.
        with pytest.raises(ClientConnectorError):
            await http.get(f'http://127.0.0.2:{car.server.port}/config')


@with_car
async def test_another_web_page_gets_nothing(car):
    page = car.page()
    offer = {'json': {'sdp': None, 'type': 'offer', 'page': 'x'}}
    port = car.server.port
    for headers in ({'Origin': 'https://example.com'}, {'Host': f'example.com:{port}'},
                    {'Origin': 'null'}, {'Origin': f'http://localhost:{port + 1}'}):
        assert (await page.post('/session', headers, **offer))[0] == 403
        assert (await page.post('/video', headers, data=''))[0] == 403
    # From its own page, only the offer is wrong.
    own = {'Origin': f'http://localhost:{port}'}
    assert (await page.post('/session', own, **offer))[0] == 400


@pytest.mark.parametrize('body', [
    b'', b'[]', b'{}', b'{"sdp": "x", "type": "offer"}',
    b'{"sdp": 1, "type": "offer", "page": "x"}',
    b'{"sdp": "x", "type": "other", "page": "x"}'])
def test_a_bad_offer_is_refused_and_the_next_page_connects(body):
    @with_car
    async def test(car):
        page = car.page('x')
        status, _ = await page.post('/session', data=body)
        assert status == 400
        assert (await page.post('/video', data=body))[0] == 400
        assert not car.server.watched
        assert await page.connect() == 200
    test()


@with_car
async def test_the_page_is_never_an_old_copy(car):
    async with ClientSession() as http:
        for path in ('/', '/app.js', '/style.css', '/fonts/Montserrat-Bold.woff2', '/config'):
            async with http.get(f'http://localhost:{car.server.port}{path}') as response:
                assert response.status == 200, path
                assert response.headers['Cache-Control'] == 'no-store'


def test_an_installed_page_has_all_its_files(tmp_path):
    """The build makes a link to each file, and aiohttp gives 404 for a link."""
    for name in ('index.html', 'app.js'):
        (tmp_path / name).symlink_to(WEB / name)

    async def test():
        server = PageServer(tmp_path, {}, None, dict)
        await server.start(0)
        async with ClientSession() as http:
            for path in ('/', '/app.js'):
                async with http.get(f'http://localhost:{server.port}{path}') as response:
                    assert response.status == 200, path
            outside = URL(f'http://localhost:{server.port}/../setup.py', encoded=True)
            async with http.get(outside) as response:
                assert response.status in (403, 404)
        await server.stop()
    asyncio.run(test())


def test_a_port_that_is_in_use_is_an_error():
    @with_car
    async def test(car):
        other = PageServer(WEB, {}, None, dict)
        with pytest.raises(OSError):
            await other.start(car.server.port)
        await other.stop()
    test()
