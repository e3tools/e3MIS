"""The data tables for reporting tools such as Power BI (Brice, 24 Dec 2026).

Read-only, under the MIS API (``/<lang>/api/v1/data/tables/…``), with an API token (``MIS-…``,
created in the Django admin) sent as ``Authorization: Bearer <token>``. The token belongs to a
user: the rows are that user's (``datahub.scope``), exactly as on the data pages, and the columns
are the page's (``datahub.tables``), named in the language of the URL. Same filters as the page:
``date_from``, ``date_to`` (YYYY-MM-DD), ``unit`` (administrative unit id).

The tables hold names of agents, phone identifiers and GPS positions: a public report should show
totals, not these rows.
"""
import csv

from django.http import Http404, StreamingHttpResponse
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.reverse import reverse
from rest_framework.views import APIView

from . import scope
from .filters import read
from .tables import all_tables, get_table

CHUNK = 500


class CanReadData(permissions.BasePermission):
    """The people who may open the data pages (``scope.can_manage_data``), read-only."""

    def has_permission(self, request, view):
        return request.method in permissions.SAFE_METHODS and scope.can_manage_data(request.user)


def _chunks(table, queryset):
    """Rows of ``table`` for ``queryset``, a chunk at a time (memory stays bounded)."""
    pks = list(queryset.values_list("pk", flat=True))
    for start in range(0, len(pks), CHUNK):
        chunk = pks[start:start + CHUNK]
        objects = {obj.pk: obj for obj in table.base().filter(pk__in=chunk)}
        yield table.rows([objects[pk] for pk in chunk if pk in objects], as_text=True)


def _table_or_404(slug):
    table = get_table(slug)
    if table is None:
        raise Http404()
    return table


class DataTableListView(APIView):
    """The tables the caller can read, with the address of each."""

    permission_classes = [CanReadData]
    schema = None

    def get(self, request):
        return Response([
            {
                "slug": table.slug,
                "title": str(table.title),
                "group": table.group,
                "rows": table.queryset(request.user).count(),
                "json": reverse("api_data_table", kwargs={"slug": table.slug}, request=request),
                "csv": reverse("api_data_table_csv", kwargs={"slug": table.slug}, request=request),
            }
            for table in all_tables()
        ])


class DataTableView(APIView):
    """One table as JSON: a list with one object per row, keyed by column name."""

    permission_classes = [CanReadData]
    schema = None

    def get(self, request, slug):
        table = _table_or_404(slug)
        columns = [str(label) for label in table.columns()]
        rows = []
        for chunk in _chunks(table, table.queryset(request.user, **read(request))):
            for row in chunk:
                rows.append({
                    column: (cell if isinstance(cell, (int, float, bool)) or cell is None else str(cell))
                    for column, cell in zip(columns, row["cells"])
                })
        return Response(rows)


class _Echo:
    def write(self, value):
        return value


class DataTableCsvView(APIView):
    """One table as CSV (UTF-8, first line = column names): the simplest source for Power BI."""

    permission_classes = [CanReadData]
    schema = None

    def get(self, request, slug):
        table = _table_or_404(slug)
        queryset = table.queryset(request.user, **read(request))
        writer = csv.writer(_Echo())

        def lines():
            yield "\ufeff" + writer.writerow([str(label) for label in table.columns()])
            for chunk in _chunks(table, queryset):
                for row in chunk:
                    yield writer.writerow(["" if cell is None else str(cell) for cell in row["cells"]])

        response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'inline; filename="{table.slug}.csv"'
        response["Cache-Control"] = "no-store, private"
        return response
