import openpyxl
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views import View

from datahub import deletion, scope
from datahub.models import DeletionLog


class DeletionCopyView(LoginRequiredMixin, UserPassesTestMixin, View):
    """The copy of the rows of one deletion, as an Excel file: one sheet per table."""

    def test_func(self):
        user = self.request.user
        return deletion.can_delete(user) and scope.scope_unit_ids(user) is None

    def get(self, request, pk):
        log = get_object_or_404(DeletionLog, pk=pk)
        workbook = openpyxl.Workbook(write_only=True)
        used = set()
        for block in log.copy or [{"title": log.table_title, "columns": [], "rows": []}]:
            name = "".join(c for c in block["title"] if c not in '[]:*?/\\')[:28] or "Rows"
            base, n = name, 2
            while name in used:
                name, n = f"{base} {n}", n + 1
            used.add(name)
            sheet = workbook.create_sheet(title=name)
            sheet.append(block["columns"])
            for row in block["rows"]:
                sheet.append(row)
        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = f'attachment; filename="deletion-{log.pk}.xlsx"'
        workbook.save(response)
        return response
