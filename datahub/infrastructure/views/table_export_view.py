from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.utils.text import slugify
from django.views import View

from datahub import scope
from datahub.filters import read
from datahub.tables import get_table
from utils.submission_export import export_response

VALID_FORMATS = ("csv", "xlsx")
CHUNK = 500


class TableExportView(LoginRequiredMixin, scope.CanManageDataMixin, View):
    """Download a table as CSV or Excel: the columns of the page, every row the filters keep."""

    def get(self, request, slug, fmt):
        table = get_table(slug)
        if table is None or fmt not in VALID_FORMATS:
            raise Http404()
        queryset = table.queryset(request.user, **read(request))
        # By primary keys, a chunk at a time: prefetches stay cheap and memory bounded.
        pks = list(queryset.values_list("pk", flat=True))
        data = []
        for start in range(0, len(pks), CHUNK):
            chunk = pks[start:start + CHUNK]
            objects = {obj.pk: obj for obj in table.base().filter(pk__in=chunk)}
            for row in table.rows([objects[pk] for pk in chunk if pk in objects], as_text=True):
                data.append([str(cell) if cell is not None else "" for cell in row["cells"]])
        header = [str(label) for label in table.columns()]
        filename = slugify(table.title) or table.slug
        return export_response(fmt, filename, header, data, sheet_title=str(table.title))
