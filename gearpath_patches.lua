-- GearPath Exile: small data corrections applied after Path of Building loads.
-- Path of Building's own files are never changed (data updates would undo that).
-- Every patch here follows GGG's own game data; remove one once Path of Building fixes it.
local patched = 0

-- 1) Skills GGG flags with the "is_area_damage" stat deal area damage, so area
--    modifiers (e.g. Concentrated Area's "30% more Area Damage") must apply.
--    PoB 1.0 data (Dec 2026) leaves baseFlags.area unset on many of them
--    (Sword Slash, Bloodied Blade, Charged Slash...).
for _, skill in pairs(data.skills) do
	for _, set in ipairs(skill.statSets or {}) do
		for _, stat in ipairs(set.stats or {}) do
			if stat == "is_area_damage" then
				set.baseFlags = set.baseFlags or {}
				if not set.baseFlags.area then
					set.baseFlags.area = true
					patched = patched + 1
				end
				break
			end
		end
	end
end

return { areaFlags = patched }
