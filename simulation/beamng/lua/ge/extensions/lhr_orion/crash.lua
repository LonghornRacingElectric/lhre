local M = {}

local primitives = require('util/trackBuilder/proceduralPrimitives')

local placed = {}
local spawned = {}
local events = {}

local function groundBelow(p)
  local h = be:getSurfaceHeightBelow(vec3(p.x, p.y, p.z + 2))
  if h and h > -1e6 then return h end
  return p.z
end

-- The object's rotation field turns the other way, so the yaw changes sign.
local function addMesh(name, mesh, pos, yaw)
  local q = quatFromEuler(0, 0, -yaw):toTorqueQuat()
  local proc = createObject('ProceduralMesh')
  proc:registerObject(name)
  proc.canSave = false
  scenetree.MissionGroup:add(proc.obj)
  proc:createMesh({{mesh}})
  proc:setPosition(pos)
  proc:setField('rotation', 0, q.x .. ' ' .. q.y .. ' ' .. q.z .. ' ' .. q.w)
  proc.scale = vec3(1, 1, 1)
  placed[#placed + 1] = name
  return proc
end

local function place(specJson)
  local spec = jsonDecode(specJson)
  events = {}
  local car = be:getPlayerVehicle(0)
  if not car then return jsonEncode({error = "no player vehicle"}) end
  local p = car:getPosition()
  local d = car:getDirectionVector()
  d.z = 0
  d:normalize()
  local left = vec3(-d.y, d.x, 0)
  local heading = math.atan2(d.y, d.x)
  local out = {start = {p.x, p.y, p.z}, forward = {d.x, d.y}, targets = {}}
  for i, t in ipairs(spec.targets or {}) do
    local yaw = heading + math.rad(t.yaw_deg or 0)
    local f = vec3(math.cos(yaw), math.sin(yaw), 0)
    local anchor = p + d * (t.ahead_m or 0) + left * (t.left_m or 0)
    local name = string.format('lhr_crash_%d_%s', i, t.kind)
    if t.kind == "wall" then
      -- createCube swaps its x and y sizes.
      local c = anchor + f * (0.5 * t.depth_m)
      c.z = groundBelow(c) + 0.5 * t.height_m
      addMesh(name, primitives.createCube(vec3(t.width_m, t.depth_m, t.height_m), t.material), c, yaw)
      out.targets[i] = {kind = t.kind, name = name, centre = {c.x, c.y, c.z}}
    elseif t.kind == "ramp" then
      -- The ramp rises along its local -x, and its base reaches 1 m below its origin.
      local c = anchor + f * (0.5 * t.length_m)
      c.z = groundBelow(anchor)
      addMesh(name, primitives.createRamp(t.width_m, t.length_m, t.height_m, t.thinning or 1, t.attack or 1, 0,
        t.material), c, yaw + math.pi)
      out.targets[i] = {kind = t.kind, name = name, centre = {c.x, c.y, c.z}}
    elseif t.kind == "vehicle" then
      anchor.z = groundBelow(anchor)
      local veh = core_vehicles.spawnNewVehicle(t.model, {pos = anchor, rot = quatFromDir(f, vec3(0, 0, 1)),
        autoEnterVehicle = false, config = t.config})
      be:enterVehicle(0, car)
      if veh then
        spawned[#spawned + 1] = veh:getID()
        if t.parked then veh:queueLuaCommand("input.event('parkingbrake', 1, 2)") end
        out.targets[i] = {kind = t.kind, name = t.model, id = veh:getID(), centre = {anchor.x, anchor.y, anchor.z}}
      else
        out.targets[i] = {kind = t.kind, name = t.model, error = "did not spawn"}
      end
    else
      out.targets[i] = {kind = tostring(t.kind), error = "unknown kind"}
    end
  end
  be:reloadCollision()
  -- The rays show that a wall has collision and where it stands.
  out.rays = {}
  for _, off in ipairs({-1, 0, 1}) do
    out.rays[#out.rays + 1] = {left_m = off, ahead_m = castRayStatic(p + left * off + vec3(0, 0, 0.3), d, 500)}
  end
  return jsonEncode(out)
end

local function command(vid, code)
  local veh = be:getObjectByID(vid)
  if not veh then return "no vehicle " .. tostring(vid) end
  veh:queueLuaCommand(code)
  return "ok"
end

local function clear()
  local out = {}
  for _, vid in ipairs(spawned) do
    local veh = be:getObjectByID(vid)
    if veh then
      local q = veh:getPosition()
      out[#out + 1] = {id = vid, model = veh:getJBeamFilename(), end_pos = {q.x, q.y, q.z}}
      veh:delete()
    end
  end
  for _, name in ipairs(placed) do
    local o = scenetree.findObject(name)
    if o then o:delete() end
  end
  placed, spawned = {}, {}
  be:reloadCollision()
  local result = jsonEncode({vehicles = out, instability = events})
  events = {}
  return result
end

local function onInstabilityDetected(vid)
  local veh = be:getObjectByID(vid)
  events[#events + 1] = {id = vid, model = veh and veh:getJBeamFilename() or ""}
end

local function takeEvents(clearEvents)
  local out = jsonEncode(events)
  if clearEvents then events = {} end
  return out
end

M.place = place
M.command = command
M.clear = clear
M.takeEvents = takeEvents
M.onInstabilityDetected = onInstabilityDetected

return M
