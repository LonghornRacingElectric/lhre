local M = {}

local NAMES = {"FL", "FR", "RL", "RR"}
local nodes, wheel, every, count, rows, sums

local function clear()
  count, sums = 0, {}
  for i = 1, #nodes * 3 + #NAMES do sums[i] = 0 end
end

local function start(everySteps)
  local section = v.data.lhr_orion_chassis
  nodes, wheel, rows, every = {}, {}, {}, everySteps
  for _, n in ipairs(section and section.chassisNodes_nodes or {}) do
    nodes[#nodes + 1] = type(n) == "table" and n.cid or n
  end
  for i, name in ipairs(NAMES) do
    for k = 0, (wheels.wheelCount or 0) - 1 do
      local w = wheels.wheels[k]
      if w and w.name == name then wheel[i] = w end
    end
  end
  clear()
end

local function stop() nodes = nil end

local function row()
  local x, y, z = obj:getPositionXYZ()
  local out = {string.format("%.6f", obj:getSimTime())}
  for i = 1, #nodes do
    local p, k = obj:getNodePosition(nodes[i]), i * 3 - 3
    out[#out + 1] = string.format("%.6f,%.6f,%.6f,%.6f,%.6f,%.6f", x + p.x, y + p.y, z + p.z,
      sums[k + 1] / count, sums[k + 2] / count, sums[k + 3] / count)
  end
  for i = 1, #NAMES do out[#out + 1] = string.format("%.5f", sums[#nodes * 3 + i] / count) end
  return table.concat(out, ",")
end

-- The solver rings at up to 1000 Hz, so a row has the mean velocities since the last row, and not one sample of them.
local function onPhysicsStep()
  if not nodes then return end
  count = count + 1
  for i = 1, #nodes do
    local w, k = obj:getNodeVelocityVector(nodes[i]), i * 3 - 3
    sums[k + 1], sums[k + 2], sums[k + 3] = sums[k + 1] + w.x, sums[k + 2] + w.y, sums[k + 3] + w.z
  end
  for i = 1, #NAMES do
    local w, k = wheel[i], #nodes * 3 + i
    if w then sums[k] = sums[k] + (w.angularVelocity or 0) * (w.wheelDir or 1) end
  end
  if count == every then
    rows[#rows + 1] = row()
    clear()
  end
end

local function send()
  if not nodes or #rows == 0 then return end
  obj:queueGameEngineLua(string.format("extensions.lhr__orion_sensorrig.add(%q)", table.concat(rows, ";")))
  rows = {}
end

local function onExtensionLoaded() enablePhysicsStepHook() end

M.start = start
M.stop = stop
M.onPhysicsStep = onPhysicsStep
M.send = send
M.onExtensionLoaded = onExtensionLoaded
return M
