-- GearPath Exile proof of concept: item upgrade delta engine.
-- Runs Path of Building (PoE 2) headless, loads a build, swaps an item in,
-- and prints before/after stats as JSON. Read-only: never touches the game.
--
-- Usage (from PoB's src folder):
--   luajit engine.lua <build.xml> <item.txt> [slot]
--   luajit engine.lua --make-sample <out.xml>
-- Run it with the Path of Building folder as the working directory
-- (an installed copy or a source checkout's src folder).

local args = { ... }
local scriptDir = (arg and arg[0] or ""):match("^(.*)[/\\]") or "."

-- Silence PoB's startup chatter so stdout is pure JSON.
local realPrint = print
print = function() end
-- Installed copies of PoB don't ship the headless wrapper, so we carry our own
-- (from PoB's MIT-licensed source) and fall back to PoB's copy if present.
local ownWrapper = scriptDir .. "/HeadlessWrapper.lua"
local fw = io.open(ownWrapper, "r")
if fw then fw:close(); dofile(ownWrapper) else dofile("HeadlessWrapper.lua") end
local dkjson = require("dkjson")
-- GearPath's data corrections (see gearpath_patches.lua).
local fp = io.open(scriptDir .. "/gearpath_patches.lua", "r")
if fp then fp:close(); dofile(scriptDir .. "/gearpath_patches.lua") end
local ItemPower = dofile(scriptDir .. "/itempower.lua")

local function readFile(path)
	local f = assert(io.open(path, "rb"), "cannot open " .. path)
	local s = f:read("*a"); f:close(); return s
end

local function settle()
	build.buildFlag = true
	runCallback("OnFrame")
end

-- Stats the overlay card shows. PoB output keys.
local STATS = {
	{ key = "FullDPS",        label = "DPS" },
	{ key = "CombinedDPS",    label = "Skill DPS" },
	{ key = "Life",           label = "Life" },
	{ key = "TotalEHP",       label = "EHP" },
	{ key = "Armour",         label = "Armour" },
	{ key = "Evasion",        label = "Evasion" },
	{ key = "FireResist",     label = "Fire Res" },
	{ key = "ColdResist",     label = "Cold Res" },
	{ key = "LightningResist",label = "Lightning Res" },
	{ key = "ChaosResist",    label = "Chaos Res" },
	{ key = "EnergyShield",   label = "Energy Shield" },
	{ key = "Mana",           label = "Mana" },
	{ key = "Spirit",         label = "Spirit" },
	{ key = "HitChance",      label = "Hit Chance" },
	{ key = "Speed",          label = "Attack/Cast Speed" },
	{ key = "CritChance",     label = "Crit Chance" },
	{ key = "EffectiveMovementSpeedMod", label = "Movement Speed" },
	{ key = "BlockChance",    label = "Block" },
}

local function pick(output)
	local t = {}
	for _, s in ipairs(STATS) do t[s.key] = tonumber(output[s.key]) or 0 end
	-- FullDPS is 0 unless skills are flagged for it; fall back to the main skill.
	if t.FullDPS == 0 then t.FullDPS = t.CombinedDPS end
	return t
end

if args[1] == "--make-sample" then
	-- A small Duelist two-hand-sword build so the PoC can run without a user build.
	newBuild()
	local classId = build.spec.tree.classNameMap["Duelist"]
	if classId then build.spec:SelectClass(classId) end
	build.skillsTab:PasteSocketGroup("Label: Cyclone\nCyclone 10/0  1\n")
	settle()
	local function equip(raw)
		build.itemsTab:CreateDisplayItemFromRaw(raw)
		build.itemsTab:AddDisplayItem()
		settle()
	end
	equip("Rarity: Rare\nGrim Edge\nRitual Sword\nAdds 8 to 15 Physical Damage\n+20 to Strength")
	equip("Rarity: Rare\nIron Band\nGold Ring\n+30 to maximum Life\n+15% to Fire Resistance")
	equip("Rarity: Rare\nWorn Treads\nRawhide Boots\n+25 to maximum Life\n10% increased Movement Speed")
	build.characterLevel = 40
	if build.characterLevelAutoMode ~= nil then build.characterLevelAutoMode = false end
	settle()
	local out = assert(io.open(args[2], "wb"))
	out:write(build:SaveDB("GearPath Exile sample")); out:close()
	realPrint(dkjson.encode({ ok = true, saved = args[2], stats = pick(build.calcsTab.mainOutput) }))
	return
end

local tLoad = 0
local function loadBuild(xmlPath)
	local t0 = os.clock()
	loadBuildFromXML(readFile(xmlPath), "build")
	settle()
	tLoad = os.clock() - t0
end

-- Compare one item (raw text as copied in game) against the loaded build.
local function compare(raw, forcedSlot)
	raw = raw:gsub("\r\n", "\n")
	local item = new("Item"):Item(raw)
	if not item.base then
		return { ok = false, error = "Could not read that item. Copy it in game (hover + Ctrl+C) and try again." }
	end
	-- Which slots can this item go in? Rings and the like have two choices: test both.
	local slots = {}
	if forcedSlot and forcedSlot ~= "" then
		slots = { forcedSlot }
	else
		for _, slot in ipairs(build.itemsTab.orderedSlots) do
			-- Skip jewel sockets and weapon-swap sets: the PoC compares your main gear.
			local swapSet = slot.slotName:find("Swap") or slot.slotName:find("Set %d")
			if not slot.nodeId and not swapSet and build.itemsTab:IsItemValidForSlot(item, slot.slotName) then
				table.insert(slots, slot.slotName)
			end
		end
	end
	if #slots == 0 then
		return { ok = false, error = "No gear slot in this build can use a " .. tostring(item.base.type) }
	end
	local t1 = os.clock()
	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local before = pick(calcBase)
	local results = {}
	for _, slotName in ipairs(slots) do
		local out = calcFunc({ repSlotName = slotName, repItem = item })
		local sel = build.itemsTab.activeItemSet[slotName]
		local equipped = sel and build.itemsTab.items[sel.selItemId or 0]
		table.insert(results, { slot = slotName, replaces = equipped and equipped.name or "(empty)", after = pick(out) })
	end
	return {
		ok = true,
		item = { name = item.name, base = item.baseName, rarity = item.rarity, type = item.base.type },
		itemPower = ItemPower.score(item),
		before = before,
		results = results,
		labels = STATS,
		timing = { loadSeconds = tLoad, calcSeconds = os.clock() - t1 },
	}
end

local function emit(t)
	io.stdout:write(dkjson.encode(t), "\n")
	io.stdout:flush()
end

if args[1] == "--serve" then
	-- Server mode for the overlay: load the build once, then answer one JSON
	-- request per line on stdin: {"item": "<text>", "slot": "", "build": "<xml path>"}.
	loadBuild(args[2])
	emit({ ready = true, loadSeconds = tLoad })
	for line in io.stdin:lines() do
		local req = dkjson.decode(line)
		if type(req) ~= "table" then
			emit({ ok = false, error = "bad request" })
		else
			local ok, res = pcall(function()
				if req.build and req.build ~= "" then loadBuild(req.build) end
				if req.item then return compare(req.item, req.slot) end
				return { ok = true, reloaded = true, loadSeconds = tLoad }
			end)
			emit(ok and res or { ok = false, error = tostring(res) })
		end
	end
	return
end

loadBuild(args[1])
emit(compare(readFile(args[2]), args[3]))
