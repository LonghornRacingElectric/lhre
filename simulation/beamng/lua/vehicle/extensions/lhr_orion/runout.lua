local M = {}
local rec = nil
local hold = nil
local holdK = 0

local function centroid(list)
  local c = vec3()
  for _, cid in ipairs(list) do c = c + obj:getNodePosition(cid) end
  return c / #list
end

local function setSpeed(v)
  hold = v
  enablePhysicsStepHook()
end

local function start(seconds)
  rec = {t = 0, T = seconds or 4, k = 0, w = {}}
  for _, wd in pairs(v.data.wheels) do
    local p1, p2 = obj:getNodePosition(wd.node1), obj:getNodePosition(wd.node2)
    local ax = (p2 - p1):normalized()
    local mid = (p1 + p2) * 0.5
    local inner, outer = {}, {}
    for _, cid in pairs(wd.nodes) do
      if (obj:getNodePosition(cid) - mid):dot(ax) < 0 then table.insert(inner, cid) else table.insert(outer, cid) end
    end
    rec.w[wd.name] = {n1 = wd.node1, n2 = wd.node2, inner = inner, outer = outer, s = {lat = {}, rad = {}, hcam = {}, htoe = {}, cam = {}, toe = {}}}
  end
  enablePhysicsStepHook()
end

local function onPhysicsStep(dt)
  holdK = (holdK or 0) + 1
  if hold and holdK % 100 == 0 then
    local spd = obj:getVelocity():length()
    local e = hold - spd
    input.event("throttle", clamp(0.08 * e + 0.04 + 0.004 * hold, 0, 1), 2)
  end
  if not rec or rec.done then return end
  rec.t = rec.t + dt
  rec.k = rec.k + 1
  if rec.k % 4 ~= 0 then return end
  local up, fwd = obj:getDirectionVectorUp(), obj:getDirectionVector()
  for _, w in pairs(rec.w) do
    local p1, p2 = obj:getNodePosition(w.n1), obj:getNodePosition(w.n2)
    local ax = (p2 - p1):normalized()
    local ci, co = centroid(w.inner), centroid(w.outer)
    local hax = (co - ci):normalized()
    if hax:dot(ax) < 0 then hax = -hax end
    local d = (ci + co) * 0.5 - (p1 + p2) * 0.5
    local s = w.s
    table.insert(s.lat, d:dot(ax) * 1000)
    table.insert(s.rad, (d - ax * d:dot(ax)):length() * 1000)
    table.insert(s.hcam, math.deg((hax - ax):dot(up)))
    table.insert(s.htoe, math.deg((hax - ax):dot(fwd)))
    table.insert(s.cam, math.deg(ax:dot(up)))
    table.insert(s.toe, math.deg(ax:dot(fwd)))
  end
  if rec.t >= rec.T then rec.done = true end
end

local function stats(x, T)
  local n, m = #x, 0
  for i = 1, n do m = m + x[i] end
  m = m / n
  local lo, hi, zc = math.huge, -math.huge, 0
  for i = 1, n do
    lo, hi = math.min(lo, x[i]), math.max(hi, x[i])
    if i > 1 and (x[i - 1] - m) * (x[i] - m) < 0 then zc = zc + 1 end
  end
  return {mean = m, p2p = hi - lo, hz = zc / (2 * T)}
end

local function summary()
  if not rec then return "not started" end
  if not rec.done then return "running " .. tostring(rec.t) end
  local out = {speed = obj:getVelocity():length()}
  for name, w in pairs(rec.w) do
    local r = {}
    for k, x in pairs(w.s) do r[k] = stats(x, rec.T) end
    out[name] = r
  end
  return jsonEncode(out)
end

M.start = start
M.summary = summary
M.setSpeed = setSpeed
M.onPhysicsStep = onPhysicsStep
return M
