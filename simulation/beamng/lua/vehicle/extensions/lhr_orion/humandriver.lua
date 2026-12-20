-- Human-like showcase driver (approach B). It drives as a person does, not as a servo.
--
-- Steering: the driver looks ahead along the racing line and steers from what it sees. The feedforward is the mean
-- line curvature in a time window ahead (preview), turned into a handwheel angle by the rack and the understeer
-- gradient. Line and heading errors come back slowly (path feedback well under 1 Hz), so there is no fast yaw loop
-- to chatter. In a slide the hands aim the front wheels along the front axle's path plus a little grip angle, as a
-- driver catches a slide, and damp the slide with what they feel in yaw. All of it goes through a second-order
-- neuromuscular filter (about 2.8 Hz) and a rate limit (400 deg/s, up to 900 deg/s in a catch).
-- Pedals: one planned acceleration from the speed profile ahead. Lift first (this car regenerates about 3 m/s2 off
-- throttle), then one squeeze of the brake per braking zone that trails off. Pedal modes change only with hysteresis
-- and a dwell time. Both pedals go through a foot filter. Traction control and the wheel-lock limit are smooth caps
-- on the pedal targets, not switches.
-- Start: a settle pre-roll on the parking brake, so the car is at rest, then a progressive launch.
local M = {}

local csvlib = require('csvlib')

local abs, atan, atan2, max, min, floor, sqrt = math.abs, math.atan, math.atan2, math.max, math.min, math.floor, math.sqrt
local DEG = 180 / math.pi
local G = 9.81
local TWO_PI = 2 * math.pi

local COLUMNS = {
  "t_s", "phase", "x_m", "y_m", "heading_rad", "pitch_deg", "speed_mps", "vlat_mps", "beta_deg", "yaw_rate_radps",
  "ay_mps2", "e_m", "echi_deg", "index", "lap", "mode", "vref_mps", "acmd_mps2", "kff_inv_m", "kcmd_inv_m",
  "hw_tgt_deg", "hw_cmd_deg", "handwheel_deg", "steering_input", "throttle", "brake", "pedal_mode", "th_cap",
  "br_cap", "wheelspeed_mps", "rear_slip", "front_slip", "drift_w", "slide_w",
}

local run = nil
local lastStatus = {state = "idle"}

local function clamp(x, a, b) if x < a then return a elseif x > b then return b end return x end
local function sign(x) if x > 0 then return 1 elseif x < 0 then return -1 end return 0 end
local function wrapPi(a)
  while a > math.pi do a = a - TWO_PI end
  while a < -math.pi do a = a + TWO_PI end
  return a
end
local function smoothstep(x) x = clamp(x, 0, 1) return x * x * (3 - 2 * x) end

-- Mean surface speed of the wheels whose name starts with the letter, m/s; and the lowest of them.
local function wheelSpeeds(letter)
  local sum, n, lo = 0, 0, 1e9
  for k = 0, (wheels.wheelCount or 0) - 1 do
    local w = wheels.wheels[k]
    if w and w.name and w.name:sub(1, 1) == letter then
      local s = abs(w.angularVelocity or 0) * (w.radius or 0.2)
      sum, n, lo = sum + s, n + 1, min(lo, s)
    end
  end
  if n == 0 then return 0, 0 end
  return sum / n, lo
end

-- A second-order filter with a rate limit: the hands on the wheel, or a foot on a pedal. s = {x, v}.
local function filter2(s, target, hz, zeta, rateLim, dt)
  local wn = TWO_PI * hz
  local acc = wn * wn * (target - s.x) - 2 * zeta * wn * s.v
  s.v = clamp(s.v + acc * dt, -rateLim, rateLim)
  s.x = s.x + s.v * dt
  return s.x
end

local function writeStatus(extra)
  lastStatus = {state = run and run.state or "idle", phase = run and run.phase or "", t_s = run and run.t or 0,
    launch_t_s = run and run.tLaunch or 0, lap = run and run.lap or 0, index = run and run.i or 0,
    message = run and run.message or "", laps = run and run.lapTimes or {}, max_e_m = run and run.maxE or 0,
    max_beta_deg = run and run.maxBeta or 0, rows = run and run.rows or 0}
  if extra then for k, v in pairs(extra) do lastStatus[k] = v end end
  if run and run.statusPath then jsonWriteFile(run.statusPath, lastStatus, true) end
end

local function finish(state, message)
  run.state = state
  run.message = message
  input.event("throttle", 0, FILTER_DIRECT)
  input.event("brake", state == "done" and 0.3 or 1, FILTER_DIRECT)
  run.pendingWrite = true
end

local function idx(j)
  local n = run.L.n
  return (j - 1) % n + 1
end

-- The nearest line point in a window around the last one. A wrap past the end counts a lap.
local function locate(px, py)
  local L, best, bi = run.L, 1e18, run.i
  for d = -20, 80 do
    local j = idx(run.i + d)
    local dx, dy = px - L.x[j], py - L.y[j]
    local dd = dx * dx + dy * dy
    if dd < best then best, bi = dd, j end
  end
  local d = bi - run.i
  if d < -L.n / 2 then d = d + L.n elseif d > L.n / 2 then d = d - L.n end
  run.adv = run.adv + d
  if run.adv >= L.n then
    run.adv = run.adv - L.n
    run.lap = run.lap + 1
    run.lapTimes[#run.lapTimes + 1] = run.t - run.lapStart
    run.lapStart = run.t
  end
  run.i = bi
  return bi
end

-- Mean of an array over the line points from q1 to q2 ahead of i.
local function meanAhead(arr, i, q1, q2)
  local s = 0
  for q = q1, q2 do s = s + arr[idx(i + q)] end
  return s / (q2 - q1 + 1)
end

local function hwFromCurvature(p, k, speed)
  return (p.rack_ratio or 4.0) * atan((p.wheelbase_m or 1.5494) * k) * DEG + (p.gus_deg_g or 17) * speed * speed * k / G
end

local function step(dt)
  run.t = run.t + dt
  local p, L = run.p, run.L
  local px, py = obj:getPositionXYZ()
  local fx, fy, fz = obj:getDirectionVectorXYZ()
  local ux, uy, uz = obj:getDirectionVectorUpXYZ()
  local lx, ly, lz = uy * fz - uz * fy, uz * fx - ux * fz, ux * fy - uy * fx
  local vx, vy, vz = obj:getVelocityXYZ()
  local v = vx * fx + vy * fy + vz * fz
  local vlat = vx * lx + vy * ly + vz * lz
  -- What the driver feels: yaw rate and side velocity through a short filter (the ref nodes ring at the tire rate).
  local a = min(dt / (p.feel_filter_s or 0.03), 1)
  run.rf = run.rf + a * (-obj:getYawAngularVelocity() - run.rf)
  run.vlf = run.vlf + a * (vlat - run.vlf)
  local r = run.rf
  local heading = atan2(fy, fx)
  local pitch = math.asin(clamp(fz, -1, 1)) * DEG
  local speed = sqrt(vx * vx + vy * vy)
  local beta = speed > 2 and atan2(vlat, max(v, 0.1)) or 0
  run.ayf = run.ayf + min(dt / 0.05, 1) * (r * speed - run.ayf)

  local i = locate(px, py)
  -- Tangent from a 2 m chord, so a few cm of zigzag between line points cannot step the heading error.
  local j0, j = idx(i - 2), idx(i + 2)
  local tx, ty = L.x[j] - L.x[j0], L.y[j] - L.y[j0]
  local tl = sqrt(tx * tx + ty * ty)
  tx, ty = tx / tl, ty / tl
  local e = (px - L.x[i]) * -ty + (py - L.y[i]) * tx
  if L.eoff then e = e - L.eoff[i] end
  -- Course angle from the felt side velocity, faded in from walking pace so it cannot jump at a threshold.
  local chi = heading + atan2(run.vlf, max(v, 1)) * smoothstep((speed - 1) / 3)
  local echi = wrapPi(chi - atan2(ty, tx))
  local mode = L.m[i]

  local steerIn, throttle, brake = 0, 0, 0
  local kff, kcmd, hwT, vref, acmd = 0, 0, 0, 0, 0
  local wsr, _ = wheelSpeeds("R")
  local wsf, wsfLo = wheelSpeeds("F")

  if run.phase == "settle" then
    -- The car sits on the parking brake with the wheel straight, so the car and its suspension come to rest.
    input.event("parkingbrake", 1, FILTER_DIRECT)
    if run.t >= (p.settle_s or 2.5) then
      run.phase = "drive"
      run.tLaunch = run.t
      run.lapStart = run.t
      input.event("parkingbrake", 0, FILTER_DIRECT)
    end
  else
    if abs(e) > (p.lost_m or 6) then finish("lost", string.format("%.1f m off the line at index %d", e, i)) return end
    if abs(beta) * DEG > (p.spin_deg or 70) then finish("spin", string.format("sideslip %.0f deg at index %d", beta * DEG, i)) return end
    if run.t > (p.time_limit_s or 300) then finish("timeout", "time limit") return end
    if run.lap >= (p.laps or 1) then finish("done", "laps done") return end
    local tDrive = run.t - run.tLaunch

    -- Steering. Preview: the mean curvature of the line in a time window ahead.
    local vc = max(speed, p.v_min_ctrl or 5)
    local q1 = floor(vc * (p.ff_t1_s or 0.05) / L.ds + 0.5)
    local q2 = max(q1, floor(vc * (p.ff_t2_s or 0.40) / L.ds + 0.5))
    kff = meanAhead(L.k, i, q1, q2)
    -- Slow path feedback: spatial gains from a time bandwidth, so a correction takes about the same time at any speed.
    local vg = max(speed, p.v_gain_min or 6)
    local ws = (p.fb_w_radps or 3.5) / vg
    run.eI = clamp(run.eI - (p.fb_ki or 0.4) * ws * ws * e * dt, -(p.fb_i_max or 0.02), p.fb_i_max or 0.02)
    kcmd = kff - ws * ws * e - 2 * (p.fb_zeta or 1.0) * ws * echi + run.eI
    local kmax = min(p.k_max or 0.3, (p.ay_cap or 12) / max(speed * speed, 1))
    kcmd = clamp(kcmd, -kmax, kmax)
    local hwN = hwFromCurvature(p, kcmd, speed)
    -- Past the angle the corner needs plus a margin, more lock only scrubs the front. Hold it and lift instead.
    local cap = abs(hwFromCurvature(p, kff, speed)) + (p.hw_margin_deg or 40)
    if abs(hwN) > cap then
      hwN = sign(hwN) * cap
      run.usScale = max(p.us_min or 0.85, run.usScale - (p.us_rate or 0.3) * dt)
    else
      run.usScale = min(1, run.usScale + (p.us_recover or 0.3) * dt)
    end

    -- Slide zones. The slide's direction is fixed when the zone starts.
    local slide = mode > 0
    if slide and not run.slideTurn then
      run.slideTurn = sign(L.k[i] ~= 0 and L.k[i] or kff)
      run.slideT0 = run.t
      run.bI = 0
    end
    if not slide and run.slideTurn and run.slideW <= 0 then run.slideTurn = nil end
    -- Catch: counter-steer by the sideslip past what the corner needs, so the front keeps its slip angle as the
    -- rear steps out (a driver steers where the car is going), plus a little damping from how fast it steps out.
    -- The sideslip a gripping car has in this corner: kinematic, less the rear slip angle that grows with ay.
    local bref = atan((p.b_rear_m or 0.63) * kff) - (p.beta_ay_deg or 0.55) / DEG * clamp(speed * speed * kff, -10, 10)
    local bdev = beta - bref
    local bdb = (p.cs_deadband_deg or 2.5) / DEG
    local bx = sign(bdev) * max(abs(bdev) - bdb, 0)
    run.bdot = run.bdot + min(dt / (p.bdot_filter_s or 0.06), 1) * ((beta - run.betaPrev) / dt - run.bdot)
    run.betaPrev = beta
    local cs = (p.cs_gain or 1.0) * bx + (p.cs_damp_s or 0.12) * run.bdot * smoothstep(abs(bx) * DEG / 3)
    -- The hands stay in catch mode a while after the slide is caught, so they settle without a swing.
    local wbRaw = smoothstep(abs(bx) * DEG / (p.catch_w_deg or 8))
    if wbRaw > run.wb then run.wb = wbRaw
    else run.wb = run.wb + min(dt / (p.catch_release_s or 0.5), 1) * (wbRaw - run.wb) end
    -- The counter-steer itself also releases gently.
    local csRaw = cs
    if abs(csRaw) < abs(run.csf) then cs = run.csf + min(dt / (p.cs_release_s or 0.12), 1) * (csRaw - run.csf) end
    run.csf = cs
    hwT = clamp(hwN + (p.rack_ratio or 4.0) * cs * DEG, -run.lock, run.lock)
    -- The hands: second-order neuromuscular filter and a rate limit that opens up in a catch.
    local rate = (p.rate_dps or 400) + ((p.rate_catch_dps or 900) - (p.rate_dps or 400)) * run.wb
    filter2(run.hws, hwT, (p.nm_hz or 2.8) + ((p.nm_catch_hz or 4.0) - (p.nm_hz or 2.8)) * run.wb,
      p.nm_zeta or 0.8, rate, dt)
    run.hws.x = clamp(run.hws.x, -run.lock, run.lock)
    steerIn = clamp(-run.hws.x / run.lock, -1, 1)

    -- Pedals. The planned acceleration: the profile's speed a little ahead and its mean acceleration over a window.
    local qv = floor(vc * (p.v_preview_s or 0.35) / L.ds + 0.5)
    local sc = (p.speed_scale or 1) * run.usScale
    vref = L.v[idx(i + qv)] * sc
    local qa1 = floor(vc * (p.a_t1_s or 0.05) / L.ds + 0.5)
    local qa2 = max(qa1, floor(vc * (p.a_t2_s or 0.6) / L.ds + 0.5))
    local aff = meanAhead(L.a, i, qa1, qa2) * sc * sc
    local ev = vref - speed
    run.vI = clamp(run.vI + (p.kv_i or 0.5) * ev * dt, -(p.kv_i_max or 1.5), p.kv_i_max or 1.5)
    acmd = aff + (p.kv or 1.0) * ev + run.vI
    -- Pedal mode with hysteresis and a dwell time: a foot does not hop between the pedals.
    local coast = p.coast_mps2 or 3.0
    local dwell = run.t - run.pmodeT
    if run.pmode == 0 then
      if acmd < -(coast + (p.brake_on_mps2 or 0.8)) and (dwell > (p.dwell_s or 0.8) or acmd < -(coast + 4)) and speed > 3 then
        run.pmode, run.pmodeT = 1, run.t
      end
    else
      if (acmd > -(coast - (p.brake_off_mps2 or 0.6)) and dwell > (p.brake_min_s or 0.5)) or speed < 2 then
        run.pmode, run.pmodeT = 0, run.t
      end
    end
    local thTgt, brTgt = 0, 0
    if run.pmode == 0 then
      thTgt = clamp((acmd + coast) / (p.th_gain_mps2 or 12.5), 0, 1)
      run.brHold = 0
    else
      -- One squeeze: the brake stays on until the zone ends, so there is no on/off inside it.
      brTgt = clamp((-coast - acmd) / (p.br_gain_mps2 or 14), p.br_floor or 0.03, p.br_max or 0.22)
      run.vI = min(run.vI, 0)
    end

    -- Exit slide: squeeze the throttle on to step the rear out, then hold the sideslip with the throttle.
    run.slideW = clamp(run.slideW + (slide and 1 or -1) * dt / (slide and (p.slide_in_s or 0.25) or (p.slide_out_s or 0.5)), 0, 1)
    if run.slideW > 0 and run.slideTurn then
      local bs = -beta * run.slideTurn * DEG
      local tgt = (slide and L.bt[i] > 0) and (L.bt[i] + (p.beta_offset_deg or 0)) or (p.beta_exit_deg or 18)
      run.bI = clamp(run.bI + (p.kb_i or 0.02) * (tgt - bs) * dt, -(p.kb_i_max or 0.15), p.kb_i_max or 0.15)
      local bsdot = -run.bdot * run.slideTurn * DEG
      local thS = (p.th_exit or 0.3) + (p.kb or 0.012) * (tgt - bs) - (p.kbd or 0.004) * bsdot + run.bI
      local vs = vref * ((slide and L.vsc[i] > 0) and L.vsc[i] or 1.1)
      local cutM = (slide and L.cut[i] > 0) and L.cut[i] or 2.0
      thS = thS - (p.k_over or 0.3) * max(speed - vs - cutM, 0)
      -- Running wide of the aim: ease the throttle, so the slide tightens its line.
      thS = thS - (p.k_wide_th or 0.25) * max(-e * run.slideTurn - (p.wide_db_m or 0.3), 0)
      local tz = run.t - (run.slideT0 or run.t)
      if tz < (p.kick_s or 0.5) and bs < tgt * 0.4 then thS = max(thS, (p.th_kick or 0.5) * smoothstep(tz / (p.kick_s or 0.5))) end
      if bs > (p.beta_max_deg or 28) then thS = thS - (p.k_beta_max or 0.08) * (bs - (p.beta_max_deg or 28)) end
      thS = clamp(thS, 0, 1)
      thTgt = (1 - run.slideW) * thTgt + run.slideW * thS
      brTgt = (1 - run.slideW) * brTgt
      if run.slideW > 0.5 then run.pmode, run.pmodeT = 0, run.t end
    end

    -- Launch: a progressive squeeze, as a driver feeds in the power from rest.
    if speed < (p.launch_v or 8) then
      thTgt = min(thTgt, ((p.th_launch or 0.42) + (p.th_launch_per_mps or 0.035) * speed) * smoothstep(tDrive / (p.launch_s or 1.0)))
    end

    -- Throttle limits, as a driver judges them. All of them set one cap. It drops at once, holds a moment, then
    -- rises slowly: a lift and a roll back on, never a flutter.
    run.slipf = run.slipf + min(dt / (p.slip_filter_s or 0.03), 1) * ((wsr - speed) / max(speed, 3) - run.slipf)
    run.ayAbs = run.ayAbs + min(dt / 0.1, 1) * (abs(r * speed) - run.ayAbs)
    -- Friction circle of the rear: what lateral grip the corner asks for now and just ahead leaves for drive.
    local ayPlan = speed * speed * abs(meanAhead(L.k, i, 0, max(1, floor(vc * 0.5 / L.ds))))
    local ayUse = max(ayPlan, run.ayAbs)
    local fc = 1 - (p.fc_drop or 0.85) * clamp(ayUse / (p.fc_ay or 9.0), 0, 1) ^ 2
    fc = fc + (1 - fc) * run.slideW
    -- Wheelspin: below the throttle now, by how far the slip is past its target.
    local sTgt = (p.slip_target or 0.08) + ((p.slip_slide or 0.3) - (p.slip_target or 0.08)) * run.slideW
    local cSlip = run.ths.x - (p.k_slip or 0.8) * max(run.slipf - sTgt, 0)
    if run.slipf <= sTgt then cSlip = 1 end
    cSlip = max(cSlip, p.slip_cap_floor or 0.25)
    -- Rotation: the sideslip, and how fast it grows, toward the outside of the turn.
    local rs = clamp(r / 0.3, -1, 1)
    local bos = -beta * DEG * rs
    local bosDot = -run.bdot * DEG * rs
    local slideTgt = (run.slideW > 0 and L.bt[i] > 0) and L.bt[i] or 0
    local allow = (p.beta_allow_deg or 3) + max(slideTgt + (p.beta_allow_slide_deg or 2) - (p.beta_allow_deg or 3), 0) * run.slideW
    local cBeta = 1 - (p.k_beta_th or 0.12) * (bos - allow)
    local rateAllow = (p.bdot_allow_dps or 10) + (p.bdot_allow_slide_dps or 40) * run.slideW
    local cRate = 1 - (p.k_bdot_th or 0.02) * (bosDot - rateAllow)
    local cNow = clamp(min(fc, cSlip, cBeta, cRate), 0, 1)
    if cNow < run.cap then
      run.cap, run.capHold = cNow, p.cap_hold_s or 0.25
    elseif run.capHold > 0 then
      run.capHold = run.capHold - dt
    elseif cNow > run.cap + (p.cap_rise_margin or 0.06) or run.cap >= 1 then
      run.cap = min(cNow, run.cap + (p.cap_rise or 0.8) * dt)
    end
    thTgt = min(thTgt, run.cap)
    local thCap = run.cap
    -- Lock: the brake target may rise only while the slowest front wheel stays near the road speed.
    run.lockf = run.lockf + min(dt / 0.03, 1) * ((wsfLo - speed) / max(speed, 3) - run.lockf)
    local lTgt = p.lock_slip or 0.15
    run.bc = clamp(run.bc + (p.bc_ki or 0.8) * (run.lockf + lTgt) * dt, 0.03, 1)
    local brCap = clamp(run.bc + (p.bc_kp or 0.2) * (run.lockf + lTgt), 0, 1)
    brTgt = min(brTgt, brCap)
    run.thCap, run.brCap = thCap, brCap

    -- One right foot: the brake waits until the throttle is up, and the throttle waits for the brake.
    if run.ths.x > 0.04 then brTgt = 0 end
    if run.brs.x > 0.02 then thTgt = 0 end
    -- The feet: a second-order filter and rate limits a foot can manage.
    throttle = clamp(filter2(run.ths, thTgt, p.th_hz or 2.0, p.th_zeta or 1.0, p.th_rate or 4, dt), 0, 1)
    brake = clamp(filter2(run.brs, brTgt, p.br_hz or 2.5, p.br_zeta or 1.0, p.br_rate or 5, dt), 0, 1)
    if speed < 1.5 and run.pmode == 0 then brake = 0 end
    run.frontSlip = run.lockf
  end

  input.event("steering", steerIn, FILTER_DIRECT)
  input.event("throttle", throttle, FILTER_DIRECT)
  input.event("brake", brake, FILTER_DIRECT)

  if run.phase == "drive" then
    run.maxE = max(run.maxE, abs(e))
    run.maxBeta = max(run.maxBeta, abs(beta) * DEG)
  end
  if run.t >= run.nextLog then
    run.nextLog = run.nextLog + run.logDt
    local ev = electrics.values
    run.csv:add(run.t, run.phase == "settle" and 0 or 1, px, py, heading, pitch, speed, vlat, beta * DEG, r, run.ayf,
      e, echi * DEG, i, run.lap, mode, vref, acmd, kff, kcmd, hwT, run.hws.x, ev.steering or 0, ev.steering_input or 0,
      throttle, brake, run.pmode, run.thCap or 0, run.brCap or 0, ev.wheelspeed or 0, run.slipf or 0,
      run.frontSlip or 0, run.wb or 0, run.slideW or 0)
    run.rows = run.rows + 1
  end
end

local function onPhysicsStep(dt)
  if not run or run.state ~= "running" then return end
  local ok, err = pcall(step, dt)
  if not ok then finish("failed", "error: " .. tostring(err)) end
end

local function updateGFX(dt)
  if not run then return end
  if run.pendingWrite then
    run.pendingWrite = false
    if run.rows > 0 then writeFile(run.csvPath, run.csv:dump()) end
    writeStatus()
  elseif run.state == "running" then
    run.statusT = (run.statusT or 0) + dt
    if run.statusT > 0.5 then run.statusT = 0 writeStatus() end
  end
end

local function start(params)
  local L = params.line
  local n = #L.x
  local line = {x = L.x, y = L.y, k = L.k, v = L.v, a = L.a, m = L.m, bt = L.bt, vsc = L.vsc, cut = L.cut,
    eoff = L.eoff, n = n, ds = L.ds}
  run = {p = params.gains or {}, L = line, state = "running", phase = "settle", t = 0, tLaunch = 0, i = 1, lap = 0,
    lapStart = 0, lapTimes = {}, rf = 0, vlf = 0, ayf = 0, eI = 0, vI = 0, bI = 0, adv = 0, tc = 0.3, slipf = 0,
    usScale = 1, lockf = 0, bc = 0.3, wb = 0, bdot = 0, betaPrev = 0, csf = 0, ayAbs = 0, cap = 1, capHold = 0, slideW = 0, pmode = 0, pmodeT = 0, brHold = 0,
    hws = {x = 0, v = 0}, ths = {x = 0, v = 0}, brs = {x = 0, v = 0},
    maxE = 0, maxBeta = 0, rows = 0, csvPath = params.csv, statusPath = params.status,
    logDt = 1 / (params.log_hz or 100), nextLog = 0, message = ""}
  run.lock = (v.data.input and v.data.input.steeringWheelLock) or params.steer_lock_deg or 120.8
  run.csv = csvlib.newCSV(unpack(COLUMNS))
  local px, py = obj:getPositionXYZ()
  local best = 1e18
  for j = 1, n do
    local dx, dy = px - L.x[j], py - L.y[j]
    if dx * dx + dy * dy < best then best, run.i = dx * dx + dy * dy, j end
  end
  run.p.laps = params.laps or 1
  if params.skip_rtd ~= false then
    local rtd = controller.getController("lhr_orion_rtd")
    if rtd and rtd.skip then rtd.skip() end
  end
  input.event("parkingbrake", 1, FILTER_DIRECT)
  input.event("throttle", 0, FILTER_DIRECT)
  input.event("brake", 0, FILTER_DIRECT)
  input.event("steering", 0, FILTER_DIRECT)
  writeStatus()
  return "started at index " .. run.i .. " lock " .. run.lock
end

local function stop()
  if run and run.state == "running" then finish("stopped", "stopped") end
end

local function status() return lastStatus end

local function onReset()
  if run and run.state == "running" then finish("failed", "vehicle reset") end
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
