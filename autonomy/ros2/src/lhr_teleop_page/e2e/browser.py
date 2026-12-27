"""
Drive the real page in a real Chrome, with a wheel that a script moves. No ROS.

    PYTHONPATH=. python3 e2e/browser.py [--pictures FOLDER]

It checks what no other test can: that the page stops the commands when the
picture freezes, the wheel goes away or the link breaks. CI runs it in the job
"Teleop page". README.md says what it needs.
"""

import argparse
import asyncio
import base64
from contextlib import asynccontextmanager
import itertools
import json
from pathlib import Path
import shutil
import tempfile
import time
from unittest.mock import patch

from aiohttp import ClientSession
from aiortc import rtcrtpsender
from av import VideoFrame
from lhr_teleop_page.client import until
from lhr_teleop_page.server import PageServer
import numpy as np

WEB = Path(__file__).resolve().parents[1] / 'web'
CHROME = ('google-chrome', 'google-chrome-stable', 'chromium')
CONFIG = {'max_speed': 1.4, 'max_steer': 0.42, 'video': '/video'}

# A wheel like a real one: three axes that rest at 0, 1 and 1, and one key.
WHEEL = """
const wheel = {id: 'Test wheel', index: 0, connected: true, mapping: '', timestamp: 0,
               axes: [0, 1, 1], buttons: [{value: 0, pressed: false}]};
window.pads = [null, wheel];
window.move = (...axes) => { wheel.axes = axes; };
navigator.getGamepads = () => window.pads;
"""

# Headless Chrome shows its only tab all the time, so the script says that another one is in front.
SHOW = """
    Object.defineProperty(document, 'visibilityState', {value: '%s', configurable: true});
    document.dispatchEvent(new Event('visibilitychange'));
"""

# watched() then gives each title that the page had since this.
WATCH = """
    window.said = new Set();
    window.watch = setInterval(() => said.add(document.getElementById('title').textContent), 5);
    window.watched = () => { clearInterval(watch); return [...said].join(); };
"""


class Browser:
    """One headless Chrome, over its DevTools protocol."""

    def __init__(self, socket):
        self._socket = socket
        self._ids = itertools.count(1)
        self._answers = {}
        self.errors = []

    async def read(self):
        async for message in self._socket:
            fields = json.loads(message.data)
            if fields.get('method') == 'Runtime.exceptionThrown':
                self.errors.append(fields['params']['exceptionDetails'])
            elif 'id' in fields:
                self._answers.pop(fields['id']).set_result(fields)

    async def call(self, method, **params):
        number = next(self._ids)
        answer = self._answers[number] = asyncio.get_running_loop().create_future()
        await self._socket.send_json({'id': number, 'method': method, 'params': params})
        fields = await asyncio.wait_for(answer, 20)
        assert 'error' not in fields, fields
        return fields['result']

    async def run(self, script):
        result = await self.call(
            'Runtime.evaluate', expression=script, awaitPromise=True, returnByValue=True)
        assert 'exceptionDetails' not in result, result
        return result['result'].get('value')

    async def text(self, name):
        return await self.run(f"document.getElementById('{name}')?.textContent")

    async def title(self, words, seconds=10.0):
        """Wait until the page says these words."""
        end = time.monotonic() + seconds
        while (said := await self.text('title')) != words:
            assert time.monotonic() < end, f'The page says "{said}" and not "{words}"'
            await asyncio.sleep(0.05)

    async def click(self, name):
        # A person cannot click what they do not see.
        assert await self.run(f"document.getElementById('{name}').offsetParent !== null"), name
        await self.run(f"document.getElementById('{name}').click()")

    async def sweep(self, *axes):
        """Move the controls there and back, as a person does in the setup."""
        for each in (axes, (0, 1, 1)):
            await self.run(f'move({", ".join(map(str, each))})')
            await asyncio.sleep(0.15)

    async def picture(self, path):
        data = await self.call('Page.captureScreenshot', format='png')
        Path(path).write_bytes(base64.b64decode(data['data']))


async def debug_port(process, profile, output):
    """Wait until Chrome runs, and return the port of its DevTools."""
    begin, file = time.monotonic(), Path(profile, 'DevToolsActivePort')
    try:
        # The first start on a new machine is slow, because its disk cache is empty.
        await until(lambda: process.returncode is not None or (
            file.exists() and file.read_text().count('\n')), 90)
        assert process.returncode is None, f'It ended with {process.returncode}'
    except (TimeoutError, AssertionError) as error:
        said = output.read_text(errors='replace')[-3000:]
        raise RuntimeError(f'Chrome did not start. {error}. It said:\n{said}') from error
    print(f'Chrome started after {time.monotonic() - begin:.1f} s', flush=True)
    return file.read_text().split()[0]


@asynccontextmanager
async def chrome(url, size=(1440, 900)):
    program = next(filter(None, map(shutil.which, CHROME)), None)
    assert program, 'Install Chrome'
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        output = Path(profile, 'output.txt')
        with output.open('wb') as file:
            process = await asyncio.create_subprocess_exec(
                program, '--headless=new', '--no-sandbox', '--disable-gpu', '--no-first-run',
                '--remote-debugging-port=0', f'--user-data-dir={profile}',
                f'--window-size={size[0]},{size[1]}', '--hide-scrollbars', 'about:blank',
                stdout=file, stderr=asyncio.subprocess.STDOUT)
        reader = None
        try:
            port = await debug_port(process, profile, output)
            async with ClientSession() as http:
                async with http.get(f'http://127.0.0.1:{port}/json') as response:
                    tabs = await response.json()
                target = next(tab for tab in tabs if tab['type'] == 'page')
                async with http.ws_connect(
                        target['webSocketDebuggerUrl'], max_msg_size=0) as socket:
                    browser = Browser(socket)
                    reader = asyncio.ensure_future(browser.read())
                    await browser.call('Runtime.enable')
                    await browser.call('Page.enable')
                    await browser.call('Emulation.setDeviceMetricsOverride', width=size[0],
                                       height=size[1], deviceScaleFactor=1, mobile=False)
                    await browser.call('Page.addScriptToEvaluateOnNewDocument', source=WHEEL)
                    await browser.call('Page.navigate', url=url)
                    yield browser
        finally:
            if reader:
                reader.cancel()
            if process.returncode is None:
                process.terminate()
                await process.wait()


class FakeCar:
    """What teleop_page has in ROS: the state, the commands and the camera."""

    def __init__(self):
        self.state = {'mission': 'READY', 'selected': 'teleop', 'bridge': 'WAITING',
                      'fault': 'NONE', 'speed': 0.0, 'steer': 0.0}
        self.commands = []  # (arrival, speed, steer)
        self.camera = True
        self.late = 0.0  # s, how long a picture waits before it leaves
        self.slow = 0.0  # s, how long a message of the page waits before it arrives
        self.channel = None
        self.server = None

    async def start(self, port=0):
        self.server = PageServer(
            WEB, CONFIG,
            lambda _, speed, steer: self.commands.append((time.monotonic(), speed, steer)),
            lambda: self.state)
        share, loop = self.server._share, asyncio.get_running_loop()
        self.server._share = lambda frame: loop.call_later(self.late, share, frame)
        receive, send_state = self.server._receive, self.server._send_state
        self.server._receive = lambda *message: loop.call_later(self.slow, receive, *message)

        def send(session, channel):
            self.channel = channel
            return send_state(session, channel)
        self.server._send_state = send
        await self.server.start(port)

    async def film(self):
        pixels = np.zeros((360, 640, 3), np.uint8)
        for value in itertools.count():
            pixels[:] = value % 256
            if self.camera:
                self.server.show(VideoFrame.from_ndarray(pixels, format='rgb24'))
            await asyncio.sleep(1 / 30)

    def last(self):
        return self.commands[-1][1:] if self.commands else None

    async def silence(self, since):
        """Wait for the end of the commands. Return how long after since the car got its stop."""
        await until(lambda: self.commands and time.monotonic() - self.commands[-1][0] > 0.4, 5)
        assert self.last()[0] == 0, f'The last command is {self.last()}'
        stop = next(at for at, speed, _ in self.commands if at >= since and speed == 0)
        return stop - since


async def set_up(page):
    await page.title('New wheel')
    await page.click('control')
    # A step that shows nothing is refused.
    await page.click('next')
    assert 'Nothing moved' in await page.text('error')
    for axes in ((-0.5, 1, 1), (0.5, 1, 1), (0, -1, 1), (0, 1, -1)):
        await page.sweep(*axes)
        asked = await page.text('ask')
        await page.click('next')
        assert (error := await page.text('error')) == '', f'{asked}: {error}'


async def check_pedals(page):
    await page.title('Check the pedals')
    await page.sweep(0, -1, 1)
    await page.sweep(0, 1, -1)


async def take(page, car):
    """Take control, and drive with half of the pedal and a quarter to the left."""
    await page.title('Ready to drive')
    await page.click('control')
    await page.title('Wait for the go')
    car.state.update(mission='DRIVING', bridge='DRIVING', speed=0.7, steer=0.1)
    await page.run('move(-0.125, 0, 1)')
    await page.title('Driving')
    await until(lambda: car.last() is not None and car.last()[0] > 0)


async def scenario(pictures):
    results = []

    def note(what, seconds):
        results.append((what, seconds))
        print(f'{what}: stop after {seconds * 1000:.0f} ms')

    async def shot(name):
        if pictures:
            Path(pictures).mkdir(parents=True, exist_ok=True)
            await page.picture(Path(pictures, f'{name}.png'))

    car = FakeCar()
    await car.start()
    film = asyncio.ensure_future(car.film())
    url = f'http://localhost:{car.server.port}/'
    async with chrome(url) as page:
        await set_up(page)
        await check_pedals(page)
        await shot('ready')
        assert not car.commands, 'Nobody took control yet'
        await take(page, car)
        assert abs(car.last()[0] - 0.7) < 0.01 and abs(car.last()[1] - 0.105) < 0.001
        await asyncio.sleep(2)
        gaps = np.diff([at for at, _, _ in car.commands[-50:]])
        print(f'commands each {gaps.mean() * 1000:.0f} ms, longest gap {gaps.max() * 1000:.0f} ms')
        assert gaps.mean() < 0.05 and gaps.max() < 0.25
        await shot('driving')
        # A command that gets lost or comes late must not hold up the next one.
        assert (car.channel.ordered, car.channel.maxRetransmits) == (False, 0)

        await page.run('move(-0.125, 0, 0.5)')
        start = time.monotonic()
        await until(lambda: car.last()[0] == 0)
        note('The brake pedal', time.monotonic() - start)
        await page.run('move(-0.125, 0, 1)')
        await until(lambda: car.last()[0] > 0)

        car.camera, start = False, time.monotonic()
        note('The camera stops', await car.silence(start))
        await shot('no-picture')
        # After 5 s, the page connects the video again. Chrome shows a frame for that, and it
        # is no picture of the car.
        await page.run(WATCH)
        count = len(car.commands)
        await asyncio.sleep(9)
        assert await page.run('watched()') == 'Picture stopped'
        # The operator looks at the picture, so the reason must stay there.
        assert await page.run("document.getElementById('alarm').offsetParent !== null")
        assert len(car.commands) == count
        car.camera = True
        # The same control goes on. teleop_bridge then waits for the released pedal.
        await until(lambda: car.last()[0] > 0)

        # The link is too slow. The pictures never stop, but each one waits longer.
        await page.run(WATCH)
        for late in np.arange(0.05, 1.05, 0.05):
            if late < 0.5:
                start = time.monotonic()
            car.late = late
            await asyncio.sleep(0.1)
        note('The picture is late', await car.silence(start))
        await shot('late-picture')
        assert await page.run('watched()') == 'Driving,Picture is late'
        car.late = 0.0
        await until(lambda: car.last()[0] > 0)

        # The picture is good, but the commands need too long.
        start = time.monotonic()
        for car.slow in np.arange(0.05, 0.8, 0.05):
            await asyncio.sleep(0.1)
        await car.silence(start)
        assert await page.text('title') == 'Link is too slow'
        car.slow = 0.0
        await until(lambda: car.last()[0] > 0)

        start = time.monotonic()
        await page.click('control')
        note('Stop and release', await car.silence(start))
        car.state.update(mission='READY', bridge='WAITING')
        await page.run('move(0, 1, 1)')
        await take(page, car)

        start = time.monotonic()
        await page.run('window.pads = [null, null]')
        note('The wheel goes away', await car.silence(start))
        assert await page.text('title') == 'No wheel'
        await page.run('window.pads = [null, {...wheel}]')
        await asyncio.sleep(0.5)
        assert car.last()[0] == 0, 'The page must not take control by itself'
        await page.run('window.move = (...axes) => { pads[1].axes = axes; }')
        await page.run('move(0, 1, 1)')
        car.state.update(mission='READY', bridge='WAITING')
        await check_pedals(page)
        await take(page, car)

        start = time.monotonic()
        await page.run("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
        note('Escape', await car.silence(start))
        car.state.update(mission='READY', bridge='WAITING')
        await page.run('move(0, 1, 1)')
        await take(page, car)

        start = time.monotonic()
        await page.run(SHOW % 'hidden')
        note('Another tab hides the page', await car.silence(start))
        assert await page.text('title') == 'Page is hidden'
        car.state.update(mission='READY', bridge='WAITING')
        await page.run('move(0, 1, 1)')
        await page.run(SHOW % 'visible')
        # take() waits for the page to offer the control: it must not come back by itself.
        await take(page, car)
        # The browser slows the timers of a hidden page. Here they stop, and the car must stop too.
        await page.run('for (let id = 1; id < 100000; id++) clearTimeout(id)')
        start = time.monotonic()
        await page.run(SHOW % 'hidden')
        note('Another tab hides the page, without timers', await car.silence(start))
        car.state.update(mission='READY', bridge='WAITING')
        await page.call('Page.reload')
        await page.title('Check the pedals', 20)
        await check_pedals(page)
        await take(page, car)

        # The computer of the car starts again. The page comes back by itself, but not the control.
        port = car.server.port
        await car.server.stop()
        await page.title('No link to the car')
        await shot('no-link')
        count = len(car.commands)
        await asyncio.sleep(1)
        car.state.update(mission='READY', bridge='WAITING')
        await car.start(port)
        await page.title('Ready to drive', 20)
        assert len(car.commands) == count
        await page.run('move(0, 1, 1)')
        await take(page, car)

        car.state.update(mission='EMERGENCY', fault='CMD_STALE', speed=0.0)
        await page.title('Emergency stop')
        await shot('emergency')
        assert not page.errors, page.errors

        async with chrome(url) as other:
            await other.title('Another page has control')
            await until(lambda: car.last()[0] > 0)

        # The wheel is known now, but its pedals can be new.
        car.state.update(mission='READY', bridge='WAITING')
        await page.call('Page.reload')
        await page.title('Check the pedals', 20)
        assert not page.errors, page.errors
    film.cancel()
    await car.server.stop()
    # The page sees a frozen picture after 0.5 s. Everything else stops the car at once.
    pictures_end = ('The camera stops', 'The picture is late')
    for what, seconds in results:
        assert seconds < (0.9 if what in pictures_end else 0.3), what
    print('OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('--pictures', help='write pictures of the page to this folder')
    # The times of the pictures start at a random value for each connection. Here each start is
    # hours before the last one. A page that compares the two calls each new picture late.
    starts = itertools.count(1)
    with patch.object(rtcrtpsender, 'random32', lambda: -next(starts) * 2 ** 28 % 2 ** 32):
        asyncio.run(asyncio.wait_for(scenario(parser.parse_args().pictures), 240))
