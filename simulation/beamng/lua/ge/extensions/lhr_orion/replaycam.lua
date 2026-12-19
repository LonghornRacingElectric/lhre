-- The roll hoop camera's pose for the replay capture, rigid on the chassis nodes and with no smoothing. It takes the
-- same nodes and offset as the onboard.rollhoop camera row and the same math as the game's onboard camera mode
-- (core/cameraModes/onboard.lua), so a capture sees what that camera sees, without the game's camera filters.
local M = {}

local cids = nil
local offset = {x = 0, y = 0, z = 0}

-- Finds the node ids of the camera, back, ref and up nodes on the player vehicle. names: {cam, back, ref, up}.
local function setup(names, off)
  local veh = be:getPlayerVehicle(0)
  if not veh then return "no vehicle" end
  local data = core_vehicle_manager.getVehicleData(veh:getID())
  local nodes = data and data.vdata and data.vdata.nodes
  if not nodes then return "no node data" end
  local byName = {}
  for _, n in pairs(nodes) do
    if type(n) == "table" and n.name and n.cid then byName[n.name] = n.cid end
  end
  local out = {}
  for i, name in ipairs(names) do
    if not byName[name] then return "no node " .. tostring(name) end
    out[i] = byName[name]
  end
  cids = out
  offset = {x = off.x or 0, y = off.y or 0, z = off.z or 0}
  return string.format("ok|%d|%d|%d|%d", out[1], out[2], out[3], out[4])
end

-- The camera position, forward and up in world coordinates, and the vehicle position, as text:
-- px,py,pz,fx,fy,fz,ux,uy,uz,vx,vy,vz.
local function pose()
  local veh = be:getPlayerVehicle(0)
  if not veh or not cids then return "not set up" end
  local car = veh:getPosition()
  local cam = vec3(veh:getNodePositionXYZ(cids[1]))
  local back = vec3(veh:getNodePositionXYZ(cids[2]))
  local ref = vec3(veh:getNodePositionXYZ(cids[3]))
  local up = vec3(veh:getNodePositionXYZ(cids[4]))
  local dir = ref - back
  dir:normalize()
  local camUp = up - ref
  local left = dir:cross(camUp)
  left:normalize()
  camUp = left:cross(dir)
  camUp:normalize()
  local p = car + cam + dir * offset.x - left * offset.y + camUp * offset.z
  return string.format("%.5f,%.5f,%.5f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.5f,%.5f,%.5f",
    p.x, p.y, p.z, dir.x, dir.y, dir.z, camUp.x, camUp.y, camUp.z, car.x, car.y, car.z)
end

M.setup = setup
M.pose = pose
return M
