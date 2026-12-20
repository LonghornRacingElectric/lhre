-- A drive logger for the Orion mod. It keeps the last preSeconds of data at logHz in a ring buffer all the time. A key
-- press (vehicles/lhr_orion/input_actions_lhr_logger.json) starts a log that holds that past data, and a second press,
-- or maxSeconds, ends it and writes one CSV to lhr_orion/logs/ in the user folder. So a driver can press the key
-- after a strange event and still catch it.
--
-- Each row holds means over its interval, so content above half the log rate cannot alias. The camera columns also
-- give the largest value in the interval, because the onboard and driver cameras take their direction from the ref
-- nodes in every frame.
local M = {}
M.type = "auxiliary"

local abs, atan2, max, min, sqrt = math.abs, math.atan2, math.max, math.min, math.sqrt
local DEG = 180 / math.pi
local AV_TO_RPM = 9.549296596425384
local TAG = "lhr_orion_logger"
local WHEELS = {"FL", "FR", "RL", "RR"}

local logHz, preSeconds, maxSeconds, folder = 250, 20, 120, "lhr_orion/logs"
local columns = nil
local colIndex = {}
-- nil until the first physics step, when the wheels, hydros and powertrain are all set up.
local ready = nil
local ring, ringSize, ringHead, ringCount = {}, 0, 0, 0
local recording, recRows, recStartT, recPath = false, nil, 0, nil
local pendingWrite = nil
local t, nextRow, rowDt = 0, 0, 0.004
local acc = nil
local cids = {}
local chassis = {}
local frontSet, rearSet, leftSet, rightSet = {}, {}, {}, {}
local wheelList = {}
local steerHydros = {}
local motor, diff = nil, nil
local viewYaw0, viewPitch0, cam0 = nil, nil, nil
local lastVel = nil

local function nodeNames()
  local out = {}
  for _, n in pairs(v.data.nodes) do
    if n.name then out[n.name] = n.cid end
  end
  return out
end

local function centroid(list)
  local x, y, z, mt = 0, 0, 0, 0
  for i = 1, #list do
    local cid, m = list[i][1], list[i][2]
    local p = obj:getNodePosition(cid)
    x, y, z, mt = x + m * p.x, y + m * p.y, z + m * p.z, mt + m
  end
  return vec3(x / mt, y / mt, z / mt)
end

-- The core's frame from the mass centroids of its front and rear halves and its left and right halves. The ref nodes
-- are not used, because the logger measures how they move against the core.
local function coreFrame()
  local f = (centroid(frontSet) - centroid(rearSet)):normalized()
  local l = centroid(leftSet) - centroid(rightSet)
  l = (l - f * l:dot(f)):normalized()
  return f, l, f:cross(l)
end

-- Velocity and yaw rate of the chassis nodes as one rigid body (the same method as the maneuver runner).
local function chassisMotion(up)
  local mt, px, py, pz, vx, vy, vz = 0, 0, 0, 0, 0, 0, 0
  local pos, vel = {}, {}
  for i = 1, #chassis do
    local cid, m = chassis[i][1], chassis[i][2]
    local p, w = obj:getNodePosition(cid), obj:getNodeVelocityVector(cid)
    pos[i], vel[i] = p, w
    mt = mt + m
    px, py, pz = px + m * p.x, py + m * p.y, pz + m * p.z
    vx, vy, vz = vx + m * w.x, vy + m * w.y, vz + m * w.z
  end
  px, py, pz, vx, vy, vz = px / mt, py / mt, pz / mt, vx / mt, vy / mt, vz / mt
  local h, j = 0, 0
  for i = 1, #chassis do
    local m = chassis[i][2]
    local rx, ry, rz = pos[i].x - px, pos[i].y - py, pos[i].z - pz
    local dx, dy, dz = vel[i].x - vx, vel[i].y - vy, vel[i].z - vz
    local ru = rx * up.x + ry * up.y + rz * up.z
    h = h + m * ((ry * dz - rz * dy) * up.x + (rz * dx - rx * dz) * up.y + (rx * dy - ry * dx) * up.z)
    j = j + m * (rx * rx + ry * ry + rz * rz - ru * ru)
  end
  return vec3(vx, vy, vz), j > 0 and h / j or 0
end

local function wrap(a)
  while a > math.pi do a = a - 2 * math.pi end
  while a < -math.pi do a = a + 2 * math.pi end
  return a
end

local function setupColumns()
  columns = {"t_s", "recording",
    "steering_raw", "steering_filter", "steering_unassisted", "steering_input", "handwheel_deg",
    "throttle_raw", "throttle_filter", "throttle", "brake_raw", "brake", "parkingbrake",
    "vcu_torque_fraction", "motor_torque_nm", "motor_rpm",
    "diff_torque_l_nm", "diff_torque_r_nm", "diff_av_l_radps", "diff_av_r_radps",
    "speed_mps", "vy_mps", "ax_mps2", "ay_mps2", "yaw_rate_radps", "yaw_rate_game_radps",
    "pitch_deg", "roll_deg",
    "view_yaw_deg", "view_yaw_absmax_deg", "view_pitch_deg",
    "cam_dx_mm", "cam_dy_mm", "cam_dz_mm", "cam_dy_absmax_mm"}
  for _, w in ipairs(WHEELS) do
    for _, c in ipairs({"steer_%s_deg", "load_%s_n", "slip_angle_%s_deg", "slip_ratio_%s", "omega_%s_radps"}) do
      columns[#columns + 1] = string.format(c, w)
    end
  end
  for _, side in ipairs({"FL", "FR"}) do
    for _, c in ipairs({"tierod_%s_cmd", "tierod_%s_actual", "tierod_%s_force_n"}) do
      columns[#columns + 1] = string.format(c, side)
    end
  end
  columns[#columns + 1] = "x_m"
  columns[#columns + 1] = "y_m"
  columns[#columns + 1] = "heading_rad"
  colIndex = {}
  for i, c in ipairs(columns) do colIndex[c] = i end
end

local function newAcc()
  local a = {n = 0, sum = {}, viewMax = 0, camMax = 0}
  for i = 1, #columns do a.sum[i] = 0 end
  return a
end

-- The driver camera's node. The camerasInternal section adds it with no name, so take its cid from the camera data.
local function cameraNode()
  local cams = v.data.cameras
  if cams and cams.driver and cams.driver.camNodeID then return cams.driver.camNodeID end
  for _, c in pairs(v.data.camerasInternal or {}) do
    if type(c) == "table" and c.camNodeID then return c.camNodeID end
  end
  return nil
end

local function setup()
  local names = nodeNames()
  cids = names
  cids.cam = cids.cam or cameraNode()
  chassis = {}
  local sec = v.data.lhr_orion_chassis
  for _, n in ipairs(sec and sec.chassisNodes_nodes or {}) do
    local cid = type(n) == "table" and n.cid or n
    local m = v.data.nodes[cid] and v.data.nodes[cid].nodeWeight or 0
    if m > 0 then chassis[#chassis + 1] = {cid, m} end
  end
  if #chassis < 4 or not names.ref or not names.refb or not names.refl then return false end
  -- The vehicle frame has forward along -y and left along +x.
  local ys, xs = {}, {}
  for i = 1, #chassis do
    local p = v.data.nodes[chassis[i][1]].pos
    ys[i], xs[i] = p.y, p.x
  end
  local function median(list)
    local s = {unpack(list)}
    table.sort(s)
    return s[math.floor(#s / 2) + 1]
  end
  local my, mx = median(ys), median(xs)
  frontSet, rearSet, leftSet, rightSet = {}, {}, {}, {}
  for i = 1, #chassis do
    if ys[i] < my then frontSet[#frontSet + 1] = chassis[i] else rearSet[#rearSet + 1] = chassis[i] end
    if xs[i] > mx then leftSet[#leftSet + 1] = chassis[i] else rightSet[#rightSet + 1] = chassis[i] end
  end
  if #frontSet == 0 or #rearSet == 0 or #leftSet == 0 or #rightSet == 0 then return false end
  wheelList = {}
  for _, name in ipairs(WHEELS) do
    for i = 0, (wheels.wheelCount or 0) - 1 do
      local wd = wheels.wheels[i]
      if wd and wd.name == name then wheelList[#wheelList + 1] = wd end
    end
  end
  steerHydros = {}
  for _, h in ipairs(hydros and hydros.hydros or {}) do
    -- hydros.lua renames the steering input to steering_input when it sets up.
    if (h.inputSource == "steering" or h.inputSource == "steering_input") and h.bcid then
      steerHydros[#steerHydros + 1] = h
    end
  end
  -- Left hydro first, by the x of its beam's first node.
  table.sort(steerHydros, function(a, b)
    local ba, bb = v.data.beams[a.bcid], v.data.beams[b.bcid]
    return v.data.nodes[ba.id1].pos.x > v.data.nodes[bb.id1].pos.x
  end)
  motor = powertrain.getDevice("mainMotor")
  local diffs = powertrain.getDevicesByType("differential")
  diff = diffs and diffs[1] or nil
  return true
end

local function sample(dt)
  local f, l, u = coreFrame()
  local vel, r = chassisMotion(u)
  local ev = electrics.values
  local st = input.state or {}
  local s = {}
  -- The AI sends its inputs with the filter "FILTER_AI", a string. A string here stopped the vehicle Lua, so the
  -- log writes -1 for it.
  local function put(x) s[#s + 1] = type(x) == "number" and x or (x == nil and 0 or -1) end
  put(t)
  put(recording and 1 or 0)
  put(st.steering and st.steering.val)
  put(st.steering and st.steering.filter)
  put(ev.steeringUnassisted)
  put(ev.steering_input)
  put(ev.steering)
  put(st.throttle and st.throttle.val)
  put(st.throttle and st.throttle.filter)
  put(ev.throttle)
  put(st.brake and st.brake.val)
  put(ev.brake)
  put(ev.parkingbrake)
  put(ev.lhr_vcu_torque_fraction)
  put(motor and motor.outputTorque1)
  put(motor and (motor.outputAV1 or 0) * AV_TO_RPM)
  put(diff and diff.outputTorque1)
  put(diff and diff.outputTorque2)
  put(diff and diff.outputAV1)
  put(diff and diff.outputAV2)
  local speed, vy = vel:dot(f), vel:dot(l)
  put(speed)
  put(vy)
  local ax, ay = 0, 0
  if lastVel and dt > 0 then
    local d = (vel - lastVel) / dt
    ax, ay = d:dot(f), d:dot(l)
  end
  lastVel = vel
  put(ax)
  put(ay)
  put(r)
  put(-obj:getYawAngularVelocity())
  put(math.asin(clamp(f.z, -1, 1)) * DEG)
  put(math.asin(clamp(l.z, -1, 1)) * DEG)
  -- The direction that the onboard and driver cameras use: from refb to ref, against the core's frame.
  local refP, refbP = obj:getNodePosition(cids.ref), obj:getNodePosition(cids.refb)
  local d = refP - refbP
  local yaw = atan2(d:dot(l), d:dot(f))
  local pitch = atan2(d:dot(u), d:dot(f))
  viewYaw0, viewPitch0 = viewYaw0 or yaw, viewPitch0 or pitch
  local viewYaw = wrap(yaw - viewYaw0) * DEG
  put(viewYaw)
  put(abs(viewYaw))
  put(wrap(pitch - viewPitch0) * DEG)
  local cp = cids.cam and (obj:getNodePosition(cids.cam) - refP) or vec3()
  local cl = vec3(cp:dot(f), cp:dot(l), cp:dot(u))
  cam0 = cam0 or cl
  local dc = (cl - cam0) * 1000
  put(dc.x)
  put(dc.y)
  put(dc.z)
  put(abs(dc.y))
  for _, wd in ipairs(wheelList) do
    local p1, p2 = obj:getNodePosition(wd.node1), obj:getNodePosition(wd.node2)
    local axle = (p2 - p1):normalized()
    if axle:dot(l) < 0 then axle = -axle end
    put(atan2(-axle:dot(f), axle:dot(l)) * DEG)
    local _, _, _, down = wd.obj:getSlipVelEnergyDownPeakForceDepthMats()
    put(down)
    local hubV = (obj:getNodeVelocityVector(wd.node1) + obj:getNodeVelocityVector(wd.node2)) * 0.5
    local roll = axle:cross(u):normalized()
    if roll:dot(f) < 0 then roll = -roll end
    local vLong, vLat = hubV:dot(roll), hubV:dot(axle)
    put(atan2(vLat, max(abs(vLong), 0.5)) * DEG)
    local w = (wd.angularVelocity or 0) * (wd.wheelDir or 1)
    put((w * (wd.radius or 0.2) - vLong) / max(abs(vLong), 1))
    put(w)
  end
  for i = #wheelList + 1, #WHEELS do
    for _ = 1, 5 do put(0) end
  end
  for i = 1, 2 do
    local h = steerHydros[i]
    if h then
      put(h.state)
      put(obj:getBeamLength(h.bcid) / obj:getBeamRefLength(h.bcid))
      put(obj:getBeamStress(h.bcid))
    else
      put(0)
      put(0)
      put(0)
    end
  end
  local px, py = obj:getPositionXYZ()
  put(px)
  put(py)
  put(atan2(f.y, f.x))
  return s
end

local function pushRow(row)
  if recording then
    recRows[#recRows + 1] = row
    if t - recStartT >= maxSeconds then M.stop("the log reached " .. maxSeconds .. " s") end
  else
    ringHead = ringHead % ringSize + 1
    ring[ringHead] = row
    ringCount = min(ringCount + 1, ringSize)
  end
end

local function update(dt)
  if ready == nil then
    local ok, res = pcall(setup)
    ready = ok and res or false
    if not ok then log("E", TAG, "logger setup failed: " .. tostring(res)) end
  end
  if not ready then return end
  t = t + dt
  local ok, s = pcall(sample, dt)
  if not ok then
    ready = false
    log("E", TAG, "logger stopped: " .. tostring(s))
    return
  end
  local a = acc
  a.n = a.n + 1
  for i = 1, #s do a.sum[i] = a.sum[i] + s[i] end
  local iv, ic = colIndex.view_yaw_absmax_deg, colIndex.cam_dy_absmax_mm
  a.viewMax = max(a.viewMax, s[iv])
  a.camMax = max(a.camMax, s[ic])
  if t >= nextRow then
    local row = {}
    for i = 1, #s do row[i] = a.sum[i] / a.n end
    row[1] = s[1]
    row[2] = recording and 1 or 0
    row[iv], row[ic] = a.viewMax, a.camMax
    pushRow(row)
    acc = newAcc()
    nextRow = nextRow + rowDt
    if nextRow < t then nextRow = t + rowDt end
  end
end

local function message(text)
  guihooks.message(text, 6, TAG)
  log("I", TAG, text)
end

-- path names the CSV in the user folder. Without it the log goes to folder with the date and time in its name.
local function start(path)
  if not ready then
    message("Orion logger: not ready on this vehicle")
    return nil
  end
  if recording then return recPath end
  recRows = {}
  -- The ring buffer gives the data from before the key press, oldest first.
  for k = 1, ringCount do
    local i = (ringHead - ringCount + k - 1) % ringSize + 1
    recRows[#recRows + 1] = ring[i]
  end
  recording = true
  recStartT = t
  recPath = type(path) == "string" and path or string.format("%s/drive_%s.csv", folder, os.date("%Y%m%d_%H%M%S"))
  message(string.format("Orion logger: recording, with the last %.0f s. Press again to stop.", ringCount / logHz))
  local camPath = recPath:gsub("%.csv$", ".camera.csv")
  obj:queueGameEngineLua(string.format("extensions.load('lhr_orion/camlog') if extensions.lhr__orion_camlog then "
    .. "extensions.lhr__orion_camlog.start(%q) end", camPath))
  return recPath
end

local function stop(reason)
  if not recording then return end
  recording = false
  pendingWrite = {rows = recRows, path = recPath, reason = reason}
  recRows = nil
  ringCount = 0
  obj:queueGameEngineLua("if extensions.lhr__orion_camlog then extensions.lhr__orion_camlog.stop() end")
end

local function toggle()
  if recording then stop("key") else start() end
end

local function fmt(x)
  if x == math.floor(x) and abs(x) < 1e9 then return string.format("%d", x) end
  return string.format("%.6g", x)
end

local function updateGFX(dt)
  local w = pendingWrite
  if not w then return end
  pendingWrite = nil
  local lines = {table.concat(columns, ",")}
  for _, row in ipairs(w.rows) do
    local cells = {}
    for i = 1, #row do cells[i] = fmt(row[i]) end
    lines[#lines + 1] = table.concat(cells, ",")
  end
  if writeFile(w.path, table.concat(lines, "\n") .. "\n") then
    message(string.format("Orion logger: wrote %d rows to %s", #w.rows, w.path))
  else
    message("Orion logger: could not write " .. tostring(w.path))
  end
end

local function reset()
  ready = nil
  t, nextRow = 0, 0
  ring, ringHead, ringCount = {}, 0, 0
  recording, recRows, pendingWrite = false, nil, nil
  viewYaw0, viewPitch0, cam0, lastVel = nil, nil, nil, nil
  if columns then acc = newAcc() end
end

local function init(jbeamData)
  logHz = jbeamData.logHz or 250
  preSeconds = jbeamData.preSeconds or 20
  maxSeconds = jbeamData.maxSeconds or 120
  folder = jbeamData.folder or "lhr_orion/logs"
  rowDt = 1 / logHz
  ringSize = math.max(1, math.floor(preSeconds * logHz))
  setupColumns()
  reset()
end

local function initSecondStage()
  -- Load the game engine side, which logs the camera, so that it also keeps a ring buffer from the start.
  obj:queueGameEngineLua("extensions.load('lhr_orion/camlog')")
end

M.init = init
M.initSecondStage = initSecondStage
M.reset = reset
M.update = update
M.updateGFX = updateGFX
M.toggle = toggle
M.start = start
M.stop = stop
M.columns = function() return columns end
M.isRecording = function() return recording end

return M
