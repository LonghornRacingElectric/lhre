-- Counts physics instability events for the BeamNG.tech backend. BeamNG.drive's MCP server keeps its own count, but
-- BeamNG.tech runs without the MCP server, so the runner reads this count.
local M = {}

local count = 0

local function onInstabilityDetected(vid)
  count = count + 1
end

-- Returns the count since the last clear. Clears it when clear is true.
local function take(clear)
  local n = count
  if clear then count = 0 end
  return n
end

M.onInstabilityDetected = onInstabilityDetected
M.take = take

return M
