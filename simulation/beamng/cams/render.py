import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from beamng.cams.geometry import Z, fov_from_shift, fov_x_from_y, fov_y_from_x, image_shift_x, rot_z, unit
from beamng.cams.rig import State, poll_settled, setup_take
from beamng.drive.mcp import lua_string

FREEZE_CODE = ("local c = scenetree.findObject('clouds') if c then c:setField('windSpeed', 0, '0') "
               "for i = 0, 2 do c:setField('texSpeed', i, '0') end c:postApply() end "
               "local n = 0 for _, name in ipairs(scenetree.findClassObjects('ForestWindEmitter') or {}) do "
               "local w = scenetree.findObject(name) if w then w:setField('windEnabled', 0, '0') w:postApply() "
               "n = n + 1 end end return 'clouds ' .. tostring(c ~= nil) .. ', wind emitters ' .. n")
CLOUD_SEED = 14
VIEW_DIR = "/screenshots/lhr_cams"
FAR_CLIP_M = 2000
FOVTEST_SIZE = (1920, 1080)
FOVTEST_NOMINAL_DEG = 50.0
FOVTEST_YAW_DEG = 4.0
PLAIN_NAME = re.compile(r"[A-Za-z0-9_.-]+")
FILE_WAIT_TRIES = 400


def cloud_code(seed):
    return (f"core_environment.regenerateWeatherMap({int(seed)}) core_environment.setCloudWeatherOffsetKm(0, 0, 0) "
            "local o = core_environment.getCloudWeatherOffsetKm and core_environment.getCloudWeatherOffsetKm() "
            f"return 'seed {int(seed)}, offset ' .. tostring(o)")


def cloud_render_code(vrt):
    return (f"if CloudLayer then CloudLayer.vrtDownsampleFactor = {int(vrt)} "
            "CloudLayer.shadowLutUpdateGroupSize = 1 end "
            "return 'vrt ' .. tostring(CloudLayer and CloudLayer.vrtDownsampleFactor)")


def sun_code(az_deg, el_deg):
    return ("local s = scenetree.findObject('sunsky') if not s then return 'no sunsky' end "
            f"s:setField('elevation', 0, '{el_deg}') s:setField('azimuth', 0, '{az_deg}') s:postApply() "
            "return s:getField('elevation', 0) .. ' az ' .. s:getField('azimuth', 0)")


def parse_gfx(text):
    return [tuple(x.split("=")) for x in text.split(",")]


def gfx_code(text):
    kv = ", ".join(f"{k} = {lua_string(v)}" for k, v in parse_gfx(text))
    return (f"settings.setState({{{kv}}}) return settings.getValue('GraphicShadowsQuality') "
            ".. ' ' .. settings.getValue('GraphicLightingQuality') .. ' scalar ' .. "
            "tostring(VariableRegistry.get('$pref::Shadows::textureScalar'))")


def set_scene(backend, tod, sun_az, sun_el, cloud_seed, freeze, gfx, cloud_vrt, say=print):
    backend.bng.env.set_tod(tod)
    say("sun", backend._ge(sun_code(sun_az, sun_el)))
    if cloud_seed >= 0:
        say("clouds", backend._ge(cloud_code(cloud_seed)))
    # Fix the cloud map before the freeze, or the wind moves it again.
    if freeze:
        say("freeze", backend._ge(FREEZE_CODE))
    if gfx:
        say("gfx", backend._ge(gfx_code(gfx)))
    if cloud_vrt > 0:
        say("cloud render", backend._ge(cloud_render_code(cloud_vrt)))


def v3(x):
    return "vec3(%.6f, %.6f, %.6f)" % tuple(float(a) for a in x)


def view_file(sid, path):
    # The game's file system writes lower-case file names.
    return f"{sid}_{Path(path).stem}.png".lower()


def view_request(pos, d, up, W, H, fov_y_deg, near, file_name, view_name, copy_exposure=True):
    for name in (file_name, view_name):
        if not PLAIN_NAME.fullmatch(name):
            raise ValueError(f"{name!r} is not a plain name. Use only letters, digits, '_', '-' and '.'")
    return (f"local q = quatFromDir({v3(d)}, {v3(up)}) lhr_rv_done = nil "
            f"render_renderViews.takeScreenshot({{pos = {v3(pos)}, rot = q, "
            f"resolution = vec3({W}, {H}, 0), fov = {fov_y_deg:.4f}, nearPlane = {near}, "
            f"farClip = {FAR_CLIP_M}, filename = '{VIEW_DIR}/{file_name.lower()}', screenshotDelay = 0, "
            f"usePostEffects = true, copyMainViewExposure = {str(copy_exposure).lower()}, "
            f"renderViewName = '{view_name}'}}, "
            "function(ok) lhr_rv_done = ok end) return 'queued'")


def motion_blur_code(strength):
    return (f"local fx = scenetree.findObject('PostFxMotionBlur') if fx then fx:enable() "
            f"fx.strength = {float(strength)} end ")


MOTION_BLUR_OFF = "local fx = scenetree.findObject('PostFxMotionBlur') if fx then fx:disable() end return 'ok'"
MOTION_BLUR_STATE = ("local fx = scenetree.findObject('PostFxMotionBlur') "
                     "return fx and ('found, enabled ' .. tostring(fx:isEnabled())) or 'no PostFxMotionBlur'")


def wait_file(f, sleep=time.sleep):
    for _ in range(FILE_WAIT_TRIES):
        if f.exists() and f.stat().st_size > 0:
            return f
        sleep(0.01)
    raise FileNotFoundError(f"the game did not write {f}")


def png_to_jpg(png, path, quality, sleep=time.sleep):
    from PIL import Image
    wait_file(png, sleep)
    Image.open(png).convert("RGB").save(path, quality=quality)
    png.unlink()


def post_landed(post, png, path, sleep=time.sleep):
    return post(wait_file(png, sleep), path)


class ViewCapture:
    name = "view"

    def __init__(self, backend, userfolder, sid, W, H, fov_x, near, motion_blur=None, copy_exposure=True,
                 sleep=time.sleep):
        self.b, self.W, self.H, self.near, self.sid = backend, W, H, near, sid
        self.mb = motion_blur
        self.copy_exposure = copy_exposure
        self.sleep = sleep
        self.post = None
        self.fov = fov_y_from_x(fov_x, W, H)
        self.disk = Path(userfolder).expanduser() / "current" / "screenshots" / "lhr_cams"
        self.disk.mkdir(parents=True, exist_ok=True)
        backend._ge("extensions.load('render_renderViews') return 'ok'")

    def shoot(self, pos, d, up, path, pool, quality, fov_x=None):
        name = view_file(self.sid, path)
        png = self.disk / name
        fov = self.fov if fov_x is None else fov_y_from_x(fov_x, self.W, self.H)
        mb_on = "" if self.mb is None else motion_blur_code(self.mb)
        request = view_request(pos, d, up, self.W, self.H, fov, self.near, name, f"lhr_cams_{self.sid}",
                               self.copy_exposure)
        # A PNG that an earlier run left behind must not pass for this render.
        png.unlink(missing_ok=True)
        self.b._ge(mb_on + request)
        state = "nil"
        for _ in range(100000):
            state = self.b._ge("return tostring(lhr_rv_done)")
            if state != "nil":
                break
            self.sleep(0.004)
        if self.mb is not None:
            self.b._ge(MOTION_BLUR_OFF)
        if state != "true":
            raise RuntimeError(f"the render view of {name} failed: lhr_rv_done is {state}")
        if self.post:
            return pool.submit(post_landed, self.post, png, path, self.sleep)
        return pool.submit(png_to_jpg, png, path, quality, self.sleep)

    def close(self):
        pass


class SensorCapture:
    name = "sensor"

    def __init__(self, backend, bng, sid, W, H, fov_x, near, camera_cls=None, sleep=time.sleep):
        if camera_cls is None:
            from beamngpy.sensors import Camera as camera_cls
        self.sleep = sleep
        self.post = None
        self.cam = camera_cls(f"shot_{sid}", bng, None, requested_update_time=-1.0, pos=(0, 0, 200), dir=(1, 0, 0),
                              up=(0, 0, 1), resolution=(W, H), field_of_view_y=fov_y_from_x(fov_x, W, H),
                              near_far_planes=(near, float(FAR_CLIP_M)), is_render_annotations=False,
                              is_render_depth=False, is_static=True, is_dir_world_space=True)

    def shoot(self, pos, d, up, path, pool, quality, fov_x=None):
        self.cam.set_position(tuple(float(x) for x in pos), world_space=True)
        self.cam.set_direction(tuple(float(x) for x in d))
        self.cam.set_up(tuple(float(x) for x in up))
        rid = self.cam.send_ad_hoc_poll_request()
        for _ in range(50000):
            if self.cam.is_ad_hoc_poll_request_ready(rid):
                break
            self.sleep(0.002)
        img = self.cam.collect_ad_hoc_poll_request(rid)["colour"].convert("RGB")
        if self.post:
            return pool.submit(self.post, img, path)
        return pool.submit(img.save, path, quality=quality)

    def close(self):
        self.cam.remove()


def gray(path):
    from PIL import Image
    return np.asarray(Image.open(path).convert("L"), float)


def run_fovtest(args, open_backend, say=print, setup=setup_take, sleep=time.sleep):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    backend = open_backend(args)
    pool = ThreadPoolExecutor(2)
    W, H = FOVTEST_SIZE
    res = {}
    try:
        setup(backend, "fovtest", args.gains_file, args.settle_s)
        backend.advance(0.5)
        st = State(0.0, poll_settled(backend, {}, sleep=sleep), None)
        pos = st.p + Z * 3.0 - 8 * st.f
        # Both backends get the same number: the sensor as its vertical FOV, the view as its fov.
        fx_for_y = fov_x_from_y(FOVTEST_NOMINAL_DEG, W, H)
        for kind in ("sensor", "view"):
            if kind == "sensor":
                cap = SensorCapture(backend, backend.bng, "fov", W, H, fx_for_y, 0.1)
            else:
                cap = ViewCapture(backend, args.userfolder, "fov", W, H, fx_for_y, 0.1)
                cap.fov = FOVTEST_NOMINAL_DEG
            imgs = []
            for k, yaw in enumerate((0.0, FOVTEST_YAW_DEG)):
                d = rot_z(np.r_[st.f[:2], -0.05], math.radians(yaw))
                path = out / f"{kind}_{k}.jpg"
                cap.shoot(pos, unit(d), Z, path, pool, 95).result()
                imgs.append(path)
            cap.close()
            dx = image_shift_x(gray(imgs[0]), gray(imgs[1]))
            fx, fy = fov_from_shift(dx, FOVTEST_YAW_DEG, W, H)
            res[kind] = {"nominal": FOVTEST_NOMINAL_DEG, "shift_px": dx, "fov_x_deg": fx, "fov_y_deg": fy}
            say(kind, res[kind])
    finally:
        pool.shutdown(wait=True)
        backend.close()
    (out / "fovtest.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res
