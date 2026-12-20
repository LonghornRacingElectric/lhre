local M = {}
M.type = "auxiliary"

local nodes = {}
local dragShares = {}
local liftCoefs = {}
local dragCoef = 0

local function update(dt)
  local vel = obj:getVelocity()
  local speed = vel:length()
  if speed < 0.5 then
    return
  end
  local up = obj:getDirectionVectorUp()
  local drag = vel * (-dragCoef * speed)
  local speed2 = speed * speed
  for i = 1, #nodes do
    obj:applyForceVector(nodes[i], drag * dragShares[i] - up * (liftCoefs[i] * speed2))
  end
end

local function reset(jbeamData)
end

local function init(jbeamData)
  nodes = {}
  for i, n in ipairs(jbeamData.forceNodes_nodes or {}) do
    nodes[i] = type(n) == "table" and n.cid or n
  end
  dragCoef = jbeamData.dragCoef or 0
  dragShares = jbeamData.dragShare or {}
  liftCoefs = jbeamData.liftCoef or {}
  if #nodes == 0 or #dragShares ~= #nodes or #liftCoefs ~= #nodes then
    log("E", "lhr_orion_aero", "forceNodes, dragShare and liftCoef must have the same length")
    nodes = {}
  end
end

M.init = init
M.reset = reset
M.update = update

return M
