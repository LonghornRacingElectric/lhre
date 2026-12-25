-- Hides the driver's head in the driver camera. The camera is at the driver's eye, inside the helmet, so the helmet
-- filled the view and hid the dash. The game hides the head of its own seat occupants in the first person view with
-- the same per-view flag. The driver model's arms and hands stay in view. The mannequin is one mesh, so all of it
-- goes. Other cameras and other players still show the driver.
local M = {}

local MESHES = {"lhr_orion_driver", "lhr_orion_driver_head"}
local CAMERA = "driver"
local PLAYER = 0

-- vehicle id -> the flag that this extension last set
local hidden = {}
local lastId = nil

local function set(veh, value)
  for _, mesh in ipairs(MESHES) do
    veh:setMeshHiddenInRenderView(mesh, PLAYER, value)
  end
  hidden[veh:getId()] = value
end

local function onUpdate()
  local veh = be:getPlayerVehicle(PLAYER)
  local id = veh and veh:getId()
  if lastId and lastId ~= id and hidden[lastId] then
    local old = be:getObjectByID(lastId)
    if old then
      set(old, false)
    end
  end
  lastId = id
  if not veh or veh:getJBeamFilename() ~= "lhr_orion" or not core_camera then return end
  local want = core_camera.getActiveCamName(PLAYER) == CAMERA
  if hidden[id] ~= want then
    set(veh, want)
  end
end

-- A respawn or a reset can make the meshes again, so the flag is set again in the next frame.
local function onVehicleSpawned(id)
  hidden[id] = nil
end

local function onVehicleResetted(id)
  hidden[id] = nil
end

local function onVehicleDestroyed(id)
  hidden[id] = nil
  if lastId == id then
    lastId = nil
  end
end

local function isHidden(id)
  return hidden[id] == true
end

M.onUpdate = onUpdate
M.onVehicleSpawned = onVehicleSpawned
M.onVehicleResetted = onVehicleResetted
M.onVehicleDestroyed = onVehicleDestroyed
M.isHidden = isHidden

return M
