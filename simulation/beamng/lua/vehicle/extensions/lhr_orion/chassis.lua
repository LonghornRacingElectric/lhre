-- Chassis checks in the game: torsional stiffness, and the shape of the frame for the wing rigidity check.
local M = {}

local run = nil

local function cidOf(name)
  for _, nd in pairs(v.data.nodes) do
    if nd.name == name then return nd.cid end
  end
  error("no node " .. tostring(name))
end

local function frame()
  local f = obj:getDirectionVector()
  local u = obj:getDirectionVectorUp()
  return f, u, u:cross(f)
end

-- Roll angle of one axle section, from the mean height difference of its left and right pickups.
local function sectionRoll(sec, u, l)
  local d = vec3(0, 0, 0)
  for i = 1, #sec.left do
    d = d + obj:getNodePosition(sec.left[i]) - obj:getNodePosition(sec.right[i])
  end
  return d:dot(u) / d:dot(l)
end

local function section(axle, names)
  local left, right = {}, {}
  for _, n in ipairs(names) do
    left[#left + 1] = cidOf(n .. "_" .. axle .. "l")
    right[#right + 1] = cidOf(n .. "_" .. axle .. "r")
  end
  return {left = left, right = right}
end

-- Twists the chassis with a self-balanced couple: up on the front-left pickups and down on the front-right,
-- and the reverse at the rear. The wheel loads do not change, so the suspension stays out of the path.
local function startTorsion(couple, rampS, holdS)
  run = {
    couple = couple, ramp = rampS or 1.0, hold = holdS or 1.5, t = 0, base = 0, nBase = 0, twist = 0, nTwist = 0,
    front = section("f", {"lfi", "lai"}), rear = section("r", {"lfi", "lai", "ufi", "uai"}),
  }
  enablePhysicsStepHook()
  return "started"
end

local function applyCouple(sec, couple, u, l)
  -- Each side carries half the couple, spread over its nodes, at its own lever arm.
  local arm = 0
  for i = 1, #sec.left do
    arm = arm + (obj:getNodePosition(sec.left[i]) - obj:getNodePosition(sec.right[i])):dot(l)
  end
  local f = couple / arm
  for i = 1, #sec.left do
    obj:applyForceVector(sec.left[i], u * f)
    obj:applyForceVector(sec.right[i], u * -f)
  end
end

local function onPhysicsStep(dt)
  if not run or run.done then return end
  run.t = run.t + dt
  local _, u, l = frame()
  local twist = sectionRoll(run.front, u, l) - sectionRoll(run.rear, u, l)
  local settle = 0.5
  if run.t < settle then
    run.base, run.nBase = run.base + twist, run.nBase + 1
    return
  end
  local k = math.min((run.t - settle) / run.ramp, 1)
  applyCouple(run.front, k * run.couple, u, l)
  applyCouple(run.rear, -k * run.couple, u, l)
  if run.t > settle + run.ramp + 0.5 * run.hold then
    run.twist, run.nTwist = run.twist + twist, run.nTwist + 1
  end
  if run.t > settle + run.ramp + run.hold then run.done = true end
end

local function torsionSummary()
  if not run or not run.done then return jsonEncode({done = false}) end
  local twist = run.twist / run.nTwist - run.base / run.nBase
  return jsonEncode({done = true, couple_nm = run.couple, twist_rad = twist, stiffness_nm_per_rad = run.couple / twist})
end

-- Node positions in the car's forward, left and up axes, for a rigid-body fit outside the game.
local function shape(names)
  local f, u, l = frame()
  local out = {}
  for _, n in ipairs(names) do
    local p = obj:getNodePosition(cidOf(n))
    out[n] = {p:dot(f), p:dot(l), p:dot(u)}
  end
  return jsonEncode(out)
end

M.startTorsion = startTorsion
M.torsionSummary = torsionSummary
M.shape = shape
M.onPhysicsStep = onPhysicsStep
return M
