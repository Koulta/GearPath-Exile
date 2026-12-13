-- GearPath Exile: Item Power.
-- Grades an item's explicit mods against GGG's own mod data (as extracted by
-- Path of Building): which tier each mod is, and how well it rolled within that
-- tier. Build-independent: it answers "is this a good item?", while the PoB
-- comparison answers "is it good for me?".
--
--   tier fraction : T1 (best tier that exists for this base) = 1.0, lowest = 0.0
--   roll fraction : where the value sits inside the tier's range (min 0 .. max 1)
--   mod score     : 0.75 x tier fraction + 0.25 x roll fraction
--   Item Power    : 100 x (sum of mod scores) / 6   (6 = most affixes a rare can have)
--   For its level : the same, but tiers are counted only among those that can roll
--                   at the item's level, so a great early item still scores high.

local M = {}

local MAX_AFFIXES = 6
local compiled = {}      -- mod id -> { pattern, ranges } per line, built once

local function escapePattern(s)
	return (s:gsub("[%^%$%(%)%%%.%[%]%*%+%-%?]", "%%%0"))
end

-- "(85-109)% increased Physical Damage" -> Lua pattern with a capture per number,
-- plus the allowed range for each capture.
local function compileLine(text)
	local pattern, ranges, pos = "^", {}, 1
	while true do
		local s, e, a, b = text:find("%((%-?[%d%.]+)%-(%-?[%d%.]+)%)", pos)
		local sn, en, n = text:find("(%-?%d+%.?%d*)", pos)
		if s and (not sn or s <= sn) then
			pattern = pattern .. escapePattern(text:sub(pos, s - 1)) .. "(%-?[%d%.]+)"
			table.insert(ranges, { tonumber(a), tonumber(b) })
			pos = e + 1
		elseif sn then
			pattern = pattern .. escapePattern(text:sub(pos, sn - 1)) .. "(%-?[%d%.]+)"
			table.insert(ranges, { tonumber(n), tonumber(n) })
			pos = en + 1
		else
			break
		end
	end
	pattern = pattern .. escapePattern(text:sub(pos)) .. "$"
	return pattern, ranges
end

local function compiledMod(id, mod)
	local c = compiled[id]
	if not c then
		c = {}
		for i, line in ipairs(mod) do
			if type(line) == "string" then
				local p, r = compileLine(line)
				c[i] = { pattern = p, ranges = r }
			end
		end
		compiled[id] = c
	end
	return c
end

-- Weight of a mod on a base: the first weightKey the base has decides (GGG's rule).
local function canRoll(mod, tags)
	for i, key in ipairs(mod.weightKey or {}) do
		if key == "default" or tags[key] then
			return (mod.weightVal[i] or 0) > 0
		end
	end
	return false
end

-- Tier ladders per (group, affix type) for one base, highest level = T1.
local ladderCache = {}
local function laddersFor(base, tags)
	local key = base.name or tostring(base)
	if ladderCache[key] then return ladderCache[key] end
	local ladders, eligible = {}, {}
	for id, mod in pairs(data.itemMods.Item) do
		if type(mod) == "table" and (mod.type == "Prefix" or mod.type == "Suffix") and canRoll(mod, tags) then
			local g = tostring(mod.group) .. "|" .. mod.type
			ladders[g] = ladders[g] or {}
			table.insert(ladders[g], id)
			table.insert(eligible, id)
		end
	end
	for _, list in pairs(ladders) do
		table.sort(list, function(a, b) return (data.itemMods.Item[a].level or 0) > (data.itemMods.Item[b].level or 0) end)
	end
	ladderCache[key] = { ladders = ladders, eligible = eligible }
	return ladderCache[key]
end

local function tidyName(mod)
	local text = mod[1] or ""
	text = text:gsub("%(%-?[%d%.]+%-%-?[%d%.]+%)", "#"):gsub("%-?%d+%.?%d*", "#")
	return text
end

-- Find the mod (and tier) a single explicit line came from.
local function matchLine(line, info)
	local best
	for _, id in ipairs(info.eligible) do
		local mod = data.itemMods.Item[id]
		local c = compiledMod(id, mod)
		for li, cl in pairs(c) do
			local caps = { line:match(cl.pattern) }
			if #caps > 0 and #caps == #cl.ranges then
				local inside, rollSum = true, 0
				for i, v in ipairs(caps) do
					local val, r = tonumber(v), cl.ranges[i]
					local lo, hi = math.min(r[1], r[2]), math.max(r[1], r[2])
					if not val or val < lo - 1e-6 or val > hi + 1e-6 then inside = false; break end
					rollSum = rollSum + (hi > lo and (val - lo) / (hi - lo) or 1)
				end
				if inside then
					-- Prefer single-line mods; a hybrid's line can also match.
					local score = (#mod == 1 and 1 or 0)
					if not best or score > best.pref or (score == best.pref and (mod.level or 0) > (best.mod.level or 0)) then
						best = { id = id, mod = mod, roll = rollSum / #caps, pref = score }
					end
				end
			end
		end
	end
	return best
end

function M.score(item)
	if not item or not item.base then
		return nil
	end
	if item.rarity == "UNIQUE" or item.rarity == "RELIC" then
		return { unique = true, itemLevel = item.itemLevel }
	end
	local tags = item.base.tags or {}
	local info = laddersFor(item.base, tags)
	local mods, total, relTotal, seenHybrid = {}, 0, 0, {}
	for _, ml in ipairs(item.explicitModLines or {}) do
		if not ml.crafted and not ml.rune and not ml.enchant then
			local m = matchLine(ml.line, info)
			if m then
				local g = tostring(m.mod.group) .. "|" .. m.mod.type
				local ladder = info.ladders[g]
				local tier, count = 1, #ladder
				for i, id in ipairs(ladder) do if id == m.id then tier = i break end end
				local tierFrac = count > 1 and (count - tier) / (count - 1) or 1
				local s = 0.75 * tierFrac + 0.25 * m.roll
				-- Same grade, but only against tiers that can exist at this item level.
				local ilvl = item.itemLevel or 100
				local avail, relTier = 0, nil
				for _, id in ipairs(ladder) do
					if (data.itemMods.Item[id].level or 0) <= ilvl or id == m.id then
						avail = avail + 1
						if id == m.id then relTier = avail end
					end
				end
				local relFrac = avail > 1 and (avail - relTier) / (avail - 1) or 1
				local rs = 0.75 * relFrac + 0.25 * m.roll
				-- A hybrid mod's two lines count once.
				if not seenHybrid[m.id] then
					total = total + s
					relTotal = relTotal + rs
					seenHybrid[m.id] = true
				end
				table.insert(mods, { line = ml.line, tier = tier, tiers = count, roll = m.roll,
					score = s, affix = m.mod.type, modLevel = m.mod.level, name = tidyName(m.mod) })
			else
				table.insert(mods, { line = ml.line, unknown = true })
			end
		end
	end
	table.sort(mods, function(a, b) return (a.score or -1) > (b.score or -1) end)
	local power = math.floor(math.min(100, 100 * total / MAX_AFFIXES) + 0.5)
	-- "For its level": the same scale, measured against what this item level allows.
	local forLevel = math.floor(math.min(100, 100 * relTotal / MAX_AFFIXES) + 0.5)
	return { power = power, forLevel = forLevel, itemLevel = item.itemLevel, mods = mods }
end

return M
