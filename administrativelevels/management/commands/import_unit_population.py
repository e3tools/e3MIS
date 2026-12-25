"""Import the male / female population of administrative units from a spreadsheet (.xlsx or .csv).

COSO F2 2.3.7/2.3.8 (beneficiaries, men and women) use the village's population. Columns are found
by header name; units are matched by name (villages first, when a name is also used higher up), by
their level with ``--level``, and by their parent's name with ``--parent-column`` (several villages
share a name). An empty cell leaves that value unchanged. Nothing is written with ``--dry-run``;
unmatched, ambiguous and invalid rows are always listed.

    manage.py import_unit_population population.xlsx --unit-column Village \\
        --male-column Hommes --female-column Femmes --parent-column Arrondissement --level Village
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from administrativelevels.management.commands.import_village_zones import _norm, read_rows
from administrativelevels.models import AdministrativeUnit


def count_of(value) -> int | None | str:
    """A cell as a population: int, None when empty, or "bad" when it is not a whole number ≥ 0."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().replace(" ", "").replace(" ", "").replace("\xa0", "")
    try:
        number = float(text.replace(",", ".")) if not text.isdigit() else int(text)
    except ValueError:
        return "bad"
    if number < 0 or number != int(number):
        return "bad"
    return int(number)


class Command(BaseCommand):
    help = "Set the male / female population of administrative units from a spreadsheet."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--unit-column", default="Village")
        parser.add_argument("--male-column", default="Hommes")
        parser.add_argument("--female-column", default="Femmes")
        parser.add_argument("--parent-column", help="Column with the parent unit's name, to tell units apart.")
        parser.add_argument("--level", help="Only match units of this level (e.g. Village).")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        path = Path(options["path"])
        if not path.exists():
            raise CommandError(f"No file at {path}")
        rows = read_rows(path)
        unit_col, male_col, female_col = options["unit_column"], options["male_column"], options["female_column"]
        parent_col = options["parent_column"]
        if rows:
            missing = [c for c in (unit_col, male_col, female_col, parent_col) if c and c not in rows[0]]
            if missing:
                raise CommandError(
                    f"Columns found: {', '.join(rows[0])}. Missing: {', '.join(missing)}. "
                    "Use --unit-column / --male-column / --female-column / --parent-column."
                )

        units = AdministrativeUnit.objects.select_related("parent", "level")
        if options["level"]:
            units = units.filter(level__name__iexact=options["level"])
            if not units.exists():
                raise CommandError(f"No unit of level {options['level']!r}.")
        by_name: dict[str, list[AdministrativeUnit]] = {}
        for unit in units:
            by_name.setdefault(_norm(unit.name), []).append(unit)

        updates: dict[int, dict] = {}
        unmatched, ambiguous, invalid = [], [], []
        for number, row in enumerate(rows, start=2):
            name = row.get(unit_col)
            male, female = count_of(row.get(male_col)), count_of(row.get(female_col))
            if "bad" in (male, female):
                invalid.append(f"line {number}: {name!r} ({row.get(male_col)!r}, {row.get(female_col)!r})")
                continue
            candidates = by_name.get(_norm(name), [])
            candidates = [u for u in candidates if not u.children.exists()] or candidates
            if parent_col and len(candidates) > 1:
                parent = _norm(row.get(parent_col))
                candidates = [u for u in candidates if u.parent and _norm(u.parent.name) == parent]
            if not candidates:
                unmatched.append(f"line {number}: {name!r}")
            elif len(candidates) > 1:
                ambiguous.append(f"line {number}: {name!r} ({len(candidates)} units)")
            else:
                values = {k: v for k, v in (("population_male", male), ("population_female", female)) if v is not None}
                if values:
                    updates.setdefault(candidates[0].pk, {}).update(values)

        changed = 0
        with transaction.atomic():
            for pk, values in updates.items():
                changed += AdministrativeUnit.objects.filter(pk=pk).exclude(**values).update(**values)
            if options["dry_run"]:
                transaction.set_rollback(True)

        prefix = "[dry run] " if options["dry_run"] else ""
        self.stdout.write(f"{prefix}{len(updates)} units matched, {changed} changed.")
        for title, items in (("Not found", unmatched), ("Ambiguous", ambiguous), ("Not a whole number", invalid)):
            if items:
                self.stdout.write(f"{title} ({len(items)}):")
                for item in items[:50]:
                    self.stdout.write(f"  {item}")
                if len(items) > 50:
                    self.stdout.write(f"  … and {len(items) - 50} more")
