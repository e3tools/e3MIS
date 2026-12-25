"""The filters shared by a table page and its download: date range and administrative unit."""
from datetime import date


def _day(raw):
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def read(request):
    unit = request.GET.get("unit") or ""
    return {
        "date_from": _day(request.GET.get("date_from")),
        "date_to": _day(request.GET.get("date_to")),
        "unit_id": int(unit) if unit.isdigit() else None,
    }
