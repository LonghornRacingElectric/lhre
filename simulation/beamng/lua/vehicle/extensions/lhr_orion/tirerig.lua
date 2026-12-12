local M = {}

local csvlib = require('csvlib')

local abs, asin, atan2, cos, sin, max, min, sqrt = math.abs, math.asin, math.atan2, math.cos, math.sin, math.max, math.min, math.sqrt
local DEG = 180 / math.pi
local TAG = 'lhr_tirerig'
local UP = vec3(0, 0, 1)

local STATE_CODES = {idle = 0, running = 1, done = 2, failed = 3}

local POINT_COLUMNS = {
  "point", "t_s", "samples", "alpha_cmd_deg", "alpha_deg", "speed_mps", "fx_n", "fy_n", "fz_n", "mz_nm",
  "fy_std_n", "mz_std_nm", "inclination_deg", "ctrl_fx_n", "ctrl_fy_n", "down_force_n", "wheel_av_radps",
  "wc_height_m",
}

local RAW_COLUMNS = {
  "t_s", "phase", "point", "alpha_cmd_deg", "alpha_deg", "speed_mps", "fx_n", "fy_n", "fz_n", "mz_nm",
  "load_cmd_n", "ctrl_fy_n", "heading_err_deg",
}

local SUM_KEYS = {"vx", "vy", "speed", "fx", "fy", "fz", "mz", "fy2", "mz2", "incl", "cfx", "cfy", "down", "av", "acmd", "dpsi", "load", "height"}

local REQUIRED = {
  "id", "csv", "points", "status", "load_n", "speed_mps", "alphas_deg", "sled_nodes", "frame_nodes", "load_nodes",
  "axle_nodes", "link_beams", "wheel", "ground_nodes", "accel_mps2", "alpha_rate_degps", "load_rate_nps", "settle_s", "record_s",
  "spinup_hold_s", "spinup_timeout_s", "speed_settle_mps", "speed_tolerance_mps", "alpha_tolerance_deg",
  "heading_tolerance_deg", "speed_kp", "speed_ki", "force_i_max_n", "yaw_kp", "yaw_kd", "yaw_ki", "torque_i_max_nm",
  "rate_filter_s", "link_filter_s", "link_sign", "raw_hz", "alpha_ki", "alpha_filter_s", "alpha_corr_max_deg",
  "camber_ki", "camber_force_max_n",
}

local run = nil
local lastStatus = {state = "idle"}

local function horizontal(v)
  return vec3(v.x, v.y, 0)
end

local function zeroSums()
  local s = {n = 0}
  for _, k in ipairs(SUM_KEYS) do s[k] = 0 end
  return s
end

local function isFinite(x)
  return x == x and x ~= math.huge and x ~= -math.huge
end

local function ramp(value, target, step)
  return value + clamp(target - value, -step, step)
end

local function findWheel(name)
  for i = 0, (wheels.wheelCount or 0) - 1 do
    local w = wheels.wheels[i]
    if w and w.name == name then return w end
  end
  return nil
end

local function writeStatus(message)
  if not run then return end
  lastStatus = {
    id = run.id, state = run.state, phase = run.phase, point = run.point,
    points = run.p.alphas_deg and #run.p.alphas_deg or 0, t_s = run.t, message = message or run.message or "",
    csv = run.csvPath, points_csv = run.pointsPath, rows = run.rows, point_rows = run.pointRows,
    written = run.written or false, assembly_weight_n = run.weight, rig_mass_kg = run.totalMass,
  }
  electrics.values.lhr_tirerig_state = STATE_CODES[run.state]
  if run.statusPath then
    jsonWriteFile(run.statusPath, lastStatus, true)
  end
end

local function finish(state, message)
  if not run or run.state ~= "running" then return end
  run.state = state
  run.message = message
  run.pendingWrite = true
  run.phase = "stop"
  log(state == "done" and 'I' or 'E', TAG, string.format("tire rig %s %s: %s", run.id, state, message))
end

local function sledState()
  local c, v = vec3(), vec3()
  for i, cid in ipairs(run.sled) do
    local mi = run.sledMass[i]
    c = c + obj:getNodePosition(cid) * mi
    v = v + obj:getNodeVelocityVector(cid) * mi
  end
  return c / run.sledTotal, v / run.sledTotal
end

-- In steady state the link beams balance the ground contact on the upright and the wheel, so they give the tire forces.
local function measure()
  local p1, p2 = obj:getNodePosition(run.ax1), obj:getNodePosition(run.ax2)
  local axle = p1 - p2
  local yw = horizontal(axle):normalized()
  local xw = yw:cross(UP)
  local wc = (p1 + p2) * 0.5
  local vc = (obj:getNodeVelocityVector(run.ax1) + obj:getNodeVelocityVector(run.ax2)) * 0.5
  local l, mz = vec3(), 0
  for _, k in ipairs(run.links) do
    local pu = obj:getNodePosition(k.up)
    local f = (obj:getNodePosition(k.frame) - pu):normalized() * (obj:getBeamStress(k.cid) * run.linkSign)
    l = l + f
    mz = mz + (pu.x - wc.x) * f.y - (pu.y - wc.y) * f.x
  end
  local m = {link = l}
  m.vx, m.vy = vc:dot(xw), vc:dot(yw)
  m.speed = sqrt(m.vx * m.vx + m.vy * m.vy)
  m.alpha = atan2(-m.vy, m.vx) * DEG
  m.fx = -l:dot(xw)
  m.fy = -l:dot(yw)
  m.fz = run.weight + run.loadCmd - l.z
  m.mz = -mz
  m.incl = asin(clamp(axle:normalized():dot(UP), -1, 1)) * DEG
  m.cfx = -run.force:dot(xw)
  m.cfy = -run.force:dot(yw)
  m.down = run.wheel.downForceRaw or 0
  m.av = run.wheel.angularVelocity or 0
  local gz = 0
  for _, cid in ipairs(run.ground) do gz = gz + obj:getNodePosition(cid).z end
  m.height = wc.z - gz / #run.ground
  return m
end

local function control(dt, alphaRate)
  local p = run.p
  local c, v = sledState()
  local f = horizontal(obj:getDirectionVector()):normalized()
  local e = atan2(f:cross(run.f0):dot(UP), f:dot(run.f0))
  local a = run.travel / DEG
  local dir = run.f0 * cos(a) - run.l0 * sin(a)
  local turn = run.f0 * (-sin(a)) - run.l0 * cos(a)
  local ev = horizontal(dir * run.speedRef - v)
  run.forceI = run.forceI + ev * (run.totalMass * p.speed_ki * dt)
  if run.forceI:length() > p.force_i_max_n then run.forceI = run.forceI:normalized() * p.force_i_max_n end
  local accel = dir * run.accelRef + turn * (run.speedRef * alphaRate / DEG)
  -- The filtered link force cancels the tire force on the sled, so the loop only sees the residual.
  run.force = ev * (run.totalMass * p.speed_kp) + accel * run.totalMass + run.forceI + horizontal(run.linkF)
  local eDot = (e - run.headingErr) / dt
  run.headingErr = e
  run.headingRate = run.headingRate + min(dt / p.rate_filter_s, 1) * (eDot - run.headingRate)
  run.torqueI = clamp(run.torqueI + run.yawInertia * p.yaw_ki * e * dt, -p.torque_i_max_nm, p.torque_i_max_nm)
  local torque = run.yawInertia * (p.yaw_kp * e + p.yaw_kd * run.headingRate) + run.torqueI
  for i, cid in ipairs(run.sled) do
    local mi = run.sledMass[i]
    local rho = horizontal(obj:getNodePosition(cid) - c)
    obj:applyForceVector(cid, run.force * (mi / run.sledTotal) + UP:cross(rho) * (torque * mi / run.yawInertia))
  end
  for i, cid in ipairs(run.load) do
    obj:applyForceVector(cid, UP * (-run.loadCmd * run.loadMass[i] / run.loadTotal))
  end
  -- A vertical couple on the axle nodes holds the wheel upright. It has no net force and no moment about the vertical.
  obj:applyForceVector(run.ax1, UP * (-run.camberForce))
  obj:applyForceVector(run.ax2, UP * run.camberForce)
end

local function accumulate(s, m)
  s.n = s.n + 1
  s.vx, s.vy, s.speed = s.vx + m.vx, s.vy + m.vy, s.speed + m.speed
  s.fx, s.fy, s.fz, s.mz = s.fx + m.fx, s.fy + m.fy, s.fz + m.fz, s.mz + m.mz
  s.fy2, s.mz2 = s.fy2 + m.fy * m.fy, s.mz2 + m.mz * m.mz
  s.incl, s.cfx, s.cfy = s.incl + m.incl, s.cfx + m.cfx, s.cfy + m.cfy
  s.down, s.av, s.acmd = s.down + m.down, s.av + m.av, s.acmd + run.alphaCmd
  s.dpsi, s.load, s.height = s.dpsi + run.headingErr * DEG, s.load + run.loadCmd, s.height + m.height
end

local function writePoint()
  local s = run.sums
  local n = max(s.n, 1)
  local fy, mz = s.fy / n, s.mz / n
  run.pointsCsv:add(
    run.point, run.t, s.n, s.acmd / n, atan2(-s.vy, s.vx) * DEG, s.speed / n,
    s.fx / n, fy, s.fz / n, mz,
    sqrt(max(s.fy2 / n - fy * fy, 0)), sqrt(max(s.mz2 / n - mz * mz, 0)),
    s.incl / n, s.cfx / n, s.cfy / n, s.down / n, s.av / n, s.height / n
  )
  run.pointRows = run.pointRows + 1
end

-- Block means, not samples: the tread passes the ground at about 300 Hz and a plain 50 Hz sample would alias it.
local function logRaw(m)
  local b = run.block
  accumulate(b, m)
  if b.n < run.blockSteps then return end
  local n = b.n
  run.rawCsv:add(
    run.t, run.phase, run.point, b.acmd / n, atan2(-b.vy, b.vx) * DEG, b.speed / n,
    b.fx / n, b.fy / n, b.fz / n, b.mz / n, b.load / n, b.cfy / n, b.dpsi / n
  )
  run.rows = run.rows + 1
  run.block = zeroSums()
end

local function enterPhase(name)
  run.phase = name
  run.tPhase = 0
  writeStatus()
end

local function check(m)
  local p = run.p
  for _, k in ipairs({"fx", "fy", "fz", "mz", "speed", "alpha"}) do
    if not isFinite(m[k]) then
      finish("failed", "the measurement is not finite in phase " .. run.phase)
      return false
    end
  end
  if abs(run.headingErr) * DEG > p.heading_tolerance_deg then
    finish("failed", "the sled heading left the tolerance in phase " .. run.phase)
    return false
  end
  if abs(run.alphaCorr) > p.alpha_corr_max_deg then
    finish("failed", "the slip angle correction left its limit in phase " .. run.phase)
    return false
  end
  if run.phase == "settle" or run.phase == "record" then
    if abs(run.speedF - p.speed_mps) > p.speed_tolerance_mps then
      finish("failed", string.format("speed %.2f m/s left the tolerance at point %d", run.speedF, run.point))
      return false
    end
  end
  if run.phase == "record" and abs(run.alphaF - run.alphaCmd) > p.alpha_tolerance_deg then
    finish("failed", string.format("slip angle %.2f deg left the tolerance at point %d", run.alphaF, run.point))
    return false
  end
  return true
end

local function advance(m)
  local p = run.p
  if run.phase == "spinup" then
    if run.speedRef ~= p.speed_mps or run.loadRef ~= p.load_n or abs(m.speed - p.speed_mps) > p.speed_settle_mps then
      run.tPhase = 0
      if run.t > p.spinup_timeout_s then finish("failed", "the rig did not reach the speed and the load") end
    elseif run.tPhase >= p.spinup_hold_s then
      run.point = 1
      run.alphaTarget = p.alphas_deg[1]
      enterPhase("move")
    end
  elseif run.phase == "move" then
    if run.alphaCmd == run.alphaTarget then enterPhase("settle") end
  elseif run.phase == "settle" then
    if run.tPhase >= p.settle_s then
      run.sums = zeroSums()
      enterPhase("record")
    end
  elseif run.phase == "record" then
    accumulate(run.sums, m)
    if run.tPhase >= p.record_s then
      writePoint()
      if run.point >= #p.alphas_deg then
        finish("done", "all points ran")
      else
        run.point = run.point + 1
        run.alphaTarget = p.alphas_deg[run.point]
        enterPhase("move")
      end
    end
  end
end

local function step(dt)
  local p = run.p
  run.t = run.t + dt
  run.tPhase = run.tPhase + dt
  local m = measure()
  run.linkF = run.linkF + (m.link - run.linkF) * min(dt / p.link_filter_s, 1)
  run.alphaF = run.alphaF + (m.alpha - run.alphaF) * min(dt / p.alpha_filter_s, 1)
  run.inclF = run.inclF + (m.incl - run.inclF) * min(dt / p.alpha_filter_s, 1)
  run.speedF = run.speedF + (m.speed - run.speedF) * min(dt / p.alpha_filter_s, 1)
  local camberGain = run.state == "running" and p.camber_ki or 0
  run.camberForce = clamp(run.camberForce + camberGain * run.inclF * dt, -p.camber_force_max_n, p.camber_force_max_n)
  if run.state ~= "running" then run.camberForce = ramp(run.camberForce, 0, p.load_rate_nps * dt) end
  local active = run.state == "running"
  if active then
    if not check(m) then return end
    logRaw(m)
    advance(m)
  end
  if run.state ~= "running" then
    run.speedTarget, run.alphaTarget, run.loadTarget = 0, 0, run.weight
  end
  local lastSpeedRef, lastTravel = run.speedRef, run.travel
  run.speedRef = ramp(run.speedRef, run.speedTarget, p.accel_mps2 * dt)
  run.accelRef = (run.speedRef - lastSpeedRef) / dt
  run.alphaCmd = ramp(run.alphaCmd, run.alphaTarget, p.alpha_rate_degps * dt)
  -- The upright yaws under the aligning moment, so the sled steers its travel until the wheel sees the command.
  if run.state == "running" and run.phase ~= "spinup" then
    run.alphaCorr = run.alphaCorr + p.alpha_ki * (run.alphaCmd - run.alphaF) * dt
  elseif run.state ~= "running" then
    run.alphaCorr = ramp(run.alphaCorr, 0, p.alpha_rate_degps * dt)
  end
  run.travel = run.alphaCmd + run.alphaCorr
  run.loadRef = ramp(run.loadRef, run.loadTarget, p.load_rate_nps * dt)
  run.loadCmd = run.loadRef - run.weight + run.linkF.z
  if run.state ~= "running" then run.loadCmd = max(run.loadCmd, 0) end
  control(dt, (run.travel - lastTravel) / dt)
end

local function onPhysicsStep(dt)
  if not run or run.dead then return end
  local ok, err = pcall(step, dt)
  if not ok then
    finish("failed", "error: " .. tostring(err))
    run.dead = true
  end
end

local function updateGFX(dt)
  if not run or not run.pendingWrite then return end
  run.pendingWrite = false
  local okPoints = writeFile(run.pointsPath, run.pointsCsv:dump())
  local okRaw = writeFile(run.csvPath, run.rawCsv:dump())
  if not okPoints or not okRaw then
    run.state = "failed"
    run.message = "could not write the CSV files"
  end
  run.written = true
  writeStatus()
end

local function resolve(p)
  local nodes, beams = {}, {}
  for _, n in pairs(v.data.nodes) do
    if n.name then nodes[n.name] = n.cid end
  end
  for _, b in pairs(v.data.beams) do
    if b.name then beams[b.name] = b end
  end
  local function node(name)
    local cid = nodes[name]
    if not cid then error("the rig has no node " .. tostring(name)) end
    return cid
  end
  run.sled, run.sledMass, run.sledTotal = {}, {}, 0
  for i, name in ipairs(p.sled_nodes) do
    run.sled[i] = node(name)
    run.sledMass[i] = obj:getNodeMass(run.sled[i])
    run.sledTotal = run.sledTotal + run.sledMass[i]
  end
  run.load, run.loadMass, run.loadTotal = {}, {}, 0
  for i, name in ipairs(p.load_nodes) do
    run.load[i] = node(name)
    run.loadMass[i] = obj:getNodeMass(run.load[i])
    run.loadTotal = run.loadTotal + run.loadMass[i]
  end
  run.ax1, run.ax2 = node(p.axle_nodes[1]), node(p.axle_nodes[2])
  run.ground = {}
  for i, name in ipairs(p.ground_nodes) do run.ground[i] = node(name) end
  run.links = {}
  for i, name in ipairs(p.link_beams) do
    local b = beams[name]
    if not b then error("the rig has no beam " .. tostring(name)) end
    run.links[i] = {cid = b.cid, frame = b.id1, up = b.id2}
  end
  local frame = {}
  for _, name in ipairs(p.frame_nodes) do frame[node(name)] = true end
  local g = abs(obj:getGravity())
  run.weight, run.totalMass = 0, 0
  for _, n in pairs(v.data.nodes) do
    local mi = obj:getNodeMass(n.cid)
    run.totalMass = run.totalMass + mi
    if not frame[n.cid] then run.weight = run.weight + mi * g end
  end
  local c, vel = sledState()
  run.yawInertia = 0
  for i, cid in ipairs(run.sled) do
    local rho = horizontal(obj:getNodePosition(cid) - c)
    run.yawInertia = run.yawInertia + run.sledMass[i] * rho:dot(rho)
  end
  run.wheel = findWheel(p.wheel)
  if not run.wheel then error("the rig has no wheel " .. tostring(p.wheel)) end
  run.f0 = horizontal(obj:getDirectionVector()):normalized()
  run.l0 = UP:cross(run.f0)
  run.speedRef = max(vel:dot(run.f0), 0)
  run.loadRef = run.weight
  run.blockSteps = max(1, math.floor(1 / (p.raw_hz * physicsDt) + 0.5))
end

local function start(params)
  if type(params) ~= "table" then return "error: start needs a parameter table" end
  if run and run.state == "running" then
    if run.id == params.id then return "already running " .. tostring(params.id) end
    finish("failed", "replaced by " .. tostring(params.id))
    writeStatus()
  end
  run = {
    p = params, id = params.id, csvPath = params.csv, pointsPath = params.points, statusPath = params.status,
    state = "running", phase = "spinup", message = "", t = 0, tPhase = 0, point = 0, rows = 0, pointRows = 0,
    rawCsv = csvlib.newCSV(unpack(RAW_COLUMNS)), pointsCsv = csvlib.newCSV(unpack(POINT_COLUMNS)),
    sums = zeroSums(), block = zeroSums(), force = vec3(), forceI = vec3(), linkF = vec3(), torqueI = 0,
    headingErr = 0, headingRate = 0, speedRef = 0, speedTarget = params.speed_mps or 0, accelRef = 0,
    alphaCmd = 0, alphaTarget = 0, alphaCorr = 0, alphaF = 0, travel = 0, inclF = 0, camberForce = 0, speedF = 0,
    loadRef = 0, loadTarget = params.load_n or 0, loadCmd = 0,
    weight = 0, totalMass = 0, linkSign = params.link_sign or 1,
  }
  local missing = nil
  for _, key in ipairs(REQUIRED) do
    if params[key] == nil then missing = missing or key end
  end
  local err = missing and ("missing parameter " .. missing) or (#params.alphas_deg == 0 and "alphas_deg is empty")
  if not err then
    local ok, msg = pcall(resolve, params)
    if not ok then err = tostring(msg) end
  end
  if err then
    run.dead = true
    finish("failed", err)
    writeStatus()
    return "error: " .. err
  end
  writeStatus("started")
  log('I', TAG, "tire rig " .. tostring(run.id) .. " started")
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
  if run and run.state == "running" then finish("failed", "vehicle reset") end
  if run then run.dead = true end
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
