from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse
from django.views import View

from datahub import scope


class UnitChildrenView(LoginRequiredMixin, scope.CanManageDataMixin, View):
    """The next list of the administrative-unit cascade: the units under one unit, in the user's scope."""

    def get(self, request, pk):
        units = list(scope.unit_children(request.user, pk))
        return JsonResponse({
            "label": " / ".join(sorted({unit.level.name for unit in units})),
            "units": [{"id": unit.pk, "name": unit.name} for unit in units],
        })
