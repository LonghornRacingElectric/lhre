-- Keeps the cones that python -m beamng.course placed, so the next course can delete them. It also counts frames and
-- cone motion for the cone performance check: the frame rate, the simulated time against real time, and how far the
-- cones moved since settle().
local M = {}

local ids = {}
local rest = {}
local frames, realS, simS, worstS = 0, 0, 0, 0

local function add(id)
  ids[#ids + 1] = id
end

local function clear()
  local n = 0
  for _, id in ipairs(ids) do
    local o = be:getObjectByID(id)
    if o then o:delete() n = n + 1 end
  end
  ids, rest = {}, {}
  return n
end

local function settle()
  rest = {}
  for _, id in ipairs(ids) do
    local x, y, z = be:getObjectOOBBCenterXYZ(id)
    if x then rest[id] = {x, y, z} end
  end
  return #ids
end

local function onUpdate(dtReal, dtSim, dtRaw)
  frames = frames + 1
  realS = realS + dtReal
  simS = simS + dtSim
  if dtReal > worstS then worstS = dtReal end
end

local function stats(reset)
  local drift, lost = 0, 0
  for _, id in ipairs(ids) do
    local p = rest[id]
    local x, y, z = be:getObjectOOBBCenterXYZ(id)
    if p and x then
      local d = math.sqrt((x - p[1]) ^ 2 + (y - p[2]) ^ 2 + (z - p[3]) ^ 2)
      if d > drift then drift = d end
    elseif p then
      lost = lost + 1
    end
  end
  local out = jsonEncode({cones = #ids, frames = frames, real_s = realS, sim_s = simS, max_frame_s = worstS,
    max_drift_m = drift, lost = lost})
  if reset then frames, realS, simS, worstS = 0, 0, 0, 0 end
  return out
end

M.onUpdate = onUpdate
M.add = add
M.clear = clear
M.settle = settle
M.stats = stats

return M
