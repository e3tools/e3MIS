from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.http import Http404
from django.urls import reverse
from django.views.generic import TemplateView

from datahub import deletion, scope
from datahub.filters import read
from datahub.tables import get_table, linked

PAGE_SIZE = 50


class TableView(LoginRequiredMixin, scope.CanManageDataMixin, TemplateView):
    """One table: observations in rows, variables in columns, a page at a time."""

    template_name = "datahub/table.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        table = get_table(self.kwargs["slug"])
        if table is None:
            raise Http404()
        user, filters = self.request.user, read(self.request)
        page = Paginator(table.queryset(user, **filters), PAGE_SIZE).get_page(self.request.GET.get("page"))
        objects = list(page.object_list)
        rows = table.rows(objects)
        for row, obj in zip(rows, objects):
            row["pk"] = obj.pk
            row["cells"][0] = linked(row["cells"][0], row["url"])
        query = self.request.GET.copy()
        query.pop("page", None)
        context.update(
            title=table.title,
            table=table,
            columns=table.columns(),
            rows=rows,
            page=page,
            filters=filters,
            unit_steps=scope.unit_cascade(user, filters["unit_id"]),
            query=query.urlencode(),
            can_delete=deletion.deletable(table) and deletion.can_delete(user),
            api_url=self.request.build_absolute_uri(reverse("api_data_table_csv", kwargs={"slug": table.slug})),
        )
        return context
