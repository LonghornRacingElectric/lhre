-- Orion's drivetrain sound from the team's 12/08 COTA GoPro clip: the chain whine, pitched with motor speed, the
-- pumps that spin up after ready to drive, and the hiss that grows with motor torque. The generator writes the files
-- and the levels into the lhr_orion_sound section from generator/sound.py, so this file holds no measured numbers.
local M = {}
M.type = "auxiliary"
M.relevantDevice = nil

local avToRpm = 30 / math.pi
local cfg = {}
local motor = nil
local src = {}
local playing = {}
local last = {}
local driveFor = 0
local pump = 0

local function init(jbeamData)
  cfg = jbeamData
  motor = powertrain.getDevice(cfg.motorName or "mainMotor")
  driveFor, pump = 0, 0
end

-- A reset keeps the pumps running. If the reset leaves the car out of drive, they coast down in updateGFX.
local function reset()
end

local function initSounds()
  local node = beamstate.nodeNameMap and beamstate.nodeNameMap[cfg.node] or v.data.refNodes[0].ref
  for _, key in ipairs({"whine", "pumps", "hiss"}) do
    local s = obj:createSFXSource2(cfg[key .. "File"], "AudioDefaultLoop3D", "lhrSound_" .. key, node, 0)
    if s then
      -- A source that starts to play at volume 0 stays silent in BeamNG.drive 0.38. So each source starts when its
      -- volume first rises above 0, as the RTD buzzer does.
      obj:setVolume(s, 0)
      src[key] = s
      playing[key] = false
    else
      log("E", "lhr_orion_sound", "no sound source for " .. tostring(cfg[key .. "File"]))
    end
  end
end

local function resetSounds()
  for key, s in pairs(src) do
    obj:setVolume(s, 0)
    obj:stopSFX(s)
    playing[key] = false
  end
end

local function setSource(key, volume, pitch)
  local s = src[key]
  last[key] = {volume = volume, pitch = pitch}
  if s then
    obj:setVolumePitchCT(s, volume, pitch, 0, 0)
    if volume > 0 and not playing[key] then
      obj:playSFX(s)
      playing[key] = true
    elseif volume <= 0 and playing[key] then
      obj:stopSFX(s)
      playing[key] = false
    end
  end
end

-- The motor's drive torque without its friction. Without a clutch, electricMotor.lua sets outputTorque1 to the drive
-- torque less the friction at lastOutputAV1, so this adds that friction back with the game's own stability cap. A
-- parked motor jitters by about 1 rad/s, and its friction flips sign with it. On outputTorque1 alone, a friction over
-- hissOffTorque (the r14 build had 6 N m) makes the parked car hiss.
local function driveTorque(m)
  local torque = m.outputTorque1 or 0
  if m.clutchChild then
    return torque
  end
  local av = m.lastOutputAV1 or 0
  local avSign = av > 0 and 1 or (av < 0 and -1 or 0)
  local friction = math.abs((m.friction or 0) * avSign + (m.dynamicFriction or 0) * av)
  return torque + math.min(friction, math.abs(av) * (m.inertia or 0) * 2000) * avSign
end

local function updateGFX(dt)
  if not motor then
    return
  end
  -- This part stands in for the stock electric motor sound, which the clip does not have.
  motor.engineVolumeCoef = 0
  local rpm = math.abs(motor.outputAV1 or 0) * avToRpm
  local torque = math.abs(driveTorque(motor))
  local fade = clamp((rpm - cfg.whineFadeStartRpm) / (cfg.whineFadeEndRpm - cfg.whineFadeStartRpm), 0, 1)
  setSource("whine", cfg.whineVolume * fade, math.max(rpm, 1) / cfg.whineRpm)
  local hiss = 1 - math.exp(-math.max(torque - cfg.hissOffTorque, 0) / cfg.hissTorque)
  local floor = cfg.hissFloor * fade
  setSource("hiss", cfg.hissVolume * math.sqrt(floor + (1 - floor) * hiss), 1)
  -- Without the cockpit part there is no lhr_drive, and the pumps run.
  local drive = electrics.values.lhr_drive == nil or electrics.values.lhr_drive > 0
  driveFor = drive and driveFor + dt or 0
  if drive and driveFor > cfg.pumpDelay then
    pump = pump + (1 - pump) * (1 - math.exp(-dt / cfg.pumpTau))
  elseif not drive then
    pump = pump * math.exp(-dt / cfg.pumpStopTau)
  end
  -- The pump tones rise in pitch with pump speed. Their sound power rises faster.
  setSource("pumps", cfg.pumpsVolume * pump ^ 1.5, math.max(pump, 0.05))
end

local function getState()
  return {pump = pump, driveFor = driveFor, last = last,
          sources = {whine = src.whine, pumps = src.pumps, hiss = src.hiss}}
end

M.init = init
M.reset = reset
M.initSounds = initSounds
M.resetSounds = resetSounds
M.updateGFX = updateGFX
M.getState = getState

return M
