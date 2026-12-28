local M = {}

local cids, truth, ids = {}, {}, {}

local function add(text) truth[#truth + 1] = text end

local function setup(names)
  local veh = be:getPlayerVehicle(0)
  if not veh then return "no vehicle" end
  local data = core_vehicle_manager.getVehicleData(veh:getID()).vdata
  local section = data.lhr_orion_chassis
  if not section then return "no chassis nodes" end
  cids, truth, ids = section.chassisNodes_nodes, {}, {}
  local byName = {}
  for _, id in pairs(tech_sensors.getActiveCameraSensors()) do byName[tech_sensors.getCameraSensorName(id)] = id end
  for i, name in ipairs(names) do
    if not byName[name] then return "no camera " .. name end
    ids[i] = byName[name]
  end
  local rest = {}
  for i, cid in ipairs(cids) do
    local n = data.nodes[cid]
    rest[i] = {n.pos.x, n.pos.y, n.pos.z, n.nodeWeight}
  end
  return "ok|" .. jsonEncode(rest)
end

local function ask()
  be:getPlayerVehicle(0):queueLuaCommand("extensions.lhr__orion_truthlog.send()")
end

local function state()
  local veh = be:getPlayerVehicle(0)
  local car, out = veh:getPosition(), {}
  for i, cid in ipairs(cids) do
    local x, y, z = veh:getNodePositionXYZ(cid)
    out[i] = string.format("%.6f,%.6f,%.6f", car.x + x, car.y + y, car.z + z)
  end
  local rows = table.concat(truth, ";")
  truth = {}
  return table.concat(out, ",") .. "|" .. rows
end

local function mainView(pose, fovY)
  local q = quatFromDir(vec3(pose[4], pose[5], pose[6]), vec3(pose[7], pose[8], pose[9]))
  core_camera.setPosRot(0, pose[1], pose[2], pose[3], q.x, q.y, q.z, q.w)
  core_camera.setFOV(0, fovY)
end

local function shoot(poses)
  local out = {}
  for i, c in ipairs(poses) do
    local id = ids[c[1]]
    tech_sensors.setCameraSensorPosition(id, vec3(c[2], c[3], c[4]), true)
    tech_sensors.setCameraSensorDirection(id, vec3(c[5], c[6], c[7]))
    tech_sensors.setCameraSensorUp(id, vec3(c[8], c[9], c[10]))
    out[i] = tostring(tech_sensors.sendCameraRequest(id))
  end
  return table.concat(out, ",")
end

local function ready(requests)
  for _, id in ipairs(requests) do
    if not tech_sensors.isRequestComplete(id) then return "0" end
  end
  return "1"
end

M.add = add
M.ask = ask
M.setup = setup
M.state = state
M.mainView = mainView
M.shoot = shoot
M.ready = ready
return M
