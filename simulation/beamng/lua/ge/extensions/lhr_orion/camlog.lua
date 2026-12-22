-- The game engine side of the Orion drive logger. It logs what the player sees: the active camera's name, position
-- and direction in each frame, against the player vehicle's direction and velocity. Like the vehicle logger, it keeps
-- the last preSeconds in a ring buffer, so a log that the driver starts after an event still holds the event.
local M = {}

local atan2, sqrt = math.atan2, math.sqrt
local DEG = 180 / math.pi
local PRE_SECONDS = 20
local MAX_ROWS = 200000
local COLUMNS = {"t_s", "recording", "camera", "cam_x_m", "cam_y_m", "cam_z_m", "cam_heading_deg", "cam_pitch_deg",
  "veh_heading_deg", "vel_heading_deg", "speed_mps", "cam_minus_veh_deg", "frame_s"}

local t = 0
local ring, head = {}, 0
local recording, rows, path = false, nil, nil

local function heading(x, y)
  return atan2(y, x) * DEG
end

local function wrapDeg(a)
  while a > 180 do a = a - 360 end
  while a < -180 do a = a + 360 end
  return a
end

local function onUpdate(dtReal, dtSim, dtRaw)
  t = t + (dtSim or 0)
  local veh = be:getPlayerVehicle(0)
  if not veh or not core_camera then return end
  local name = core_camera.getActiveCamName() or ""
  local p = core_camera.getPosition()
  local fwd = core_camera.getForward()
  local d = veh:getDirectionVector()
  local v = veh:getVelocity()
  local camH = heading(fwd.x, fwd.y)
  local vehH = heading(d.x, d.y)
  local speed = sqrt(v.x * v.x + v.y * v.y)
  local row = {t, recording and 1 or 0, name, p.x, p.y, p.z, camH, math.asin(math.max(-1, math.min(1, fwd.z))) * DEG,
    vehH, speed > 0.5 and heading(v.x, v.y) or vehH, speed, wrapDeg(camH - vehH), dtSim or 0}
  if recording then
    rows[#rows + 1] = row
    if #rows >= MAX_ROWS then M.stop() end
  else
    head = head + 1
    ring[head] = row
    -- Drop the rows older than PRE_SECONDS, from the front.
    local first = ring.first or 1
    while first < head and ring[first] and t - ring[first][1] > PRE_SECONDS do
      ring[first] = nil
      first = first + 1
    end
    ring.first = first
  end
end

local function start(csvPath)
  if recording then return end
  rows = {}
  for i = ring.first or 1, head do
    if ring[i] then rows[#rows + 1] = ring[i] end
  end
  ring, head = {}, 0
  recording, path = true, csvPath
end

local function stop()
  if not recording then return end
  recording = false
  local lines = {table.concat(COLUMNS, ",")}
  for _, r in ipairs(rows) do
    local cells = {}
    for i, x in ipairs(r) do
      cells[i] = type(x) == "number" and string.format("%.6g", x) or tostring(x)
    end
    lines[#lines + 1] = table.concat(cells, ",")
  end
  if path then writeFile(path, table.concat(lines, "\n") .. "\n") end
  rows = nil
end

M.onUpdate = onUpdate
M.start = start
M.stop = stop

return M
