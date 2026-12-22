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

local WHEELS = {"FL", "FR", "RL", "RR"}
local UPRIGHT = {"uo", "lo", "to", "ub", "ax1", "ax2"}
-- Per-wheel columns for the abuse runs: upright steer angle (interval mean and largest magnitude), hub toe and
-- camber against the axle line, the highest wheel-centre height in the interval, and an upright inversion flag.
local WHEEL_COLUMNS = {"steer_%s_deg", "steer_%s_absmax_deg", "hubtoe_%s_deg", "camber_%s_deg", "wcz_%s_m", "inv_%s"}
local INPUT_FILTERS = {direct = FILTER_DIRECT or 2, keyboard = FILTER_KBD or 0, gamepad = FILTER_PAD or 1}

local run = nil
local lastStatus = {state = "idle"}

-- A CSV of numbers with a header row, as {column = {values}}. A cell that is not a number reads as 0.
local function loadColumns(path, required)
  local text = readFile(path)
  if not text then return nil, "cannot read " .. tostring(path) end
  local header, cols = nil, {}
  for line in text:gmatch("[^\r\n]+") do
    local cells = {}
    for c in line:gmatch("[^,]+") do cells[#cells + 1] = c end
    if not header then
      header = {}
      for i, name in ipairs(cells) do header[name] = i; cols[name] = {} end
    else
      for name, i in pairs(header) do cols[name][#cols[name] + 1] = tonumber(cells[i]) or 0 end
    end
  end
  for _, name in ipairs(required) do
    if not cols[name] or #cols[name] < 2 then return nil, "the file has no column " .. name end
  end
  return cols
end

-- A drive log's raw inputs, for the playback mode: a time column and the raw value and filter of each input.
local function loadPlayback(path)
  return loadColumns(path, {"t_s", "steering_raw", "throttle_raw", "brake_raw"})
end

-- The lead-in reference: the real car's path before the window start, in level coordinates, on the window clock.
local function loadLeadIn(path)
  return loadColumns(path, {"t_s", "x_m", "y_m", "heading_rad", "speed_mps"})
end

-- Linear interpolation of columns at time t, held at the ends. A heading column must be unwrapped.
local function columnsAt(cols, t, names)
  local ts = cols.t_s
  local lo, hi = 1, #ts
  if t <= ts[1] then
    hi = 1
  elseif t >= ts[#ts] then
    lo = #ts
  else
    while hi - lo > 1 do
      local mid = math.floor((lo + hi) / 2)
      if ts[mid] <= t then lo = mid else hi = mid end
    end
  end
  local f = (hi > lo and ts[hi] > ts[lo]) and (t - ts[lo]) / (ts[hi] - ts[lo]) or 0
  local out = {}
  for i, name in ipairs(names) do
    local c = cols[name]
    out[i] = c[lo] + f * (c[hi] - c[lo])
  end
  return unpack(out)
end

local function wrapPi(a)
  return (a + math.pi) % (2 * math.pi) - math.pi
end

-- The recorded value at time t, with the filter of the nearest earlier row.
local function playbackAt(pb, t)
  local ts = pb.t_s
  local i = pb.cursor or 1
  while i < #ts - 1 and ts[i + 1] <= t do i = i + 1 end
  pb.cursor = i
  local f = ts[i + 1] > ts[i] and clamp((t - ts[i]) / (ts[i + 1] - ts[i]), 0, 1) or 0
  local function at(name)
    local c = pb[name]
    return c and (c[i] + f * (c[i + 1] - c[i])) or 0
  end
  local function filt(name)
    local c = pb[name]
    return c and math.floor(c[i] + 0.5) or FILTER_DIRECT
  end
  return at("steering_raw"), filt("steering_filter"), at("throttle_raw"), filt("throttle_filter"), at("brake_raw")
end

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
  for _, w in ipairs(run.wheelLog or {}) do
    w.sum, w.absmax, w.zmax, w.inv = 0, 0, -math.huge, 0
  end
end

local function nodeCids()
  local out = {}
  for _, n in pairs(v.data.nodes) do
    if n.name then out[n.name] = n.cid end
  end
  return out
end

local function tetraVolume(q)
  local a, b, c, d = obj:getNodePosition(q[1]), obj:getNodePosition(q[2]), obj:getNodePosition(q[3]), obj:getNodePosition(q[4])
  return (b - a):dot((c - a):cross(d - a))
end

-- Each wheel's upright nodes and the node quadruples whose signed volume must keep its sign. A flipped sign
-- means the upright has turned inside out, which beams that carry axial load only cannot resist.
local function wheelLogSetup()
  local cids, out = nodeCids(), {}
  for _, name in ipairs(WHEELS) do
    local wd = findWheel(name)
    local corner = name:lower()
    local up = {}
    for _, k in ipairs(UPRIGHT) do up[#up + 1] = cids[k .. "_" .. corner] end
    local entry = {name = name, w = wd, tetras = {}, sum = 0, absmax = 0, zmax = -math.huge, inv = 0}
    if wd and #up == #UPRIGHT then
      local p1, p2 = obj:getNodePosition(wd.node1), obj:getNodePosition(wd.node2)
      local ax, mid = (p2 - p1):normalized(), (p1 + p2) * 0.5
      entry.inner, entry.outer = {}, {}
      local data = nil
      for _, d in pairs(v.data.wheels or {}) do
        if d.name == name then data = d end
      end
      for _, cid in pairs(data and data.nodes or {}) do
        if (obj:getNodePosition(cid) - mid):dot(ax) < 0 then table.insert(entry.inner, cid) else table.insert(entry.outer, cid) end
      end
      -- A thin quadruple flips under a few mm of elastic strain, so keep the ones with half the largest volume.
      local quads, largest = {}, 0
      for i = 1, 3 do for j = i + 1, 4 do for k = j + 1, 5 do for l = k + 1, 6 do
        local q = {up[i], up[j], up[k], up[l]}
        local vol = tetraVolume(q)
        quads[#quads + 1] = {q = q, vol = vol}
        largest = max(largest, abs(vol))
      end end end end
      for _, t in ipairs(quads) do
        if abs(t.vol) >= 0.5 * largest then entry.tetras[#entry.tetras + 1] = {q = t.q, sign = t.vol > 0 and 1 or -1} end
      end
    end
    out[#out + 1] = entry
  end
  return out
end

local function centroid(list)
  local c = vec3()
  for _, cid in ipairs(list) do c = c + obj:getNodePosition(cid) end
  return c / math.max(#list, 1)
end

local function wheelStep(fx, fy, fz, lx, ly, lz)
  for _, e in ipairs(run.wheelLog) do
    if e.w then
      local a = wheelAngleDeg(e.w, fx, fy, fz, lx, ly, lz)
      e.sum = e.sum + a
      e.absmax = max(e.absmax, abs(a))
      local p1, p2 = obj:getNodePosition(e.w.node1), obj:getNodePosition(e.w.node2)
      local px, py, pz = obj:getPositionXYZ()
      e.zmax = max(e.zmax, 0.5 * (p1.z + p2.z) + pz)
      for _, t in ipairs(e.tetras) do
        if tetraVolume(t.q) * t.sign <= 0 then e.inv = 1 end
      end
    end
  end
end

local function wheelColumns(n, ux, uy, uz, fx, fy, fz)
  local out = {}
  for _, e in ipairs(run.wheelLog) do
    if e.w and n > 0 then
      local p1, p2 = obj:getNodePosition(e.w.node1), obj:getNodePosition(e.w.node2)
      local ax = (p2 - p1):normalized()
      local hax = (centroid(e.outer) - centroid(e.inner)):normalized()
      if hax:dot(ax) < 0 then hax = -hax end
      local d = hax - ax
      out[#out + 1] = e.sum / n
      out[#out + 1] = e.absmax
      out[#out + 1] = math.deg(d.x * fx + d.y * fy + d.z * fz)
      out[#out + 1] = math.deg(math.asin(clamp(ax.x * ux + ax.y * uy + ax.z * uz, -1, 1)))
      out[#out + 1] = e.zmax
      out[#out + 1] = e.inv
    else
      for _ = 1, #WHEEL_COLUMNS do out[#out + 1] = "" end
    end
  end
  return out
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
    wheelbase_m = run.wheelbase, steering_lock_deg = run.lock, logger_csv = run.loggerCsv,
    start_state = run.startState, lead_in_error = run.leadErr, crash_log_error = run.crashlogError,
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
  if run.loggerCsv then controller.getControllerSafe("lhr_orion_logger").stop("maneuver " .. state) end
  if run.crashlog then run.crashlog.stop(state, run.tZero) end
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
    -- lock_fraction gives the step as a share of the handwheel lock, for the abuse runs.
    local amplitude = st.amplitude_deg or (st.lock_fraction or 0) * run.lock
    return amplitude * min((tm - ts) / rise, 1)
  end
  if mode == "sine" then
    local ts = st.start_s or 0
    if tm < ts then return 0 end
    local amplitude = st.amplitude_deg or (st.lock_fraction or 0) * run.lock
    return amplitude * math.sin(2 * math.pi * st.freq_hz * (tm - ts))
  end
  if mode == "ramp" then
    local ts = st.start_s or 0
    if tm < ts then return 0 end
    local hw = (st.rate_degps or (st.rate_lock_fraction or 0) * run.lock) * (tm - ts)
    local cap = min(st.max_deg or (st.max_lock_fraction and st.max_lock_fraction * run.lock) or run.maxHw, run.maxHw)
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
  if mode == "playback" then return 0 end
  error("unknown steer mode " .. tostring(mode))
end

-- Spins each wheel to roll at its hub's forward speed, times 1 plus the slip ratio on the rear wheels: a force on
-- each hub and tread node of the wheel for one physics step, m dv / dt with dv = w x r about the axle. The forces add to zero on each
-- wheel, so the hub speed stays. The car must be at rest on its wheels before, as after a teleport. Returns the mean
-- rear wheel speed in rad/s.
local function spinWheels(s, dt, vx, vy, r, cx, cy, lx, ly, ux, uy, uz)
  local rearSum, rearN = 0, 0
  for i = 0, (wheels.wheelCount or 0) - 1 do
    local w = wheels.wheels[i]
    if w and w.node1 and w.node2 and w.nodes then
      local p1, p2 = obj:getNodePosition(w.node1), obj:getNodePosition(w.node2)
      local hx, hy, hz = (p1.x + p2.x) / 2, (p1.y + p2.y) / 2, (p1.z + p2.z) / 2
      local ax, ay, az = p2.x - p1.x, p2.y - p1.y, p2.z - p1.z
      local al = math.sqrt(ax * ax + ay * ay + az * az)
      ax, ay, az = ax / al, ay / al, az / al
      -- Turn the axle to point to the car's left, so a x up points forward along the wheel.
      if ax * lx + ay * ly < 0 then ax, ay, az = -ax, -ay, -az end
      local fwx, fwy = ay * uz - az * uy, az * ux - ax * uz
      -- The hub's velocity after the start state: the body velocity plus r x (hub - centre of mass).
      local hvx, hvy = vx - r * (hy - cy), vy + r * (hx - cx)
      local forward = hvx * fwx + hvy * fwy
      local rear = w.name and w.name:sub(1, 1) == "R"
      local radius = w.radius or 0.2
      local omega = forward * (1 + (rear and (s.rear_slip or 0) or 0)) / radius
      -- A pressure wheel keeps its rim ring in nodes and its tire in treadNodes. Both turn.
      for _, list in ipairs({w.nodes, w.treadNodes or {}}) do
        for _, n in pairs(list) do
          local pn = obj:getNodePosition(n)
          local rx, ry, rz = pn.x - hx, pn.y - hy, pn.z - hz
          local m = obj:getNodeMass(n)
          obj:applyForceVector(n, vec3(omega * (ay * rz - az * ry), omega * (az * rx - ax * rz),
            omega * (ax * ry - ay * rx)) * (m / dt))
        end
      end
      if rear then rearSum, rearN = rearSum + omega, rearN + 1 end
    end
  end
  return rearN > 0 and rearSum / rearN or nil
end

-- The start state: the window's speed, sideslip and yaw rate, set in one physics step as the game's thrusters set
-- an acceleration, then the wheel spin and the motor speed that go with them. The tire loads and slip forces are
-- node positions, so they need some simulated time to build. A warm-up or lead-in gives them that time.
-- The chassis centre of mass in the frame of obj:getNodePosition, which is relative to the car's position. Mix it
-- with no world position: far from the level origin that breaks the start state.
local function chassisCentre()
  local cx, cy, mt = 0, 0, 0
  for _, c in ipairs(run.chassis) do
    local pc = obj:getNodePosition(c[1])
    cx, cy, mt = cx + c[2] * pc.x, cy + c[2] * pc.y, mt + c[2]
  end
  if mt > 0 then return cx / mt, cy / mt end
  local pr = obj:getNodePosition(v.data.refNodes[0].ref)
  return pr.x, pr.y
end

-- Sets the body velocity (from the speed and sideslip, in the car's present frame) and the yaw rate in one physics
-- step: a force on every node, m dv / dt, with v = V + w x r about the chassis centre of mass. The game's cluster
-- acceleration reached only 93% of the speed, because it does not move every node.
local function setBodyMotion(s, dt, fx, fy, lx, ly, cx, cy)
  local beta = math.rad(s.sideslip_deg or 0)
  local speed = s.speed_mps or 0
  local forward, left = speed * math.cos(beta), -speed * math.sin(beta)
  local wx, wy = forward * fx + left * lx, forward * fy + left * ly
  local yawRate = s.yaw_rate_radps or 0
  for cid in pairs(v.data.nodes) do
    local pn, vn = obj:getNodePosition(cid), obj:getNodeVelocityVector(cid)
    local m = obj:getNodeMass(cid)
    local tx, ty = wx - yawRate * (pn.y - cy), wy + yawRate * (pn.x - cx)
    obj:applyForceVector(cid, vec3(tx - vn.x, ty - vn.y, -vn.z) * (m / dt))
  end
  return wx, wy
end

local function applyStartState(s, dt, fx, fy, lx, ly, ux, uy, uz)
  local speed = s.speed_mps or 0
  local yawRate = s.yaw_rate_radps or 0
  local cx, cy = chassisCentre()
  local wx, wy = setBodyMotion(s, dt, fx, fy, lx, ly, cx, cy)
  local rearAV = nil
  if s.wheel_spin ~= false then
    rearAV = spinWheels(s, dt, wx, wy, yawRate, cx, cy, lx, ly, ux, uy, uz)
    -- The motor's speed is a state of its own. Set it to the rear wheel speed through the gear ratio.
    if rearAV then
      for _, m in ipairs(run.motors or {}) do
        if m.cumulativeGearRatio then m.outputAV1 = rearAV * m.cumulativeGearRatio end
      end
    end
  end
  run.startState = {speed_mps = speed, sideslip_deg = s.sideslip_deg or 0, yaw_rate_radps = yawRate,
    rear_slip = s.rear_slip or 0, rear_wheel_radps = rearAV}
end

-- The lead-in follows the real car's path before the window start: the recorded steering plus a correction toward
-- the reference pose at the same time, and the recorded pedals plus a speed correction. The recorded steering already
-- holds the path's curvature. Both corrections fade out over the last fade_s, so the replay starts at the window start
-- from the recorded inputs alone.
local function leadInCommand(tm, dt, v, fx, fy, lx, ly)
  local li = run.p.lead_in
  local t0 = run.p.playback.t_from_s or 0
  -- The prime: the car stands still with a throttle inside the VCU dead zone, so the arcade gearbox selects drive
  -- and does not hold the car with its auto brake. That brake would stop the wheels that the start state spins.
  if run.t < run.injectAt then
    local st, stf, _, thf = playbackAt(run.playback, t0 - (li.duration_s or 0))
    return st, stf, li.throttle_floor or 0, thf, 0
  end
  local st, stf, th, thf, br = playbackAt(run.playback, t0 + tm)
  if run.t < run.injectAt + (li.floor_s or 0.3) then th = max(th, li.throttle_floor or 0) end
  if not run.leadRef then return st, stf, th, thf, br end
  local rx, ry, rh, rv = columnsAt(run.leadRef, tm, {"x_m", "y_m", "heading_rad", "speed_mps"})
  local px, py = obj:getPositionXYZ()
  local eLat = (rx - px) * lx + (ry - py) * ly
  local eHead = wrapPi(rh - atan2(fy, fx))
  local fade = clamp(-tm / max(li.fade_s or 0.5, 1e-6), 0, 1)
  -- A steering input of -1 is full left, and both errors are positive when the reference is to the left.
  local correction = (li.lateral_gain or 0.2) * eLat + (li.heading_gain or 2.0) * eHead
  st = clamp(st - fade * correction, -1, 1)
  local e = rv - v
  run.leadI = clamp(run.leadI + (li.speed_ki or 0.3) * e * dt, -0.5, 0.5)
  local u = fade * clamp((li.speed_kp or 0.3) * e + run.leadI, -1, 1)
  th, br = clamp(th + u, 0, 1), clamp(br - u, 0, 1)
  run.leadErr = {lateral_m = eLat, heading_rad = eHead, speed_mps = e}
  return st, stf, th, thf, br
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
  local row = {
    tm, run.phase, run.holdIndex, run.recording and 1 or 0,
    v, vy, ax, ay, r,
    hw, run.hwCmd, ev.steering_input,
    fl, fr,
    ev.throttle, ev.brake, rpm, torque, ev.wheelspeed,
    px, py, pz, atan2(fy, fx), roll, run.wheelbase
  }
  if run.wheelLog then
    local ux, uy, uz = obj:getDirectionVectorUpXYZ()
    for _, x in ipairs(wheelColumns(a.n, ux, uy, uz, fx, fy, fz)) do row[#row + 1] = x end
  end
  run.csv:add(unpack(row))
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

  -- A crash run coasts from coast_at_m along its start heading, whatever its phase.
  if p.coast_at_m and not run.coastAt then
    local px, py = obj:getPositionXYZ()
    if (px - run.x0) * run.fx0 + (py - run.y0) * run.fy0 >= p.coast_at_m then
      run.coastAt = run.t
      if run.phase ~= "maneuver" then
        enterPhase("maneuver")
        run.tZero = run.t
        writeStatus()
      end
    end
  end

  if run.phase == "lead_in" then
    if run.p.start_state and not run.startState and run.t >= run.injectAt then
      applyStartState(run.p.start_state, dt, fx, fy, lx, ly, ux, uy, uz)
    end
    if run.t >= run.tZero then
      enterPhase("maneuver")
      writeStatus()
    end
  elseif run.phase == "approach" then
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
    -- Pedal events take over from the speed hold from their time on. The latest event wins. An event with ramp_s
    -- moves the pedals linearly from where they were at its start, as a fast trigger or pedal press does.
    local pedal, index = nil, nil
    for i, e in ipairs(p.pedals or {}) do
      if tm >= (e.t_s or 0) then pedal, index = e, i end
    end
    if pedal then
      run.pedalStart = run.pedalStart or {}
      local from = run.pedalStart[index]
      if not from then
        from = {throttle = run.throttle, brake = run.brake}
        run.pedalStart[index] = from
      end
      local f = (pedal.ramp_s or 0) > 0 and min((tm - pedal.t_s) / pedal.ramp_s, 1) or 1
      run.throttle = from.throttle + f * ((pedal.throttle or 0) - from.throttle)
      run.brake = from.brake + f * ((pedal.brake or 0) - from.brake)
    end
    if run.coastAt then
      run.throttle, run.brake = 0, 0
      if run.t - run.coastAt >= (p.after_coast_s or 3) then finish("done", "crash run ended") end
    end
  else
    run.hwCmd = 0
  end
  if run.state ~= "running" then return end

  if run.phase == "lead_in" then
    local st, stf, th, thf, br = leadInCommand(tm, dt, v, fx, fy, lx, ly)
    run.hwCmd = -st * run.lock
    input.event("steering", st, stf)
    input.event("throttle", th, thf)
    input.event("brake", br, thf)
  elseif run.playback and run.phase == "maneuver" then
    -- Playback: the recorded raw inputs go through the filters they had when they were recorded.
    local st, stf, th, thf, br = playbackAt(run.playback, (p.playback.t_from_s or 0) + tm)
    input.event("steering", st, stf)
    input.event("throttle", th, thf)
    input.event("brake", br, thf)
  else
    input.event("steering", clamp(-run.hwCmd / run.lock, -1, 1), run.steerFilter)
    input.event("throttle", run.throttle, run.pedalFilter)
    input.event("brake", run.brake, run.pedalFilter)
  end

  if run.phase ~= "approach" then
    if run.wheelLog then wheelStep(fx, fy, fz, lx, ly, lz) end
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
  if run.crashlog then
    ok, err = pcall(run.crashlog.step, dt, run.t)
    -- The run goes on, and the status tells the caller that the log can be incomplete.
    if not ok and not run.crashlogError then
      run.crashlogError = "step: " .. tostring(err)
      log('E', TAG, "crash log: " .. run.crashlogError)
    end
  end
end

local function updateGFX(dt)
  if not run or not run.pendingWrite then return end
  run.pendingWrite = false
  if run.rows > 0 and not writeFile(run.csvPath, run.csv:dump()) then
    run.state = "failed"
    run.message = "could not write " .. tostring(run.csvPath)
  end
  if run.crashlog and not run.crashlog.write() then
    run.crashlogError = "could not write " .. tostring(run.p.crash_log.path)
    log('E', TAG, "crash log: " .. run.crashlogError)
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
    csv = nil,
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

  local columns = {unpack(COLUMNS)}
  if params.wheel_log then
    for _, name in ipairs(WHEELS) do
      for _, c in ipairs(WHEEL_COLUMNS) do columns[#columns + 1] = string.format(c, name) end
    end
  end
  run.csv = csvlib.newCSV(unpack(columns))
  run.steerFilter = INPUT_FILTERS[params.input_filter or "direct"]
  run.pedalFilter = INPUT_FILTERS[params.pedal_filter or "direct"]
  if not run.steerFilter or not run.pedalFilter then
    finish("failed", "unknown input filter " .. tostring(params.input_filter) .. " or " .. tostring(params.pedal_filter))
    writeStatus()
    return "error: unknown input filter"
  end
  run.fl, run.fr = findWheel("FL"), findWheel("FR")
  if params.wheel_log then run.wheelLog = wheelLogSetup() end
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

  if params.steer.mode == "playback" then
    local pb, err = loadPlayback(params.playback and params.playback.csv)
    if not pb then
      finish("failed", err)
      writeStatus()
      return "error: " .. err
    end
    run.playback = pb
  end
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
  run.x0, run.y0 = obj:getPositionXYZ()
  local fl = math.sqrt(fx * fx + fy * fy)
  run.fx0, run.fy0 = fx / math.max(fl, 1e-9), fy / math.max(fl, 1e-9)
  if params.crash_log then
    extensions.load("lhr_orion/crashlog")
    run.crashlog = extensions.lhr__orion_crashlog
    if run.crashlog then log('I', TAG, "crash log: " .. tostring(run.crashlog.start(params.crash_log))) end
  end
  local wx, wy, wz = chassisMotion(ux, uy, uz)
  run.speedRef = max(wx * fx + wy * fy + wz * fz, 0)

  if params.throttle_mode == "full" then
    enterPhase("settle")
    run.tZero = params.settle_s or 1
  end
  if params.lead_in then
    if not run.playback then
      finish("failed", "a lead-in needs the playback steer mode")
      writeStatus()
      return "error: a lead-in needs the playback steer mode"
    end
    -- A lead-in with no reference CSV is an open warm-up: the recorded inputs alone from its start.
    local ref, err = nil, nil
    if params.lead_in.csv then
      ref, err = loadLeadIn(params.lead_in.csv)
      if not ref then
        finish("failed", err)
        writeStatus()
        return "error: " .. err
      end
    end
    run.leadRef, run.leadI = ref, 0
    enterPhase("lead_in")
    run.injectAt = params.lead_in.prime_s or 0
    run.tZero = run.injectAt + (params.lead_in.duration_s or 0)
  end
  -- A full-throttle run starts in its settle phase, which logs from the first step.
  resetWindow()
  if params.arcade ~= false and controller.mainController and controller.mainController.setGearboxMode then
    controller.mainController.setGearboxMode('arcade')
  end
  -- A held foot brake at rest selects reverse in the arcade gearbox, so a parked car holds its parking brake.
  input.event("parkingbrake", params.parking_brake and 1 or 0, FILTER_DIRECT)
  -- The cockpit part holds the motor off until the ready-to-drive sequence. A test run skips that sequence.
  local rtd = controller.getController("lhr_orion_rtd")
  if rtd and rtd.skip then rtd.skip() end
  -- The drive logger records the run too, with the data from before it, when the run asks for it.
  local logger = params.logger and controller.getController("lhr_orion_logger")
  if logger and logger.start then run.loggerCsv = logger.start(params.logger) end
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
