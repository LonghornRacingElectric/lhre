"""Put BeamNG.drive's free camera at a solved photo pose."""
import re

from beamng import paths

REF = re.compile(r'\["ref",\s*(-?[\d.]+),\s*(-?[\d.]+),\s*(-?[\d.]+)')


def default_jbeam():
    return paths.default_mod_dir() / "vehicles" / paths.VEHICLE / f"{paths.VEHICLE}.jbeam"


def ref_node(jbeam_text):
    """The ref node in JBeam coordinates (x left, y rearward, z up, in m from the origin under the front axle).

    The game's vehicle position is the ref node, not the origin of the mesh frame.
    """
    m = REF.search(jbeam_text)
    if not m:
        raise ValueError("the JBeam has no ref node")
    return tuple(float(v) for v in m.groups())


def camera_lua(pose, ref):
    """Lua for the game engine that sets the free camera to the pose, with the photo's roll and vertical field of view.

    The car frame comes from the vehicle's direction vector and position, so the car may stand anywhere on the level.
    """
    _, ref_back_m, ref_up_m = ref
    (px, py, pz), (fx, fy, fz), (ux, uy, uz) = pose["pos"], pose["fwd"], pose["up"]
    fov_deg = pose["vfov_deg"]
    return f"""
local v = be:getPlayerVehicle(0)
local fwd = v:getDirectionVector()
fwd.z = 0
fwd = fwd:normalized()
local left = vec3(0, 0, 1):cross(fwd)
local o = v:getPosition() + fwd * ({ref_back_m}) - vec3(0, 0, {ref_up_m})
local function car(x, y, z) return fwd * x + left * y + vec3(0, 0, z) end
core_camera.setByName(0, 'free')
core_camera.globalCameraFunction('free', 'setPosition', o + car({px}, {py}, {pz}))
core_camera.globalCameraFunction('free', 'setRotation',
  quatFromDir(car({fx}, {fy}, {fz}):normalized(), car({ux}, {uy}, {uz}):normalized()))
core_camera.globalCameraFunction('free', 'setFOV', {fov_deg})
return 'ok'
"""
