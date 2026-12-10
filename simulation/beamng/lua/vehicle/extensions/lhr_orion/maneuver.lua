local M = {}

local csvlib = require('csvlib')

local abs, atan2, max, min = math.abs, math.atan2, math.max, math.min
local DEG = 180 / math.pi
local AV_TO_RPM = 9.549296596425384
local TAG = 'lhr_orion'

local STATE_CODES = {idle = 0, running = 1, done = 2, failed = 3}

local COLUMNS = {
  "t_s", "phase", "hold", "settled",
  "speed_mps", "vy_mps", "ax_mps2", "ay_mps2", "yaw_rate_radps",
  "handwheel_deg", "handwheel_cmd_deg", "steering_input",
  "roadwheel_fl_deg", "roadwheel_fr_deg",
  "throttle", "brake", "motor_rpm", "motor_torque_nm", "wheelspeed_mps",
  "x_m", "y_m", "z_m", "heading_rad", "roll_rad", "wheelbase_m",
}

local run = nil
local lastStatus = {state = "idle"}

local function findWheel(name)
  for i = 0, (wheels.wheelCount or 0) - 1 do
    local w = wheels.wheels[i]
    if w and w.name == name then return w end
  end
  return nil
end

-- ISO 8855 frame: forward, left (up x forward) and up, all unit vectors in world coordinates.
local function frame()
  local fx, fy, fz = obj:getDirectionVectorXYZ()
  local ux, uy, uz = obj:getDirectionVectorUpXYZ()
  return fx, fy, fz, uy * fz - uz * fy, uz * fx - ux * fz, ux * fy - uy * fx, ux, uy, uz
end

local function forwardLeft()
  local fx, fy, fz, lx, ly, lz = frame()
  return fx, fy, fz, lx, ly, lz
end

-- The chassis nodes that the generator lists in the lhr_orion_chassis section, with their masses.
-- The ref nodes are light and ring at the tread-pass frequency (16 times the wheel speed), so the
-- game's yaw rate and accelerometer, which follow them, alias into a 100 Hz log.
local function chassisNodes()
  local sec = v.data.lhr_orion_chassis
  local out = {}
  for _, n in ipairs(sec and sec.chassisNodes_nodes or {}) do
    local cid = type(n) == "table" and n.cid or n
    local m = v.data.nodes[cid] and v.data.nodes[cid].nodeWeight or 0
    if m > 0 then out[#out + 1] = {cid, m} end
  end
  return out
end

-- Velocity and yaw rate (about up, left turn positive) of the chassis nodes as one rigid body.
-- Other vehicles have no chassis section and use the game's values.
local function chassisMotion(ux, uy, uz)
  local ch = run.chassis
  if #ch == 0 then
    local vx, vy, vz = obj:getVelocityXYZ()
    return vx, vy, vz, -obj:getYawAngularVelocity()
  end
  local pos, vel = run.chPos, run.chVel
  local mt, px, py, pz, vx, vy, vz = 0, 0, 0, 0, 0, 0, 0
  for i = 1, #ch do
    local cid, m = ch[i][1], ch[i][2]
    local p, w = obj:getNodePosition(cid), obj:getNodeVelocityVector(cid)
    pos[i], vel[i] = p, w
    mt = mt + m
    px, py, pz = px + m * p.x, py + m * p.y, pz + m * p.z
    vx, vy, vz = vx + m * w.x, vy + m * w.y, vz + m * w.z
  end
  px, py, pz, vx, vy, vz = px / mt, py / mt, pz / mt, vx / mt, vy / mt, vz / mt
  local h, j = 0, 0
  for i = 1, #ch do
    local m = ch[i][2]
    local rx, ry, rz = pos[i].x - px, pos[i].y - py, pos[i].z - pz
    local dx, dy, dz = vel[i].x - vx, vel[i].y - vy, vel[i].z - vz
    local ru = rx * ux + ry * uy + rz * uz
    h = h + m * ((ry * dz - rz * dy) * ux + (rz * dx - rx * dz) * uy + (rx * dy - ry * dx) * uz)
    j = j + m * (rx * rx + ry * ry + rz * rz - ru * ru)
  end
  return vx, vy, vz, j > 0 and h / j or 0
end

-- Signed steer angle of one wheel, left positive, from its axle nodes.
local function wheelAngleDeg(w, fx, fy, fz, lx, ly, lz)
  if not w then return nil end
  local a = obj:getNodePosition(w.node2) - obj:getNodePosition(w.node1)
  local af = a.x * fx + a.y * fy + a.z * fz
  local al = a.x * lx + a.y * ly + a.z * lz
  if al < 0 then af, al = -af, -al end
  return atan2(-af, al) * DEG
end

-- Each log row holds means over its interval, so content above half the log rate cannot alias.
-- The steer angles are means too, so the step-response timing compares like with like.
local function resetWindow()
  run.acc = {n = 0, v = 0, vy = 0, r = 0, hw = 0, fl = 0, fr = 0, t0 = run.t,
    h = {{n = 0, x = 0, y = 0, z = 0}, {n = 0, x = 0, y = 0, z = 0}}}
end

local function accumulate(fx, fy, fz, lx, ly, lz)
  local a, c = run.acc, run.now
  a.n, a.v, a.vy, a.r = a.n + 1, a.v + c.v, a.vy + c.vy, a.r + c.r
  a.hw = a.hw + (electrics.values.steering or 0)
  a.fl = a.fl + (wheelAngleDeg(run.fl, fx, fy, fz, lx, ly, lz) or 0)
  a.fr = a.fr + (wheelAngleDeg(run.fr, fx, fy, fz, lx, ly, lz) or 0)
  -- Velocity means over the two halves give an acceleration with a triangle filter.
  local h = a.h[(run.t - a.t0) * 2 <= run.logDt and 1 or 2]
  h.n, h.x, h.y, h.z = h.n + 1, h.x + c.wx, h.y + c.wy, h.z + c.wz
end

local function motorState()
  local motors = run and run.motors
  if not motors or #motors == 0 then return nil, nil end
  local av, torque = 0, 0
  for _, m in ipairs(motors) do
    av = av + (m.outputAV1 or 0)
    torque = torque + (m.outputTorque1 or 0)
  end
  return av / #motors * AV_TO_RPM, torque
end

local function holdsSummary()
  local out = {}
  for i, h in ipairs(run.holds) do
    out[i] = {
      index = i, speed_mps = h.speed_mps, curvature_inv_m = h.curvature_inv_m,
      ay_target_mps2 = h.curvature_inv_m * h.speed_mps * h.speed_mps,
      result = h.result or "pending", t_start_s = h.tStartRel, t_end_s = h.tEnd,
    }
  end
  return out
end

local function writeStatus(message)
  if not run then return end
  lastStatus = {
    id = run.id, maneuver = run.p.maneuver, state = run.state, phase = run.phase,
    t_s = run.t - run.tZero, message = message or run.message or "",
    csv = run.csvPath, rows = run.rows, written = run.written or false, holds = holdsSummary(),
    wheelbase_m = run.wheelbase, steering_lock_deg = run.lock,
  }
  electrics.values.lhr_maneuver_state = STATE_CODES[run.state]
  if run.statusPath then
    jsonWriteFile(run.statusPath, lastStatus, true)
  end
end

local function releaseInputs()
  input.event("throttle", 0, FILTER_DIRECT)
  input.event("brake", 0, FILTER_DIRECT)
  input.event("steering", 0, FILTER_DIRECT)
end

local function finish(state, message)
  if not run or run.state ~= "running" then return end
  run.state = state
  run.message = message
  run.pendingWrite = true
  releaseInputs()
  log(state == "done" and 'I' or 'E', TAG, string.format("maneuver %s %s: %s", run.id, state, message))
end

local function enterPhase(name)
  run.phase = name
  run.tPhase = 0
end

local function speedCommand(target, v, dt)
  local sp = run.p.speed
  local stepMax = (sp.accel_limit_mps2 or 3) * dt
  run.speedRef = run.speedRef + clamp(target - run.speedRef, -stepMax, stepMax)
  local e = run.speedRef - v
  run.speedI = clamp(run.speedI + (sp.ki or 0.2) * e * dt, -1, 1)
  local u = clamp((sp.kp or 0.4) * e + run.speedI, -1, 1)
  run.throttle = max(u, 0)
  run.brake = min(max(-u, 0) * (sp.brake_gain or 1), 1)
end

local function curvatureHold(dt, v, r)
  local st = run.p.steer
  local h = run.holds[run.holdIndex]
  if not h then return 0 end
  local kappaRate = (st.ay_rate_mps3 or 10) / max(h.speed_mps * h.speed_mps, 1)
  local dk = h.curvature_inv_m - run.kappaRef
  run.kappaRef = run.kappaRef + clamp(dk, -kappaRate * dt, kappaRate * dt)
  local kappa = r / max(v, 1)
  local e = run.kappaRef - kappa
  run.steerI = run.steerI + (st.ki_deg_m_s or 400) * e * dt
  run.steerI = clamp(run.steerI, -run.maxHw, run.maxHw)
  local hw = clamp((st.kp_deg_m or 150) * e + run.steerI, -run.maxHw, run.maxHw)

  local a = min(dt / (st.filter_s or 0.3), 1)
  local ayKin = r * v
  run.ayF = run.ayF + a * (ayKin - run.ayF)
  local rPrev = run.rF
  run.rF = run.rF + a * (r - run.rF)
  run.rDotF = run.rDotF + a * ((run.rF - rPrev) / dt - run.rDotF)

  local tHold = run.t - h.tStart
  local ayTarget = h.curvature_inv_m * h.speed_mps * h.speed_mps
  local onTarget = abs(dk) < 1e-9
    and abs(run.ayF - ayTarget) < (st.ay_tolerance_mps2 or 0.1)
    and abs(v - h.speed_mps) < (st.speed_tolerance_mps or 0.2)
    and abs(run.rDotF) < (st.yaw_acc_tolerance_radps2 or 0.01)

  local nextHold = false
  if run.recording then
    if run.t - run.recordStart >= (st.record_s or 1.0) then
      h.result = "settled"
      nextHold = true
    end
  elseif onTarget then
    run.settledTime = run.settledTime + dt
    if run.settledTime >= (st.hold_s or 0.5) then
      run.recording = true
      run.recordStart = run.t
    end
  else
    run.settledTime = 0
    if tHold > (st.timeout_s or 30) then
      h.result = "unsettled"
      nextHold = true
    end
  end

  if nextHold then
    h.tEnd = run.t - run.tZero
    run.recording = false
    run.settledTime = 0
    local nextH = run.holds[run.holdIndex + 1]
    if not nextH or h.result ~= "settled" then
      finish("done", h.result == "settled" and "all holds ran" or ("hold " .. run.holdIndex .. " did not settle"))
    else
      if h.curvature_inv_m ~= 0 and nextH.speed_mps == h.speed_mps then
        run.steerI = run.steerI * nextH.curvature_inv_m / h.curvature_inv_m
      end
      run.holdIndex = run.holdIndex + 1
      nextH.tStart = run.t
      nextH.tStartRel = run.t - run.tZero
      run.speedTarget = nextH.speed_mps
    end
    writeStatus()
  end
  return hw
end

local function steerProfile(tm, dt, v, r)
  local st = run.p.steer
  local mode = st.mode or "none"
  if mode == "none" or tm < 0 then return 0 end
  if mode == "constant" then return st.amplitude_deg end
  if mode == "step" then
    local ts, rise = st.start_s or 0, max(st.rise_s or 0, 1e-6)
    if tm < ts then return 0 end
    return st.amplitude_deg * min((tm - ts) / rise, 1)
  end
  if mode == "sine" then
    local ts = st.start_s or 0
    if tm < ts then return 0 end
    return st.amplitude_deg * math.sin(2 * math.pi * st.freq_hz * (tm - ts))
  end
  if mode == "ramp" then
    local ts = st.start_s or 0
    if tm < ts then return 0 end
    local hw = (st.rate_degps or 0) * (tm - ts)
    local cap = min(st.max_deg or run.maxHw, run.maxHw)
    if abs(hw) >= cap then
      finish("done", "ramp reached its handwheel limit")
      return cap * (hw < 0 and -1 or 1)
    end
    if st.max_ay_mps2 and abs(r * v) >= st.max_ay_mps2 then
      finish("done", "ramp reached its lateral acceleration limit")
    end
    return hw
  end
  if mode == "curvature" then return curvatureHold(dt, v, r) end
  error("unknown steer mode " .. tostring(mode))
end

local function logRow(tm)
  local fx, fy, fz, lx, ly, lz = forwardLeft()
  local px, py, pz = obj:getPositionXYZ()
  local ev = electrics.values
  local roll = obj:getRollPitchYawRad()
  local rpm, torque = motorState()
  local a, c = run.acc, run.now
  local v, vy, r, hw = c.v, c.vy, c.r, ev.steering
  local fl, fr = wheelAngleDeg(run.fl, fx, fy, fz, lx, ly, lz), wheelAngleDeg(run.fr, fx, fy, fz, lx, ly, lz)
  if a.n > 0 then
    v, vy, r, hw = a.v / a.n, a.vy / a.n, a.r / a.n, a.hw / a.n
    if run.fl then fl = a.fl / a.n end
    if run.fr then fr = a.fr / a.n end
  end
  local ax, ay = 0, 0
  local h1, h2 = a.h[1], a.h[2]
  if h1.n > 0 and h2.n > 0 then
    local span = 0.5 * (h1.n + h2.n) * (run.t - a.t0) / a.n
    local dx, dy, dz = h2.x / h2.n - h1.x / h1.n, h2.y / h2.n - h1.y / h1.n, h2.z / h2.n - h1.z / h1.n
    ax = (dx * fx + dy * fy + dz * fz) / span
    ay = (dx * lx + dy * ly + dz * lz) / span
  end
  run.csv:add(
    tm, run.phase, run.holdIndex, run.recording and 1 or 0,
    v, vy, ax, ay, r,
    hw, run.hwCmd, ev.steering_input,
    fl, fr,
    ev.throttle, ev.brake, rpm, torque, ev.wheelspeed,
    px, py, pz, atan2(fy, fx), roll, run.wheelbase
  )
  run.rows = run.rows + 1
  resetWindow()
end

local function step(dt)
  run.t = run.t + dt
  run.tPhase = run.tPhase + dt
  local p = run.p
  local fx, fy, fz, lx, ly, lz, ux, uy, uz = frame()
  local wx, wy, wz, r = chassisMotion(ux, uy, uz)
  local v, vy = wx * fx + wy * fy + wz * fz, wx * lx + wy * ly + wz * lz
  run.now = {v = v, vy = vy, r = r, wx = wx, wy = wy, wz = wz}
  local full = p.throttle_mode == "full"

  if run.phase == "approach" then
    speedCommand(run.speedTarget, v, dt)
    if abs(run.speedRef - run.speedTarget) < 1e-9 and abs(v - run.speedTarget) < (p.speed.tolerance_mps or 0.2) then
      enterPhase("settle")
      run.tZero = run.t + (p.settle_s or 0)
      writeStatus()
    elseif run.tPhase > (p.speed.approach_timeout_s or 60) then
      finish("failed", "speed target not reached during approach")
      return
    end
  elseif run.phase == "settle" then
    if full then
      run.throttle, run.brake = 0, 0
    else
      speedCommand(run.speedTarget, v, dt)
    end
    if run.t >= run.tZero then
      enterPhase("maneuver")
      if p.steer.mode == "curvature" then
        run.holds[1].tStart = run.t
        run.holds[1].tStartRel = 0
      end
      writeStatus()
    end
  elseif run.phase == "maneuver" then
    if full then
      run.throttle, run.brake = 1, 0
      if v >= (p.end_speed_mps or 1e9) then
        finish("done", "end speed reached")
      end
    else
      speedCommand(run.speedTarget, v, dt)
    end
    if p.steer.mode == "curvature" and abs(vy) > (p.steer.max_sideslip_ratio or 0.35) * max(abs(v), 1) then
      run.holds[run.holdIndex].result = "aborted"
      finish("done", "sideslip limit exceeded in hold " .. run.holdIndex)
    end
    if run.t - run.tZero >= (p.duration_s or 1e9) then
      finish("done", "duration reached")
    end
  end
  if run.state ~= "running" then return end

  local tm = run.t - run.tZero
  if run.phase == "maneuver" then
    run.hwCmd = steerProfile(tm, dt, v, r)
  else
    run.hwCmd = 0
  end
  if run.state ~= "running" then return end

  input.event("steering", clamp(-run.hwCmd / run.lock, -1, 1), FILTER_DIRECT)
  input.event("throttle", run.throttle, FILTER_DIRECT)
  input.event("brake", run.brake, FILTER_DIRECT)

  if run.phase ~= "approach" then
    accumulate(fx, fy, fz, lx, ly, lz)
    while run.t >= run.nextLog do
      logRow(tm)
      run.nextLog = run.nextLog + run.logDt
    end
  else
    run.nextLog = run.t
    resetWindow()
  end
end

local function onPhysicsStep(dt)
  if not run or run.state ~= "running" then return end
  local ok, err = pcall(step, dt)
  if not ok then finish("failed", "error: " .. tostring(err)) end
end

local function updateGFX(dt)
  if not run or not run.pendingWrite then return end
  run.pendingWrite = false
  if run.rows > 0 and not writeFile(run.csvPath, run.csv:dump()) then
    run.state = "failed"
    run.message = "could not write " .. tostring(run.csvPath)
  end
  run.written = true
  writeStatus()
end

local function start(params)
  if type(params) ~= "table" then
    log('E', TAG, "start needs a parameter table")
    return "error: start needs a parameter table"
  end
  if run and run.state == "running" then
    if run.id == params.id then return "already running " .. tostring(params.id) end
    finish("failed", "replaced by " .. tostring(params.id))
    writeStatus()
  end
  run = {
    p = params, id = params.id, csvPath = params.csv, statusPath = params.status,
    state = "running", phase = "approach", message = "",
    t = 0, tPhase = 0, tZero = 0, rows = 0,
    logDt = 1 / (params.log_hz or 100), nextLog = 0,
    csv = csvlib.newCSV(unpack(COLUMNS)),
    speedI = 0, speedRef = 0, throttle = 0, brake = 0, hwCmd = 0,
    steerI = 0, kappaRef = 0, ayF = 0, rF = 0, rDotF = 0,
    holds = {}, holdIndex = 0, recording = false, settledTime = 0, recordStart = 0,
  }
  local missing = nil
  for _, key in ipairs({"id", "maneuver", "csv", "status", "speed", "steer"}) do
    if params[key] == nil then missing = key end
  end
  if missing then
    run.phase = "start"
    finish("failed", "missing parameter " .. missing)
    writeStatus()
    return "error: missing parameter " .. missing
  end

  run.fl, run.fr = findWheel("FL"), findWheel("FR")
  local rr = findWheel("RR")
  if run.fr and rr then run.wheelbase = obj:nodeLength(run.fr.node1, rr.node1) end
  run.lock = (v.data.input and v.data.input.steeringWheelLock) or params.steer_lock_deg
  if not run.lock or run.lock <= 0 then
    finish("failed", "steering wheel lock is unknown")
    writeStatus()
    return "error: steering wheel lock is unknown"
  end
  run.maxHw = min(run.lock, params.steer.max_handwheel_deg or run.lock)
  run.motors = powertrain.getDevicesByType("electricMotor")

  if params.steer.mode == "curvature" then
    for i, h in ipairs(params.steer.holds or {}) do
      run.holds[i] = {speed_mps = h.speed_mps, curvature_inv_m = h.curvature_inv_m}
    end
    if #run.holds == 0 then
      finish("failed", "curvature mode needs holds")
      writeStatus()
      return "error: curvature mode needs holds"
    end
    run.holdIndex = 1
    run.speedTarget = run.holds[1].speed_mps
  else
    run.speedTarget = params.speed.target_mps or 0
  end
  run.chassis, run.chPos, run.chVel = chassisNodes(), {}, {}
  local fx, fy, fz, _, _, _, ux, uy, uz = frame()
  local wx, wy, wz = chassisMotion(ux, uy, uz)
  run.speedRef = max(wx * fx + wy * fy + wz * fz, 0)

  if params.throttle_mode == "full" then
    enterPhase("settle")
    run.tZero = params.settle_s or 1
  end
  if params.arcade ~= false and controller.mainController and controller.mainController.setGearboxMode then
    controller.mainController.setGearboxMode('arcade')
  end
  input.event("parkingbrake", 0, FILTER_DIRECT)
  writeStatus("started")
  log('I', TAG, "maneuver " .. tostring(run.id) .. " started")
  return "started " .. tostring(run.id)
end

local function stop()
  finish("failed", "stopped")
  return lastStatus.state
end

local function status()
  return jsonEncode(lastStatus)
end

local function onReset()
  if run and run.state == "running" then
    finish("failed", "vehicle reset")
  end
end

local function onExtensionLoaded()
  enablePhysicsStepHook()
end

M.start = start
M.stop = stop
M.status = status
M.onPhysicsStep = onPhysicsStep
M.updateGFX = updateGFX
M.onReset = onReset
M.onExtensionLoaded = onExtensionLoaded

return M
