"""Village / arrondissement / commune / département of a row, from the administrative-unit tree."""
from administrativelevels.models import AdministrativeUnit
from fieldmonitoring.core.models import ProgrammeConfig

EMPTY = {"village": "", "arrondissement": "", "commune": "", "department": ""}


class Places:
    """Loads the unit tree once (id, name, parent, level) and names the levels of any unit.

    With ``ProgrammeConfig`` levels set, each unit is named by its level; without, by its position
    (the unit, its parent = commune, its grandparent = département), as the visits code does.
    """

    def __init__(self):
        self.units = {
            pk: (name, parent_id, level_id)
            for pk, name, parent_id, level_id in AdministrativeUnit.objects.values_list(
                "id", "name", "parent_id", "level_id"
            )
        }
        config = ProgrammeConfig.get()
        self.village_level = config.village_level_id
        self.commune_level = config.commune_level_id
        self.region_level = config.region_level_id
        self._cache = {}

    def chain(self, unit_id):
        chain, seen = [], set()
        while unit_id in self.units and unit_id not in seen:
            seen.add(unit_id)
            name, parent_id, level_id = self.units[unit_id]
            chain.append((unit_id, name, level_id))
            unit_id = parent_id
        return chain

    def of(self, unit_id) -> dict:
        try:
            unit_id = int(unit_id)
        except (TypeError, ValueError):
            return EMPTY
        if unit_id not in self._cache:
            self._cache[unit_id] = self._name(self.chain(unit_id))
        return self._cache[unit_id]

    def _name(self, chain):
        if not chain:
            return EMPTY
        place = dict(EMPTY)
        if self.commune_level and self.region_level:
            commune_at, village_id = None, None
            for index, (pk, name, level_id) in enumerate(chain):
                if level_id == self.commune_level:
                    place["commune"], commune_at = name, index
                elif level_id == self.region_level:
                    place["department"] = name
                elif level_id == self.village_level:
                    place["village"], village_id = name, pk
            below = chain[:commune_at] if commune_at is not None else []
            if below and village_id is None and not self.village_level:
                village_id, place["village"] = below[0][0], below[0][1]
            # The unit just under the commune, when it is not the village (Benin: the arrondissement).
            if below and below[-1][0] != village_id:
                place["arrondissement"] = below[-1][1]
            return place
        names = [name for _pk, name, _level in chain]
        place["village"] = names[0]
        if len(names) > 1:
            place["commune"] = names[1]
        if len(names) > 2:
            place["department"] = names[2]
        return place


PLACE_COLUMNS = [
    ("village", "Village"),
    ("arrondissement", "Arrondissement"),
    ("commune", "Commune"),
    ("department", "Département"),
]
