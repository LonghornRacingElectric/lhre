-- Feeds Orion's dash app, which shows on the dash screen as an HTML texture. Each frame has the fields that
-- dashd fills from the car's CAN bus, made from the game's values. The page's lhr_dash_shim.js turns a frame
-- into a dashd websocket message. The lhr_orion_rtd controller supplies the contactor, fault and drive states.
local M = {}
M.type = "auxiliary"
M.relevantDevice = nil

local htmlTexture = require("htmlTexture")

local AV_TO_RPM = 30 / math.pi
local cfg = {}
local tex
local timer = 0
local motor, battery
local net, regen = 0, 0
local lap = {}
local wheelNames = {"FL", "FR", "RL", "RR"}

local function resetLaps()
  lap = {count = 0, elapsed = 0, energy = 0, last = nil, gate = nil, prev = nil}
end

local function orient(p, q, r)
  return (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)
end

-- The same test as dashd's segments_cross: the car's path from prev to cur crosses the gate line.
local function crosses(a, b, c, d)
  local d1, d2, d3, d4 = orient(c, d, a), orient(c, d, b), orient(a, b, c), orient(a, b, d)
  return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))
end

local function updateLap(dt, powerW)
  local pos = obj:getPosition()
  if not lap.gate then
    -- The start line goes through the place where the car first moves, across its heading.
    local dir = obj:getDirectionVector()
    local left = {x = -dir.y, y = dir.x}
    local n = math.sqrt(left.x * left.x + left.y * left.y)
    if n < 1e-6 then
      return
    end
    local w = cfg.lapGateHalfWidth / n
    lap.gate = {{x = pos.x + left.x * w, y = pos.y + left.y * w}, {x = pos.x - left.x * w, y = pos.y - left.y * w}}
  end
  lap.elapsed = lap.elapsed + dt
  lap.energy = lap.energy + powerW * dt / 3600
  local cur = {x = pos.x, y = pos.y}
  if lap.prev and lap.elapsed >= cfg.lapMinS and crosses(lap.prev, cur, lap.gate[1], lap.gate[2]) then
    lap.count = lap.count + 1
    lap.last = {number = lap.count, time = lap.elapsed, energy = lap.energy}
    lap.elapsed, lap.energy = 0, 0
  end
  lap.prev = cur
end

local function electricPower()
  if not motor then
    return 0
  end
  local mech = (motor.outputTorque1 or 0) * (motor.outputAV1 or 0)
  return mech >= 0 and mech / cfg.motorEfficiency or mech * cfg.regenEfficiency
end

local function frame(powerW)
  local ev = electrics.values
  local on = (ev.lhr_lv or 0) > 0
  if not on then
    return {can = {}, mqtt = {lapTrigger = lap.count}, pacing = {lapEnergyWh = 0, lapElapsedS = 0, lapNumber = 1}}
  end
  local soc = battery and battery.remainingRatio or nil
  local cellV = soc and (cfg.cellVolts[1] + (cfg.cellVolts[2] - cfg.cellVolts[1]) * soc) or nil
  local packV = cellV and cellV * cfg.cellsSeries or nil
  -- The game has no battery, motor or coolant temperatures, so each one shows the air temperature.
  local air = obj:getEnvTemperature() - 273.15
  local psi = (ev.brake or 0) * cfg.brakeFullPsi
  local okLegs = (ev.lhr_estop or 0) == 0
  local can = {
    speed = motor and math.abs(motor.outputAV1 or 0) * AV_TO_RPM * cfg.mphPerRpm or nil,
    power = powerW / 1000,
    soc = soc and soc * 100 or nil,
    temperature = air,
    shutdown = {okLegs, okLegs, okLegs, okLegs, (ev.lhr_fault_bms or 0) == 0, (ev.lhr_fault_imd or 0) == 0,
                true, true, true, true},
    prndl = (ev.lhr_drive or 0) > 0 and "D" or "P",
    posContactor = (ev.lhr_air_pos or 0) > 0,
    negContactor = (ev.lhr_air_neg or 0) > 0,
    prechargeContactor = (ev.lhr_precharge or 0) > 0,
    brakeBias = cfg.brakeBiasPct,
    apps = (ev.throttle or 0) * 100,
    bpps = (ev.brake or 0) * 100,
    brakePressureFront = psi,
    brakePressureRear = psi,
    motorTemp = air, inverterTemp = air, coolantTemp = air,
    cellTempMax = air, cellTempAvg = air, cellTempMin = air,
    hvVoltage = packV,
    hvCurrent = packV and packV > 0 and powerW / packV or nil,
    regenEnabled = cfg.regenEnabled,
    eventMode = cfg.eventMode,
    cellVMax = cellV, cellVMin = cellV, cellVSpread = cellV and 0 or nil,
    vcuNetEnergyWh = net,
    vcuRegenEnergyWh = regen,
  }
  for _, wd in pairs(wheels.wheelRotators or {}) do
    for _, name in ipairs(wheelNames) do
      if wd.name == name then
        can["wheelSpeed" .. name] = wd.angularVelocity
      end
    end
  end
  local last = lap.last or {}
  return {
    can = can,
    mqtt = {lapTrigger = lap.count},
    pacing = {lapEnergyWh = lap.energy, lapElapsedS = lap.elapsed, lapNumber = lap.count + 1,
              lastLapNumber = last.number, lastLapTimeS = last.time, lastLapEnergyWh = last.energy},
  }
end

local function updateGFX(dt)
  local powerW = electricPower()
  if (electrics.values.lhr_lv or 0) > 0 then
    net = net + powerW * dt / 3600
    regen = regen + math.max(0, -powerW) * dt / 3600
    updateLap(dt, powerW)
  end
  timer = timer + dt
  if tex and timer >= 1 / cfg.fps then
    timer = 0
    tex:streamJS("lhrDashFrame", "lhrDashFrame", frame(powerW))
  end
end

local function reset()
  net, regen, timer = 0, 0, 0
  resetLaps()
end

local function init(jbeamData)
  cfg = jbeamData
  reset()
  tex = htmlTexture.new(cfg.materialName, cfg.htmlPath, cfg.width, cfg.height, cfg.fps, "automatic")
end

local function initSecondStage()
  motor = powertrain.getDevice("mainMotor")
  battery = energyStorage.getStorage("mainBattery")
end

M.init = init
M.initSecondStage = initSecondStage
M.reset = reset
M.updateGFX = updateGFX

return M
