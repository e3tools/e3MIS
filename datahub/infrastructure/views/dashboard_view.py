from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.translation import gettext as _
from django.views.generic import TemplateView

from datahub import scope, stats
from datahub.filters import read


class DashboardView(LoginRequiredMixin, scope.CanManageDataMixin, TemplateView):
    """Key figures of the programme, limited to the user's administrative units."""

    template_name = "datahub/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        unit_id = read(self.request)["unit_id"]
        ids = scope.narrowed(user, unit_id)
        context.update(
            title=_("Dashboard"),
            unit_steps=scope.unit_cascade(user, unit_id),
            unit_id=unit_id,
            limited=scope.scope_unit_ids(user) is not None,
            subprojects=stats.subprojects(ids),
            forms_received=stats.forms_received(ids),
            check_ins=stats.check_ins(ids),
            awaiting=stats.awaiting_validation(ids),
            agents=stats.agents(ids),
            sites=stats.sites(ids),
        )
        return context
