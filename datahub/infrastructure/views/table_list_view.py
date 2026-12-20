from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.translation import gettext as _
from django.views.generic import TemplateView

from datahub import scope
from datahub.tables import all_tables


class TableListView(LoginRequiredMixin, scope.CanManageDataMixin, TemplateView):
    """The data tables: one per form, then check-ins, validations, positions and corrections."""

    template_name = "datahub/tables.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        tables = [
            {"table": table, "count": table.queryset(user).count()}
            for table in all_tables()
        ]
        context.update(
            title=_("Data"),
            groups=[
                (_("Forms"), [t for t in tables if t["table"].group == "forms"]),
                (_("Field monitoring"), [t for t in tables if t["table"].group == "monitoring"]),
                (_("Data cleaning"), [t for t in tables if t["table"].group == "audit"]),
            ],
            limited=scope.scope_unit_ids(user) is not None,
        )
        return context
