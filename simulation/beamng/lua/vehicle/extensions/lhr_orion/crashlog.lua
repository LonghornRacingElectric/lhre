local M = {}

local sqrt = math.sqrt

local rec = nil

local function nodeName(cid)
  local n = v.data.nodes[cid]
  return (n and n.name) or ("#" .. tostring(cid))
end

local function positions()
  local out = {}
  for _, n in ipairs(rec.nodes) do
    local p = obj:getNodePosition(n.cid)
    out[n.name] = {p.x, p.y, p.z}
  end
  return out
end

local function start(p)
  local beams, nodes, chassis = {}, {}, {}
  for _, b in pairs(v.data.beams or {}) do
    if b.cid and b.id1 and b.id2 then
      beams[#beams + 1] = {cid = b.cid, name = nodeName(b.id1) .. "-" .. nodeName(b.id2), hi = 0, lo = 0, tHi = 0,
        tLo = 0, rest = obj:getBeamRestLength(b.cid), group = b.breakGroup}
    end
  end
  for cid, n in pairs(v.data.nodes or {}) do
    nodes[#nodes + 1] = {cid = cid, name = nodeName(cid), mass = obj:getNodeMass(cid), peak = 0, tPeak = 0}
  end
  local bars = {}
  for cid, t in pairs(v.data.torsionbars or {}) do
    bars[#bars + 1] = {cid = cid, name = t.name or ("#" .. tostring(cid)), spring = t.spring or 0, peak = 0, tPeak = 0}
  end
  table.sort(bars, function(a, b) return a.cid < b.cid end)
  table.sort(beams, function(a, b) return a.cid < b.cid end)
  local names = {}
  for _, b in ipairs(beams) do names[b.cid] = b.name end
  table.sort(nodes, function(a, b) return a.cid < b.cid end)
  local sec = v.data.lhr_orion_chassis
  for _, n in ipairs(sec and sec.chassisNodes_nodes or {}) do
    local cid = type(n) == "table" and n.cid or n
    chassis[#chassis + 1] = {cid, obj:getNodeMass(cid)}
  end
  local ring = p.ring_steps or 200
  rec = {path = p.path, names = names, t = 0, ring = ring, k = 0, nodes = nodes, beams = beams, chassis = chassis,
    bars = bars,
    divergeSpeed = p.diverge_mps or 60, freezeSpeed = p.freeze_mps or 1000, freezeAfter = p.freeze_after_steps or 20,
    diverged = {}, broken = {}, ringT = {}, ringN = {}, ringB = {},
    snapEvery = p.snapshot_s or 0.05, nextSnap = 0, stopped = false, ringPositions = p.ring_positions}
  rec.ringP = {}
  for i = 1, ring do
    rec.ringN[i], rec.ringB[i], rec.ringP[i], rec.ringT[i] = {}, {}, {}, -1
  end
  rec.scratchN, rec.scratchB, rec.scratchP = {}, {}, {}
  rec.pos0 = positions()
  rec.snap, rec.snapT = rec.pos0, 0
  return #beams .. " beams, " .. #nodes .. " nodes"
end

local function chassisVelocity()
  local mt, vx, vy, vz = 0, 0, 0, 0
  for _, c in ipairs(rec.chassis) do
    local x, y, z = obj:getNodeVelocityVectorXYZ(c[1])
    mt, vx, vy, vz = mt + c[2], vx + c[2] * x, vy + c[2] * y, vz + c[2] * z
  end
  if mt <= 0 then return obj:getVelocityXYZ() end
  return vx / mt, vy / mt, vz / mt
end

local function step(dt, t)
  if not rec or rec.stopped then return end
  rec.t = t
  local vx, vy, vz = chassisVelocity()
  local ox, oy, oz = obj:getPositionXYZ()
  -- The ring stops a few steps after the first runaway node, so it keeps the steps that led there.
  local ringOn = rec.freezeLeft == nil or rec.freezeLeft > 0
  if rec.freezeLeft then rec.freezeLeft = rec.freezeLeft - 1 end
  local slotN, slotB, slotP = rec.scratchN, rec.scratchB, rec.scratchP
  if ringOn then
    rec.k = rec.k % rec.ring + 1
    slotN, slotB, slotP = rec.ringN[rec.k], rec.ringB[rec.k], rec.ringP[rec.k]
    rec.ringT[rec.k] = t
  end
  local nan = false
  for i, n in ipairs(rec.nodes) do
    local x, y, z = obj:getNodeVelocityVectorXYZ(n.cid)
    x, y, z = x - vx, y - vy, z - vz
    local s = sqrt(x * x + y * y + z * z)
    slotN[i] = s
    if ringOn and rec.ringPositions then
      local q = obj:getNodePosition(n.cid)
      slotP[3 * i - 2], slotP[3 * i - 1], slotP[3 * i] = ox + q.x, oy + q.y, oz + q.z
    end
    if (s ~= s or s > rec.freezeSpeed) and not rec.freezeLeft then
      rec.freezeLeft, rec.frozenBy = rec.freezeAfter, {n.name, t}
    end
    if s ~= s then
      nan = true
    elseif s > n.peak then
      n.peak, n.tPeak = s, t
      if s > rec.divergeSpeed and not n.tDiverge then
        n.tDiverge = t
        if #rec.diverged < 40 then rec.diverged[#rec.diverged + 1] = {n.name, t, s} end
      end
    end
  end
  for i, b in ipairs(rec.beams) do
    local f = obj:getBeamStress(b.cid)
    slotB[i] = f
    if f > b.hi then
      b.hi, b.tHi = f, t
    elseif f < b.lo then
      b.lo, b.tLo = f, t
    end
  end
  for _, b in ipairs(rec.bars) do
    local a = math.abs(obj:getTorsionbarAngle(b.cid))
    if a > b.peak then b.peak, b.tPeak = a, t end
    if not b.brokenAt and obj:torsionbarIsBroken(b.cid) then b.brokenAt = t end
  end
  if nan and not rec.nanAt then rec.nanAt = t end
  if t >= rec.nextSnap and not nan then
    rec.snap, rec.snapT = positions(), t
    rec.nextSnap = t + rec.snapEvery
  end
end

local function onBeamBroke(id, energy)
  if not rec or rec.stopped then return end
  rec.broken[#rec.broken + 1] = {rec.t, rec.names[id] or ("#" .. tostring(id)), energy}
end

local function lastSteps(count)
  local order = {}
  for i = 1, rec.ring do
    local k = (rec.k + i - 1) % rec.ring + 1
    if rec.ringT[k] >= 0 then order[#order + 1] = k end
  end
  local function top(list, slots)
    local peaks = {}
    for i, item in ipairs(list) do
      local m = 0
      for _, k in ipairs(order) do
        local x = math.abs(slots[k][i] or 0)
        if x ~= x then x = math.huge end
        if x > m then m = x end
      end
      peaks[#peaks + 1] = {i, m}
    end
    table.sort(peaks, function(a, b) return a[2] > b[2] end)
    local out = {}
    for j = 1, math.min(count, #peaks) do
      local i = peaks[j][1]
      local series = {}
      for _, k in ipairs(order) do
        local x = slots[k][i] or 0
        series[#series + 1] = (x ~= x or math.abs(x) > 1e30) and 1e30 or x
      end
      out[list[i].name] = series
    end
    return out
  end
  local ts = {}
  for _, k in ipairs(order) do ts[#ts + 1] = rec.ringT[k] end
  local speeds = top(rec.nodes, rec.ringN)
  -- Without ring_positions the ring holds no positions. Zeros would read as measured coordinates.
  local where = rec.ringPositions and {} or nil
  for i, n in ipairs(rec.nodes) do
    if where and speeds[n.name] then
      local series = {}
      for _, k in ipairs(order) do
        for j = 3 * i - 2, 3 * i do
          local x = rec.ringP[k][j] or 0
          series[#series + 1] = (x ~= x or math.abs(x) > 1e30) and 1e30 or x
        end
      end
      where[n.name] = series
    end
  end
  return {t = ts, node_speed = speeds, node_pos = where, beam_force = top(rec.beams, rec.ringB)}
end

local function stop(state, tZero)
  if not rec or rec.stopped then return end
  rec.stopped = true
  rec.state, rec.tZero = state, tZero
  rec.last = lastSteps(20)
  if state ~= "failed" and not rec.nanAt then rec.snap, rec.snapT = positions(), rec.t end
  for _, b in ipairs(rec.beams) do
    b.rest1 = obj:getBeamRestLength(b.cid)
  end
end

local function write()
  if not rec or not rec.path then return false end
  local beams, nodes, deformed = {}, {}, {}
  for _, b in ipairs(rec.beams) do
    beams[#beams + 1] = {b.name, b.hi, b.tHi, b.lo, b.tLo}
    if b.rest1 and math.abs(b.rest1 - b.rest) > 1e-3 then deformed[#deformed + 1] = {b.name, b.rest, b.rest1} end
  end
  for _, n in ipairs(rec.nodes) do nodes[#nodes + 1] = {n.name, n.mass, n.peak, n.tPeak} end
  local bars = {}
  for _, b in ipairs(rec.bars) do bars[#bars + 1] = {b.name, b.peak, b.peak * b.spring, b.tPeak, b.brokenAt or -1} end
  local out = {torsionbars = bars, state = rec.state, t_zero_s = rec.tZero, t_end_s = rec.t, nan_s = rec.nanAt, frozen_by = rec.frozenBy,
    beams = beams, nodes = nodes, diverged = rec.diverged, broken = rec.broken, deformed = deformed,
    last_steps = rec.last, pos0 = rec.pos0, pos1 = rec.snap, pos1_s = rec.snapT}
  return jsonWriteFile(rec.path, out, false)
end

M.start = start
M.step = step
M.stop = stop
M.write = write
M.onBeamBroke = onBeamBroke

return M
