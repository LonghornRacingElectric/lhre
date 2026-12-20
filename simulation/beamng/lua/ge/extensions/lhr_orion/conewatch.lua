-- Watches one cone and the car for the cone abuse run. The vehicle Lua cannot see an untracked cone, and the
-- collision id list stayed empty for it, so the game engine side compares the two positions in each frame. Both
-- positions come from the same frame. The first frame in which the cone has moved gives the gap: the cone is then
-- in contact with the car, so its distance ahead of the car is the reach of the part that hit it. The cone's position
-- is the centre of its bounding box, which is on its axis. Its ref node is a base corner, up to 0.16 m off the axis.
local M = {}

local watch = nil

local function onUpdate(dtReal, dtSim, dtRaw)
  if not watch or watch.result then return end
  local cone, car = be:getObjectByID(watch.cone), be:getObjectByID(watch.car)
  if not cone or not car then return end
  local cx, cy = be:getObjectOOBBCenterXYZ(watch.cone)
  local vp = car:getPosition()
  local mx, my = cx - watch.x0, cy - watch.y0
  local moved = math.sqrt(mx * mx + my * my)
  local gap = (cx - vp.x) * watch.fx + (cy - vp.y) * watch.fy
  if moved > watch.threshold then
    watch.result = {gap_m = gap, gap_before_m = watch.last, moved_m = moved, frame_s = dtSim}
  end
  watch.last = gap
end

local function start(coneId, carId, fx, fy, threshold)
  local cone = be:getObjectByID(coneId)
  if not cone then return "no cone " .. tostring(coneId) end
  local x0, y0 = be:getObjectOOBBCenterXYZ(coneId)
  watch = {cone = coneId, car = carId, fx = fx, fy = fy, x0 = x0, y0 = y0, threshold = threshold or 0.02}
  return "watching"
end

local function result()
  if not watch or not watch.result then return "" end
  return jsonEncode(watch.result)
end

M.onUpdate = onUpdate
M.start = start
M.result = result

return M
