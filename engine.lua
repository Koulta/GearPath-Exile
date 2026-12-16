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
	{ key = "LifeRegenRecovery",  label = "Life Regen" },
	{ key = "LifeLeechRateTotal", label = "Life Leech" },
	{ key = "LifeOnHitRate",      label = "Life on Hit" },
	{ key = "Sustain",            label = "Sustain" },
}

local function pick(output)
	local t = {}
	for _, s in ipairs(STATS) do t[s.key] = tonumber(output[s.key]) or 0 end
	-- FullDPS is 0 unless skills are flagged for it; fall back to the main skill.
	if t.FullDPS == 0 then t.FullDPS = t.CombinedDPS end
	-- Sustain: life recovered per second from regeneration, leech and life gained on hit.
	t.Sustain = t.LifeRegenRecovery + t.LifeLeechRateTotal + t.LifeOnHitRate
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

-- Where the player is in the campaign: 1-4 = Act 1-4, 5 = Interludes, 6 = Endgame.
-- Quest rewards from earlier acts are counted as done, the elemental resistance
-- penalty matches the act, and enemies are normal monsters near your level.
local RES_PENALTY = { 0, -10, -20, -30, -40, -60 }
local function applyProgress(cfg)
	if type(cfg) ~= "table" or not cfg.act then return end
	local act = math.max(1, math.min(6, tonumber(cfg.act) or 1))
	local inp = build.configTab.input
	for _, q in ipairs(data.questRewards or {}) do
		if q.useConfig ~= false and q.Stat then
			inp["quest" .. q.Description .. q.Area .. q.Info] = (q.Act < act) or (act == 6)
		end
	end
	inp.resistancePenalty = RES_PENALTY[act]
	inp.enemyIsBoss = cfg.enemyIsBoss or "None"
	inp.enemyLevel = tonumber(cfg.enemyLevel) or math.min(84, (build.characterLevel or 1) + 2)
	build.configTab:BuildModList()
	settle()
end

-- ---------------------------------------------------------------- PoB2 sync
-- "Memory": gear and skill setups GearPath remembers. After a build loads, any
-- equipment slot that's empty and any remembered skill setup that's missing gets
-- filled from memory (e.g. 1.0 items the installed Path of Building can't import
-- yet). What the build already has always wins.
local GEAR_SLOTS = { "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots",
	"Amulet", "Ring 1", "Ring 2", "Belt" }

local function groupText(g)
	local t = { "Label: " .. (g.label or "") }
	for _, gem in ipairs(g.gemList or {}) do
		local prefix = gem.skillId and ("skillId:" .. gem.skillId .. " ") or ""
		t[#t + 1] = string.format("%s%s %d/%d %s 1", prefix, gem.nameSpec or "", gem.level or 1, gem.quality or 0,
			gem.enabled == false and "DISABLED" or "")
	end
	return table.concat(t, "\n") .. "\n"
end

-- A skill group's name: its label, or its first active (non-support) gem. Imported
-- groups have no label, so the gem name is what identifies them across imports.
local function groupName(g)
	if g.label and g.label:match("%S") then return g.label end
	for _, gem in ipairs(g.gemList or {}) do
		local ge = gem.gemData and gem.gemData.grantedEffect
		if gem.nameSpec and gem.nameSpec ~= "" and not (ge and ge.support) then return gem.nameSpec end
	end
	return nil
end

local function skillNames()
	local names = {}
	for _, g in ipairs(build.skillsTab.socketGroupList) do
		local n = groupName(g)
		if n and g.enabled ~= false then names[#names + 1] = n end
	end
	return names
end

-- Make the named skill the main skill (Path of Building's import resets it to the first group).
-- Only the group we flagged for Full DPS is un-flagged again when the main skill changes,
-- so switching back and forth never leaves extra skills counted in your DPS.
local flagged
local function setMain(name)
	for i, g in ipairs(build.skillsTab.socketGroupList) do
		if groupName(g) == name then
			if flagged and flagged.group ~= g then flagged.group.includeInFullDPS = flagged.was end
			if not (flagged and flagged.group == g) then flagged = { group = g, was = g.includeInFullDPS } end
			build.mainSocketGroup = i
			g.includeInFullDPS = true
			settle()
			return true
		end
	end
	return false
end

local function snapshot()
	local items, skills = {}, {}
	for _, slot in ipairs(GEAR_SLOTS) do
		local sl = build.itemsTab.slots[slot]
		local it = sl and build.itemsTab.items[sl.selItemId or 0]
		if it then items[slot] = it.raw or it:BuildRaw() end
	end
	for i, g in ipairs(build.skillsTab.socketGroupList) do
		local n = groupName(g)
		if n and g.gemList and #g.gemList > 0 then
			skills[#skills + 1] = { label = n, text = groupText(g), main = (i == build.mainSocketGroup) }
		end
	end
	return { items = items, skills = skills }
end

local function fillGaps(memory)
	if type(memory) ~= "table" then return {} end
	local filled = {}
	for slot, entry in pairs(memory.items or {}) do
		local raw, force = entry, false
		if type(entry) == "table" then raw, force = entry.raw, entry.force end
		local sl = build.itemsTab.slots[slot]
		if sl and raw and (force or not build.itemsTab.items[sl.selItemId or 0]) then
			local it = new("Item"):Item(raw)
			if it.base then
				build.itemsTab:AddItem(it, true)
				sl:SetSelItemId(it.id)
				filled[#filled + 1] = slot .. ": " .. (it.name or "?")
			end
		end
	end
	build.itemsTab:PopulateSlots()
	local mainLabel
	for _, sk in ipairs(memory.skills or {}) do
		local have
		for _, g in ipairs(build.skillsTab.socketGroupList) do
			if groupName(g) == sk.label then have = g; break end
		end
		if not have then
			build.skillsTab:PasteSocketGroup(sk.text)
			filled[#filled + 1] = "skill: " .. sk.label
		end
		if sk.main then mainLabel = sk.label end
	end
	if mainLabel then
		for i, g in ipairs(build.skillsTab.socketGroupList) do
			if g.label == mainLabel then build.mainSocketGroup = i; g.includeInFullDPS = true end
		end
	end
	settle()
	return filled
end

local function saveTo(path)
	local f = assert(io.open(path, "w"))
	f:write(build:SaveDB("GearPath"))
	f:close()
	return path
end

-- The build's own numbers, to compare with the character sheet in game.
local function baseline()
	local o = build.calcsTab.mainOutput
	return {
		level = build.characterLevel, Life = o.Life, EnergyShield = o.EnergyShield, Mana = o.Mana,
		Spirit = o.Spirit, FireResist = o.FireResist, ColdResist = o.ColdResist,
		LightningResist = o.LightningResist, ChaosResist = o.ChaosResist,
		DPS = (o.FullDPS and o.FullDPS > 0) and o.FullDPS or o.CombinedDPS,
		mainSkill = groupName(build.skillsTab.socketGroupList[build.mainSocketGroup] or {}),
		skills = skillNames(),
	}
end

-- Compare one item (raw text as copied in game) against the loaded build.

-- The item's own numbers, as its in-game tooltip shows them: the property block at the
-- top (damage, speed, crit, defences) and every mod line. Used to compare item lines
-- side by side, so the card shows real stats as well as the build totals.
local DMG_TYPES = { "Physical", "Fire", "Cold", "Lightning", "Chaos" }
local function describe(item)
	if not item then return nil end
	local props = {}
	local w = item.weaponData and item.weaponData[1]
	if w then
		for _, t in ipairs(DMG_TYPES) do
			if w[t .. "Min"] then
				table.insert(props, { key = t .. " Damage", lo = w[t .. "Min"], hi = w[t .. "Max"] })
			end
		end
		if w.AttackRate then table.insert(props, { key = "Attacks per Second", v = w.AttackRate }) end
		if w.CritChance then table.insert(props, { key = "Critical Hit Chance", v = w.CritChance, pct = true }) end
	end
	local a = item.armourData
	if a then
		for _, k in ipairs({ "Armour", "Evasion", "EnergyShield", "BlockChance" }) do
			if (a[k] or 0) > 0 then
				local name = ({ EnergyShield = "Energy Shield", BlockChance = "Block Chance" })[k] or k
				table.insert(props, { key = name, v = a[k], pct = (k == "BlockChance") })
			end
		end
	end
	local mods, unsupported = {}, {}
	for _, list in ipairs({ item.enchantModLines, item.runeModLines, item.implicitModLines, item.explicitModLines }) do
		for _, ml in ipairs(list or {}) do
			if ml.line and ml.line ~= "" then
				table.insert(mods, ml.line)
				-- Path of Building shows these lines in red: it can't calculate them yet.
				if ml.extra then table.insert(unsupported, ml.line) end
			end
		end
	end
	return { name = item.name, props = props, mods = mods, unsupported = unsupported }
end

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
		table.insert(results, { slot = slotName, replaces = equipped and equipped.name or "(empty)", after = pick(out),
			equipped = describe(equipped) })
	end
	return {
		ok = true,
		item = { name = item.name, base = item.baseName, rarity = item.rarity, type = item.base.type },
		lines = describe(item),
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
	emit({ ready = true, loadSeconds = tLoad, baseline = baseline() })
	for line in io.stdin:lines() do
		local req = dkjson.decode(line)
		if type(req) ~= "table" then
			emit({ ok = false, error = "bad request" })
		else
			local ok, res = pcall(function()
				if req.build and req.build ~= "" then loadBuild(req.build) end
				if req.snapshot then return { ok = true, memory = snapshot() } end
				if req.saveTo then return { ok = true, saved = saveTo(req.saveTo) } end
				local filled
				if req.memory then filled = fillGaps(req.memory) end
				local mainSet
				if req.mainSkill and req.mainSkill ~= "" then mainSet = setMain(req.mainSkill) end
				if req.progress then applyProgress(req.progress) end
				if req.mainSkill and not req.item and not filled then
					return { ok = true, mainSet = mainSet, baseline = baseline() }
				end
				if filled and not req.item then
					return { ok = true, filled = filled, baseline = baseline() }
				end
				if req.item then return compare(req.item, req.slot) end
				return { ok = true, reloaded = true, loadSeconds = tLoad, baseline = baseline() }
			end)
			emit(ok and res or { ok = false, error = tostring(res) })
		end
	end
	return
end

loadBuild(args[1])
if args[4] and args[4] ~= "" then applyProgress({ act = tonumber(args[4]) }) end
emit(compare(readFile(args[2]), args[3]))
