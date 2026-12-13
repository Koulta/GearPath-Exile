-- GearPath Exile: export Path of Building 2's game data to one JSON database.
-- Usage (from the Path of Building folder):  luajit export_db.lua <out.json> [version text]
-- Read-only: it loads PoB's data files and writes nothing else.

local args = { ... }
if #args == 0 and arg then args = { arg[1], arg[2] } end
local realPrint = print
print = function() end
local scriptDir = (arg and arg[0] or ""):match("^(.*)[/\\]") or "."
dofile(scriptDir .. "/HeadlessWrapper.lua")
local dkjson = require("dkjson")

local outPath, versionText = args[1], args[2] or ""
if not outPath then
	realPrint("usage: luajit export_db.lua <out.json> [version text]")
	os.exit(1)
end

local function sortedKeys(t)
	local k = {}
	for key in pairs(t) do k[#k + 1] = key end
	table.sort(k, function(a, b) return tostring(a) < tostring(b) end)
	return k
end

local function list(t)
	local out = {}
	if type(t) == "table" then
		for _, v in ipairs(t) do out[#out + 1] = v end
	end
	return out
end

-- Tags a mod can roll on (weight above zero).
local function rollsOn(mod)
	local tags = {}
	for i, key in ipairs(mod.weightKey or {}) do
		local w = mod.weightVal and mod.weightVal[i]
		if w and w > 0 then tags[#tags + 1] = key end
	end
	return tags
end

---------------------------------------------------------------- bases
local bases = {}
for _, id in ipairs(sortedKeys(data.itemBases)) do
	local b = data.itemBases[id]
	if not b.hidden then
		local tags = {}
		for tag, on in pairs(b.tags or {}) do if on then tags[#tags + 1] = tag end end
		table.sort(tags)
		bases[#bases + 1] = {
			id = id,
			name = b.name,
			type = b.type,
			subType = b.subType,
			tags = tags,
			implicit = b.implicit,
			req = b.req and { level = b.req.level, str = b.req.str, dex = b.req.dex, int = b.req.int } or nil,
			weapon = b.weapon,
			armour = b.armour,
			flask = b.flask,
			charm = b.charm,
			quality = b.quality,
			sockets = b.socketLimit,
		}
	end
end

---------------------------------------------------------------- mods
-- Tiers: within one group and affix type, the highest-level version is T1.
local mods = {}
for _, domain in ipairs(sortedKeys(data.itemMods)) do
	local groups = {}
	for id, m in pairs(data.itemMods[domain]) do
		if type(m) == "table" then
			local key = tostring(m.group) .. "|" .. tostring(m.type)
			groups[key] = groups[key] or {}
			table.insert(groups[key], { id = id, m = m })
		end
	end
	for _, key in ipairs(sortedKeys(groups)) do
		local g = groups[key]
		table.sort(g, function(a, b) return (a.m.level or 0) > (b.m.level or 0) end)
		for tier, e in ipairs(g) do
			local m = e.m
			mods[#mods + 1] = {
				id = e.id,
				domain = domain,
				text = list(m),
				affix = m.affix,
				type = m.type,
				group = m.group,
				level = m.level,
				tier = tier,
				tierCount = #g,
				rollsOn = rollsOn(m),
				modTags = list(m.modTags),
			}
		end
	end
end

---------------------------------------------------------------- gems
local gems = {}
for _, id in ipairs(sortedKeys(data.gems)) do
	local g = data.gems[id]
	local tags = {}
	for tag, on in pairs(g.tags or {}) do if on then tags[#tags + 1] = tag end end
	table.sort(tags)
	gems[#gems + 1] = {
		id = id,
		name = g.name,
		gemType = g.gemType,
		support = g.grantedEffect and g.grantedEffect.support or false,
		family = g.gemFamily,
		tier = g.Tier,
		maxLevel = g.naturalMaxLevel,
		req = { str = g.reqStr, dex = g.reqDex, int = g.reqInt },
		tags = tags,
		tagString = g.tagString,
		skillId = g.grantedEffectId,
	}
end

---------------------------------------------------------------- uniques
local uniques = {}
for _, category in ipairs(sortedKeys(data.uniques)) do
	for _, raw in ipairs(data.uniques[category]) do
		if type(raw) == "string" then
			local lines = {}
			for line in raw:gmatch("[^\r\n]+") do lines[#lines + 1] = line end
			local mods = {}
			for i = 3, #lines do
				local l = lines[i]
				if not l:match("^%a[%a ]*:") then mods[#mods + 1] = (l:gsub("^{[^}]*}", "")) end
			end
			uniques[#uniques + 1] = { name = lines[1], base = lines[2], category = category, mods = mods }
		end
	end
end

---------------------------------------------------------------- keystones
local keystones = {}
for _, name in ipairs(sortedKeys(data.keystones or {})) do
	keystones[#keystones + 1] = name
end

local db = {
	meta = {
		source = "Path of Building Community (PoE2), MIT licence",
		pobVersion = versionText,
		generated = os.date("!%Y-%m-%dT%H:%M:%SZ"),
		counts = { bases = #bases, mods = #mods, gems = #gems, uniques = #uniques, keystones = #keystones },
		note = "This product isn't affiliated with or endorsed by Grinding Gear Games in any way.",
	},
	bases = bases,
	mods = mods,
	gems = gems,
	uniques = uniques,
	keystones = keystones,
}

local f = assert(io.open(outPath, "w"))
f:write(dkjson.encode(db, { indent = false }))
f:close()
realPrint(dkjson.encode({ ok = true, counts = db.meta.counts }))
