-- Keeps the cones that python -m beamng.course placed, so the next course can delete them or put them back. It counts
-- hit cones as FSAE scores them: a cone counts once it moves more than 0.1 m from where it settled or tips more than
-- 30 deg from the way it settled. A cone that starts on its side, as a pointer does, is not a hit for lying there.
-- A visual-only cone is a static shape that the car drives through. It counts once the car's footprint, a rectangle
-- around the ref node (setFootprint), touches one of its circles. course/ghost.py footprint_space() is the reference.
-- It times the laps at the start gate in simulated time and shows both on screen. It also counts frames and
-- cone motion for the cone performance check. course/score.py is the reference model of these rules, and
-- python -m beamng.course sends its numbers with setRules().
local M = {}

local HIT_MOVE_M = 0.1
local HIT_TILT_COS = math.cos(math.rad(30))
local SETTLE_S = 2.0
local SHOW_S = 0.25

local cones = {}
local gate = nil
-- Ahead of and behind the ref node, and half the width, in m.
local footFront, footBack, footHalf = nil, nil, nil
local frames, realS, simS, worstS = 0, 0, 0, 0
local settleLeft = nil
local hits, simClock, lapStart, lapHits, lastSide = 0, 0, nil, 0, nil
local lastX, lastY = nil, nil
local laps = {}
local showLeft = 0

local function resetScore()
  hits, lapStart, lapHits, lastSide = 0, nil, 0, nil
  laps = {}
  for _, c in ipairs(cones) do c.hit = false end
end

-- x, y, z (the ref node) and rot are the spawn pose, so reset() can put the cone back in it.
local function add(id, x, y, z, rot)
  cones[#cones + 1] = {id = id, x = x, y = y, z = z, rot = rot, hit = false}
  settleLeft = SETTLE_S
end

-- The gate runs from a to b. f is the driving direction through it.
local function setGate(ax, ay, bx, by, fx, fy)
  local len = math.sqrt((bx - ax) ^ 2 + (by - ay) ^ 2)
  gate = {ax = ax, ay = ay, ux = (bx - ax) / len, uy = (by - ay) / len, len = len, fx = fx, fy = fy}
  lastSide = nil
end

-- A visual-only cone: the id of its static shape and the circles {x, y, r} of its plan footprint.
local function addStatic(id, circles)
  cones[#cones + 1] = {id = id, static = true, circles = circles, hit = false}
end

local function setFootprint(front, back, halfWidth)
  footFront, footBack, footHalf = front, back, halfWidth
end

local function setRules(moveM, tiltDeg, settleS)
  HIT_MOVE_M, HIT_TILT_COS, SETTLE_S = moveM, math.cos(math.rad(tiltDeg)), settleS
end

local function clear()
  local n = 0
  for _, c in ipairs(cones) do
    local o = c.static and scenetree.findObjectById(c.id) or be:getObjectByID(c.id)
    if o then o:delete() n = n + 1 end
  end
  cones, gate, settleLeft = {}, nil, nil
  resetScore()
  return n
end

local function settle()
  for _, c in ipairs(cones) do
    if not c.static then
      local x, y, z = be:getObjectOOBBCenterXYZ(c.id)
      local o = be:getObjectByID(c.id)
      if x then c.rest = {x, y, z} end
      if o then
        local up = o:getDirectionVectorUp()
        c.restUp = {up.x, up.y, up.z}
      end
    end
  end
  settleLeft = nil
  return #cones
end

-- Puts every cone back where it was placed and starts the score again.
local function reset()
  local upright = quatFromDir(vec3(0, 1, 0), vec3(0, 0, 1))
  for _, c in ipairs(cones) do
    local o = not c.static and be:getObjectByID(c.id)
    local q = c.rot or upright
    if o then o:setPosRot(c.x, c.y, c.z, q.x, q.y, q.z, q.w) end
    c.rest, c.restUp = nil, nil
  end
  resetScore()
  settleLeft = SETTLE_S
  return #cones
end

local function checkHits()
  for _, c in ipairs(cones) do
    if not c.static and c.rest and not c.hit then
      local x, y, z = be:getObjectOOBBCenterXYZ(c.id)
      local o = be:getObjectByID(c.id)
      local moved = not x or (x - c.rest[1]) ^ 2 + (y - c.rest[2]) ^ 2 + (z - c.rest[3]) ^ 2 > HIT_MOVE_M ^ 2
      local up, r = o and o:getDirectionVectorUp(), c.restUp or {0, 0, 1}
      local tipped = up and up.x * r[1] + up.y * r[2] + up.z * r[3] < HIT_TILT_COS
      if moved or tipped then
        c.hit = true
        hits = hits + 1
      end
    end
  end
end

-- The space between the car's footprint and a circle, as in ghost.footprint_space(). Zero or less is a hit.
local function footprintSpace(p, fx, fy, x, y, r)
  local rx, ry = x - p.x, y - p.y
  local along = rx * fx + ry * fy
  local across = -rx * fy + ry * fx
  local dx = math.max(-footBack - along, along - footFront, 0)
  local dy = math.max(math.abs(across) - footHalf, 0)
  return math.sqrt(dx * dx + dy * dy) - r
end

local function checkStaticHits()
  local v = be:getPlayerVehicle(0)
  if not v or not footFront then return end
  local p = v:getPosition()
  local d = v:getDirectionVector()
  local len = math.sqrt(d.x * d.x + d.y * d.y)
  if len < 1e-6 then return end
  local fx, fy = d.x / len, d.y / len
  local reach = math.max(footFront, footBack) + footHalf + 1
  for _, c in ipairs(cones) do
    if c.static and not c.hit then
      for _, k in ipairs(c.circles) do
        if math.abs(k[1] - p.x) < reach and math.abs(k[2] - p.y) < reach
            and footprintSpace(p, fx, fy, k[1], k[2], k[3]) <= 0 then
          c.hit = true
          hits = hits + 1
          break
        end
      end
    end
  end
end

local function checkGate()
  local v = be:getPlayerVehicle(0)
  if not gate or not v then return end
  local p = v:getPosition()
  local side = (p.x - gate.ax) * gate.fx + (p.y - gate.ay) * gate.fy
  if lastSide and lastSide < 0 and side >= 0 then
    -- Check the point where the car crossed the line, as score.Gate.crossing() does, not where it is now.
    local f = -lastSide / (side - lastSide)
    local cx, cy = lastX + f * (p.x - lastX), lastY + f * (p.y - lastY)
    local along = (cx - gate.ax) * gate.ux + (cy - gate.ay) * gate.uy
    if along >= -1 and along <= gate.len + 1 then
      if lapStart then laps[#laps + 1] = {t = simClock - lapStart, hits = hits - lapHits} end
      lapStart, lapHits = simClock, hits
    end
  end
  lastSide, lastX, lastY = side, p.x, p.y
end

local function text()
  local parts = {string.format("Cones hit: %d", hits)}
  if lapStart then parts[#parts + 1] = string.format("Lap: %.2f s", simClock - lapStart) end
  local last = laps[#laps]
  if last then parts[#parts + 1] = string.format("Last: %.2f s, %d cones", last.t, last.hits) end
  local best
  for _, l in ipairs(laps) do
    if not best or l.t < best then best = l.t end
  end
  if best then parts[#parts + 1] = string.format("Best: %.2f s", best) end
  return table.concat(parts, "  |  ")
end

local function onUpdate(dtReal, dtSim, dtRaw)
  frames = frames + 1
  realS = realS + dtReal
  simS = simS + dtSim
  simClock = simClock + dtSim
  if dtReal > worstS then worstS = dtReal end
  if settleLeft then
    settleLeft = settleLeft - dtSim
    if settleLeft <= 0 then settle() end
  elseif #cones > 0 then
    checkHits()
  end
  checkStaticHits()
  checkGate()
  showLeft = showLeft - dtReal
  if showLeft <= 0 and (#cones > 0 or gate) then
    showLeft = SHOW_S
    guihooks.message(text(), 1, "lhr_course")
  end
end

local function stats(restart)
  local drift, lost = 0, 0
  for _, c in ipairs(cones) do
    local p = c.rest
    local x, y, z
    if not c.static then x, y, z = be:getObjectOOBBCenterXYZ(c.id) end
    if p and x then
      local d = math.sqrt((x - p[1]) ^ 2 + (y - p[2]) ^ 2 + (z - p[3]) ^ 2)
      if d > drift then drift = d end
    elseif p then
      lost = lost + 1
    end
  end
  local out = jsonEncode({cones = #cones, frames = frames, real_s = realS, sim_s = simS, max_frame_s = worstS,
    max_drift_m = drift, lost = lost, hits = hits, laps = laps, text = text()})
  if restart then frames, realS, simS, worstS = 0, 0, 0, 0 end
  return out
end

M.onUpdate = onUpdate
M.add = add
M.addStatic = addStatic
M.setFootprint = setFootprint
M.setGate = setGate
M.setRules = setRules
M.clear = clear
M.settle = settle
M.reset = reset
M.stats = stats

return M
