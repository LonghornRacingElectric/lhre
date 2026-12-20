-- The pedal path of Orion's VCU at competition (lhre-2026 commit b513a5a, VCU/model/components/APPS.c and
-- TorqueMap.c). The game's electric motor reads its throttle as a power request, so a part throttle at low speed
-- gives full torque. The VCU asks for the torque map times a pedal fraction instead. This controller computes that
-- fraction and hands it to the motor as torqueCoef. The motor's own throttle is 1 while the fraction is above 0.
local M = {}
M.type = "auxiliary"

local motor = nil
local motorName = "mainMotor"
local alpha = 1
local period = 0.003
local deadzone = {0, 1}
local pedalMap = {0, 1}
local exponent = 1
local elapsed = 0
local filtered = nil

local function lookup(map, x)
  local n = #map
  if n < 2 then return x end
  local s = math.min(math.max(x, 0), 1) * (n - 1)
  local i = math.min(math.floor(s), n - 2)
  local f = s - i
  return map[i + 1] * (1 - f) + map[i + 2] * f
end

-- The fraction of the available torque for a pedal travel, after the EMA filter.
local function fraction(travel)
  local lo, hi = deadzone[1], deadzone[2]
  local x
  if travel <= lo then
    x = 0
  elseif travel >= hi then
    x = 1
  else
    x = (travel - lo) / (hi - lo)
  end
  return lookup(pedalMap, x) ^ exponent
end

local function update(dt)
  if not motor then
    motor = powertrain.getDevice(motorName)
    if not motor then return end
  end
  local travel = electrics.values.throttle or 0
  -- The VCU samples the pedal once per loop, not once per physics step.
  elapsed = elapsed + dt
  if filtered == nil then
    filtered = travel
    elapsed = 0
  end
  while elapsed >= period do
    elapsed = elapsed - period
    filtered = alpha * travel + (1 - alpha) * filtered
  end
  local f = fraction(filtered)
  motor.torqueCoef = f
  electrics.values.lhr_vcu_throttle = f > 0 and 1 or 0
  electrics.values.lhr_vcu_torque_fraction = f
end

local function reset(jbeamData)
  elapsed = 0
  filtered = nil
  if motor then motor.torqueCoef = 1 end
end

local function init(jbeamData)
  alpha = jbeamData.emaAlpha or 1
  period = jbeamData.loopPeriod or 0.003
  deadzone = jbeamData.travelDeadzone or {0, 1}
  pedalMap = jbeamData.pedalMap or {0, 1}
  exponent = jbeamData.curveExponent or 1
  motorName = jbeamData.motorName or "mainMotor"
  motor = powertrain.getDevice(motorName)
  reset(jbeamData)
end

M.init = init
M.reset = reset
M.update = update
M.fraction = fraction

return M
