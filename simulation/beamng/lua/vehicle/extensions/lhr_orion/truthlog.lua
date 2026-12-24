local M = {}

local NAMES = {"FL", "FR", "RL", "RR"}
local nodes, wheel, every, count, rows

local function start(everySteps)
  nodes, wheel, rows = {}, {}, {}
  local section = v.data.lhr_orion_chassis
  for _, n in ipairs(section and section.chassisNodes_nodes or {}) do
    nodes[#nodes + 1] = type(n) == "table" and n.cid or n
  end
  for i, name in ipairs(NAMES) do
    for k = 0, (wheels.wheelCount or 0) - 1 do
      local w = wheels.wheels[k]
      if w and w.name == name then wheel[i] = w end
    end
  end
  every, count = everySteps, 0
end

local function stop() nodes = nil end

local function onPhysicsStep()
  if not nodes then return end
  count = count + 1
  if count % every ~= 0 then return end
  local x, y, z = obj:getPositionXYZ()
  local out = {string.format("%.6f", obj:getSimTime())}
  for i = 1, #nodes do
    local p, w = obj:getNodePosition(nodes[i]), obj:getNodeVelocityVector(nodes[i])
    out[#out + 1] = string.format("%.5f,%.5f,%.5f,%.5f,%.5f,%.5f", x + p.x, y + p.y, z + p.z, w.x, w.y, w.z)
  end
  for i = 1, #NAMES do
    local w = wheel[i]
    out[#out + 1] = string.format("%.5f", w and (w.angularVelocity or 0) * (w.wheelDir or 1) or 0)
  end
  rows[#rows + 1] = table.concat(out, ",")
end

local function updateGFX()
  if not nodes or #rows == 0 then return end
  obj:queueGameEngineLua(string.format("extensions.lhr__orion_sensorrig.add(%q)", table.concat(rows, ";")))
  rows = {}
end

local function onExtensionLoaded() enablePhysicsStepHook() end

M.start = start
M.stop = stop
M.onPhysicsStep = onPhysicsStep
M.updateGFX = updateGFX
M.onExtensionLoaded = onExtensionLoaded
return M
