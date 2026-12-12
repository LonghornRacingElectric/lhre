-- Orion's ready-to-drive sequence, lamps and buzzer, as the lhre-2026 firmware runs them. The generator writes
-- the states, the transitions and the timings into the lhr_orion_rtd section from generator/cockpit_logic.py,
-- so this file holds no firmware numbers. Before DRIVE the motor gets throttleFactor 0, so it makes no torque.
local M = {}
M.type = "auxiliary"
M.relevantDevice = nil

local cfg = {}
local state, t, closedFor, prevRtd, clock = "lv_off", 0, 0, false, 0
local switches = {ts = false, rtd = false, estop = false}
local faults = {bms = false, imd = false}
local skipAtLv = false
local quiet = false
local buzzer
local buzzing = false
local stateIndex = {}

local tests = {
  after = function(v) return t >= v end,
  shutdown_closed_for = function(v) return closedFor >= v end,
  shutdown_open = function(v, ctx) return (not ctx.closed) == v end,
  rtd_rising = function(v) return (switches.rtd and not prevRtd) == v end,
  rtd_off = function(v) return (not switches.rtd) == v end,
  brake_psi_at_least = function(v, ctx) return ctx.brakePsi >= v end,
  pedal_at_most = function(v, ctx) return ctx.pedal <= v end,
}

local function go(s, silent)
  state = s
  t = 0
  quiet = silent or false
end

local function holds(when, ctx)
  for key, value in pairs(when) do
    local test = tests[key]
    if not test or not test(value, ctx) then
      return false
    end
  end
  return true
end

local function clearLv()
  go("lv_off")
  closedFor, prevRtd, clock = 0, false, 0
  faults.bms, faults.imd = false, false
end

local function isTorqueState(s)
  for _, name in ipairs(cfg.torqueStates or {}) do
    if name == s then
      return true
    end
  end
  return false
end

local function stopBuzzer()
  if buzzer and buzzing then
    obj:stopSFX(buzzer)
  end
  buzzing = false
end

local function setOutputs(lv, brakePsi)
  local ev = electrics.values
  local fault = faults.bms or faults.imd
  local half = 0.5 / cfg.tssiFlashHz
  -- nil hands the motor back to lhr_orion_vcu and traction control. An and-or expression cannot give nil.
  if isTorqueState(state) then
    ev.throttleFactor = nil
  else
    ev.throttleFactor = 0
  end
  ev.lhr_lv = lv and 1 or 0
  ev.lhr_rtd_state = stateIndex[state] or 0
  ev.lhr_drive = state == "drive" and 1 or 0
  ev.lhr_tssi_green = (lv and not fault) and 1 or 0
  ev.lhr_tssi_red = (lv and fault and (clock % (2 * half)) < half) and 1 or 0
  ev.lhr_lamp_bms = (lv and faults.bms) and 1 or 0
  ev.lhr_lamp_imd = (lv and faults.imd) and 1 or 0
  ev.lhr_brake_light = (lv and brakePsi >= cfg.brakeLightPsi) and 1 or 0
  ev.lhr_air_neg = (state == "precharge" or state == "park" or state == "drive") and 1 or 0
  ev.lhr_air_pos = (state == "park" or state == "drive") and 1 or 0
  ev.lhr_precharge = state == "precharge" and 1 or 0
  ev.lhr_estop = switches.estop and 1 or 0
  ev.lhr_ts_switch = switches.ts and 1 or 0
  ev.lhr_fault_bms = faults.bms and 1 or 0
  ev.lhr_fault_imd = faults.imd and 1 or 0
  local wantBuzz = state == "drive" and t < cfg.buzzerS and not quiet
  if wantBuzz and not buzzing and buzzer then
    obj:cutSFX(buzzer)
    obj:playSFX(buzzer)
    buzzing = true
  elseif not wantBuzz and buzzing then
    stopBuzzer()
  end
end

local function updateGFX(dt)
  local ev = electrics.values
  local lv = (ev.ignitionLevel or 0) >= 1
  local brakePsi = (ev.brake or 0) * cfg.brakeFullPsi
  if not lv then
    if state ~= "lv_off" then
      clearLv()
    end
    setOutputs(false, brakePsi)
    return
  end
  local closed = switches.ts and not switches.estop and not (faults.bms or faults.imd)
  -- The HVC holds TS off for its boot time and starts its debounce after it.
  closedFor = (closed and state ~= "lv_off" and state ~= "boot") and (closedFor + dt) or 0
  clock = clock + dt
  if state == "lv_off" then
    if skipAtLv then
      go("drive", true)
    else
      go("boot")
    end
  else
    t = t + dt
    local ctx = {closed = closed, brakePsi = brakePsi, pedal = ev.throttle or 0}
    for _, row in ipairs(cfg.transitions) do
      if row.from == state and holds(row.when, ctx) then
        go(row.to)
        break
      end
    end
  end
  prevRtd = switches.rtd
  setOutputs(true, brakePsi)
end

local function toggleTS()
  switches.ts = not switches.ts
end

local function toggleRTD()
  switches.rtd = not switches.rtd
end

local function toggleEstop()
  switches.estop = not switches.estop
end

local function injectFault(kind)
  if state ~= "lv_off" and faults[kind] ~= nil then
    faults[kind] = true
  end
end

-- For scripted runs: the switches go on and the car is in DRIVE, with no buzzer.
local function skip()
  switches.ts, switches.rtd, switches.estop = true, true, false
  prevRtd = true
  skipAtLv = true
  if state ~= "lv_off" then
    go("drive", true)
  end
end

local function getState()
  return {state = state, t = t, switches = switches, faults = faults, buzzing = buzzing, hasBuzzer = buzzer ~= nil}
end

local function reset()
  stopBuzzer()
  switches.ts, switches.rtd, switches.estop = false, false, false
  skipAtLv = cfg.skipSequence == 1 or cfg.skipSequence == true
  clearLv()
  if skipAtLv then
    skip()
  end
end

local function init(jbeamData)
  cfg = jbeamData
  for i, name in ipairs(cfg.states or {}) do
    stateIndex[name] = i - 1
  end
  reset()
  -- The game engine side hides the driver model in the driver camera, which is inside the helmet.
  obj:queueGameEngineLua("extensions.load('lhr_orion/driver_view')")
end

local function initSounds()
  local node = beamstate.nodeNameMap and beamstate.nodeNameMap["lhr_sw_ref"] or v.data.refNodes[0].ref
  buzzer = obj:createSFXSource2(cfg.buzzerFile, "AudioDefaultLoop3D", "lhrRtdBuzzer", node, 0)
  if buzzer then
    obj:setVolume(buzzer, cfg.buzzerVolume or 1)
  else
    log("E", "lhr_orion_rtd", "no sound source for " .. tostring(cfg.buzzerFile))
  end
end

local function resetSounds()
  stopBuzzer()
end

M.init = init
M.reset = reset
M.initSounds = initSounds
M.resetSounds = resetSounds
M.updateGFX = updateGFX
M.toggleTS = toggleTS
M.toggleRTD = toggleRTD
M.toggleEstop = toggleEstop
M.injectFault = injectFault
M.skip = skip
M.getState = getState

return M
