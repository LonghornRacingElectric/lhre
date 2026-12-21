-- The driver model's arms and head. The hands are props with the steering wheel's own node frame and value, so they
-- turn with the wheel. The arm props take their pose from tables that the generator solves for each handwheel angle
-- (generator/driver_pose.py). The head leans out and looks into the turn. Props only: no node, no force.
local M = {}
M.type = "auxiliary"

local exp, floor, asin, atan2, sin, cos, tanh, rad = math.exp, math.floor, math.asin, math.atan2, math.sin, math.cos,
  math.tanh, math.rad

local cfg = {}
local arms = {}
local head = nil
local steerHydro = nil
local lock = 0
local filt = {yawRate = 0, lateral = 0}
local lerp = {}
M.lean = {roll = 0, yaw = 0}

local function findProp(func)
  local props = v.data.props
  if not props then return nil end
  for i = 0, tableSizeC(props) - 1 do
    if props[i].func == func then return props[i] end
  end
  return nil
end

local function find()
  arms = {}
  for _, a in ipairs(cfg.arms or {}) do
    local upper, fore = findProp(a.upper), findProp(a.fore)
    if upper and fore and a.rows and #a.rows > 1 then
      arms[#arms + 1] = {upper = upper, fore = fore, rows = a.rows}
    end
  end
  head = cfg.head and findProp(cfg.head.func) or nil
  -- hydros.updateGFX writes electrics.values.steering after the controllers, from the last steering hydro.
  steerHydro = nil
  for _, h in ipairs(hydros.hydros or {}) do
    if h.inputSource == "steering_input" then steerHydro = h end
  end
  lock = (v.data.input and v.data.input.steeringWheelLock) or cfg.steeringLockDeg or 0
end

-- The handwheel angle of this frame, in degrees, as hydros.updateGFX will write it. So the arms and the hands, which
-- take electrics.values.steering, show the same frame.
local function steeringAngle()
  local h = steerHydro
  if h and h.state and h.center and h.invMultOut and h.invMultIn then
    local d = h.state - h.center
    return -d * (d > 0 and h.invMultOut or h.invMultIn) * lock
  end
  return electrics.values.steering or 0
end

local function place(prop, x, y, z, tx, ty, tz)
  local r, t = prop.rotation, prop.translation
  r.x, r.y, r.z = x, y, z
  t.x, t.y, t.z = tx, ty, tz
  electrics.values[prop.func] = 1
end

-- Row-major 3x3 turn about a unit axis, as driver_pose.axis_rotation.
local function axisRotation(ax, angle)
  local x, y, z = ax[1], ax[2], ax[3]
  local c, s = cos(angle), sin(angle)
  local k = 1 - c
  return {c + x * x * k, x * y * k - z * s, x * z * k + y * s,
          y * x * k + z * s, c + y * y * k, y * z * k - x * s,
          z * x * k - y * s, z * y * k + x * s, c + z * z * k}
end

local function mul(a, b)
  local m = {}
  for r = 0, 2 do
    for c = 1, 3 do
      m[r * 3 + c] = a[r * 3 + 1] * b[c] + a[r * 3 + 2] * b[3 + c] + a[r * 3 + 3] * b[6 + c]
    end
  end
  return m
end

-- The prop rotation for a turn in the prop's mesh axes: BeamNG turns a prop by Ry Rz Rx, as driver_pose.prop_euler.
local function propEuler(m)
  local s = m[4]
  if s > 1 then s = 1 elseif s < -1 then s = -1 end
  return atan2(-m[6], m[5]), atan2(-m[7], m[1]), asin(s)
end

-- Row-major 3x3 turn of a quaternion (w, x, y, z), as driver_pose.matrix_from_quat.
local function quatMatrix(w, x, y, z)
  local n = math.sqrt(w * w + x * x + y * y + z * z)
  w, x, y, z = w / n, x / n, y / n, z / n
  return {1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
          2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
          2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)}
end

-- Linear between the two rows round the angle, held at the ends, as driver_pose.interpolate. Each row holds the
-- quaternion and the translation of the upper arm, then of the forearm.
local function poseArm(arm, theta)
  local rows = arm.rows
  local n = #rows
  local first, step = rows[1][1], rows[2][1] - rows[1][1]
  local t = (theta - first) / step
  local i = floor(t)
  if i < 0 then i = 0 elseif i > n - 2 then i = n - 2 end
  local a = t - i
  if a < 0 then a = 0 elseif a > 1 then a = 1 end
  local r0, r1 = rows[i + 1], rows[i + 2]
  for k = 2, 15 do
    lerp[k] = r0[k] + a * (r1[k] - r0[k])
  end
  local x, y, z = propEuler(quatMatrix(lerp[2], lerp[3], lerp[4], lerp[5]))
  place(arm.upper, x, y, z, lerp[6], lerp[7], lerp[8])
  x, y, z = propEuler(quatMatrix(lerp[9], lerp[10], lerp[11], lerp[12]))
  place(arm.fore, x, y, z, lerp[13], lerp[14], lerp[15])
end

local function softLimit(x, limit)
  return limit * tanh(x / limit)
end

-- The head lean, as driver_pose.HeadLean. In a steady turn the lateral acceleration is the yaw rate times the speed.
-- It does not ring as the accelerometer on the light ref nodes does.
local function poseHead(dt)
  local h = cfg.head
  local yawRate = -obj:getYawAngularVelocity()
  local vx, vy, vz = obj:getVelocityXYZ()
  local fx, fy, fz = obj:getDirectionVectorXYZ()
  local speed = vx * fx + vy * fy + vz * fz
  local a = 1 - exp(-dt / h.tauS)
  filt.yawRate = filt.yawRate + a * (yawRate - filt.yawRate)
  filt.lateral = filt.lateral + a * (yawRate * speed - filt.lateral)
  local roll = softLimit(rad(h.rollDegPerMps2) * filt.lateral, rad(h.rollMaxDeg))
  local yaw = softLimit(rad(h.yawDegPerRadps) * filt.yawRate, rad(h.yawMaxDeg))
  local x, y, z = propEuler(mul(axisRotation(h.rollAxis, roll), axisRotation(h.neckAxis, yaw)))
  place(head, x, y, z, 0, 0, 0)
  M.lean.roll, M.lean.yaw = roll, yaw
end

local function updateGFX(dt)
  -- With the game paused, dt is 0 and the driver holds still.
  if dt <= 0 then return end
  if not arms[1] and not head then find() end
  local theta = steeringAngle()
  for _, arm in ipairs(arms) do
    poseArm(arm, theta)
  end
  if head then poseHead(dt) end
  M.theta = theta
end

local function reset()
  filt.yawRate, filt.lateral = 0, 0
  M.lean.roll, M.lean.yaw = 0, 0
end

local function init(jbeamData)
  cfg = jbeamData or {}
  arms, head, steerHydro = {}, nil, nil
  reset()
end

local function initLastStage()
  find()
end

M.init = init
M.initLastStage = initLastStage
M.reset = reset
M.updateGFX = updateGFX

return M
