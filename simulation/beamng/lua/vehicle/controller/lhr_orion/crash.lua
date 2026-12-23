-- The game breaks a group's beams but not its torsion bars. See the README.
local M = {}

local barsOfGroup = {}
local released = {}

local function groupsOf(value)
  if type(value) == "table" then return value end
  if value and value ~= "" then return {value} end
  return {}
end

local function init(jbeamData)
  barsOfGroup, released = {}, {}
  local byName = {}
  for _, t in pairs(v.data.torsionbars or {}) do
    if t.name then byName[t.name] = t.cid end
  end
  for name, groups in pairs(jbeamData.barGroups or {}) do
    local cid = byName[name]
    if cid then
      for _, g in ipairs(groupsOf(groups)) do
        barsOfGroup[g] = barsOfGroup[g] or {}
        table.insert(barsOfGroup[g], cid)
      end
    end
  end
end

local function beamBroken(id, energy)
  local beam = v.data.beams[id]
  if not beam then return end
  for _, g in ipairs(groupsOf(beam.breakGroup)) do
    for _, cid in ipairs(barsOfGroup[g] or {}) do
      if not released[cid] then
        released[cid] = true
        obj:setTorsionbarSpringDamp(cid, 0, 0)
      end
    end
  end
end

local function reset()
  for cid in pairs(released) do
    local t = v.data.torsionbars[cid]
    if t then obj:setTorsionbarSpringDamp(cid, t.spring or 0, t.damp or 0) end
  end
  released = {}
end

M.init = init
M.reset = reset
M.beamBroken = beamBroken

return M
