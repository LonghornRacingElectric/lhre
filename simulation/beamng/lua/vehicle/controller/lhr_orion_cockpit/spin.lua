-- Turn angles for the drivetrain props: the motor shaft with the drive sprocket, the driven sprocket with the
-- differential, and the two half-shafts. A prop turns by its electrics value in degrees, so each angle wraps at 360.
-- Also lhr_chain_blur, which swaps the still chain for a blurred one when the rear wheels roll fast.
local M = {}
M.type = "auxiliary"

local DEG = 180 / math.pi

local cfg = {}
local motor = nil
local rear = {}
local angles = {motor = 0, diff = 0, left = 0, right = 0}
local blur = false

local function find()
  motor = motor or powertrain.getDevice(cfg.motorName or "mainMotor")
  if not rear.left or not rear.right then
    for _, wd in pairs(wheels.wheels or {}) do
      if wd.name == (cfg.leftWheel or "RL") then
        rear.left = wd
      elseif wd.name == (cfg.rightWheel or "RR") then
        rear.right = wd
      end
    end
  end
end

-- Positive when the wheel rolls the car forward.
local function rolling(wd)
  return wd and (wd.angularVelocity or 0) * (wd.wheelDir or 1) or 0
end

local function updateGFX(dt)
  -- With the game paused, dt is 0 and the props keep their angle.
  if dt <= 0 then return end
  find()
  local left, right = rolling(rear.left), rolling(rear.right)
  angles.motor = (angles.motor + (motor and motor.outputAV1 or 0) * dt * DEG) % 360
  angles.diff = (angles.diff + 0.5 * (left + right) * dt * DEG) % 360
  angles.left = (angles.left + left * dt * DEG) % 360
  angles.right = (angles.right + right * dt * DEG) % 360
  local ev = electrics.values
  ev.lhr_spin_motor = angles.motor
  ev.lhr_spin_diff = angles.diff
  ev.lhr_spin_left = angles.left
  ev.lhr_spin_right = angles.right
  -- The rear wheels roll at about the car speed. The two limits keep the swap from flickering.
  local radius = rear.left and rear.left.radius or 0.2
  local speed = math.abs(0.5 * (left + right)) * radius
  if blur and speed < (cfg.chainBlurOffMps or 0.8) then
    blur = false
  elseif not blur and speed > (cfg.chainBlurOnMps or 1.0) then
    blur = true
  end
  ev.lhr_chain_blur = blur and 1 or 0
end

local function reset()
  angles.motor, angles.diff, angles.left, angles.right = 0, 0, 0, 0
  blur = false
end

local function init(jbeamData)
  cfg = jbeamData or {}
  motor, rear = nil, {}
  reset()
end

local function getState()
  return {motor = angles.motor, diff = angles.diff, left = angles.left, right = angles.right, blur = blur,
          hasMotor = motor ~= nil, hasWheels = rear.left ~= nil and rear.right ~= nil}
end

M.init = init
M.reset = reset
M.updateGFX = updateGFX
M.getState = getState

return M
