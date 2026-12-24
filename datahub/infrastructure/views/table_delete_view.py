from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View

from datahub import deletion, scope
from datahub.filters import read
from datahub.tables import get_table


class TableDeleteView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Delete rows of a data table: the ticked rows, or every row the filters keep.

    Two steps, both POST: the first shows what would go (rows, and what goes with them); the second,
    with a reason, deletes and writes the trace (``datahub.deletion``). Typing the number of rows is
    asked when deleting everything the filters keep, so a slip cannot empty a table.
    """

    def test_func(self):
        return deletion.can_delete(self.request.user)

    def get(self, request, slug):
        return redirect(reverse("datahub:table", kwargs={"slug": slug}))

    def post(self, request, slug):
        table = get_table(slug)
        if table is None or not deletion.deletable(table):
            raise Http404()
        filters = read(request)
        back = reverse("datahub:table", kwargs={"slug": slug})
        if request.GET:
            back += "?" + request.GET.urlencode()
        everything = request.POST.get("which") == "all"
        # Always from the user's own scope and the page's filters: ids from the form only narrow.
        queryset = table.queryset(request.user, **filters)
        ids = [i for i in request.POST.getlist("ids") if i]
        if not everything:
            if not ids:
                messages.warning(request, _("Tick the rows to delete first."))
                return redirect(back)
            try:
                queryset = queryset.filter(pk__in=ids)
            except (ValueError, TypeError):
                raise Http404()
        plan = deletion.plan(table, queryset)
        if plan.count == 0:
            if plan.skipped:
                messages.warning(request, _("Nothing to delete: a check-in in progress protects these rows."))
            else:
                messages.warning(request, _("Nothing to delete."))
            return redirect(back)

        errors = []
        reason = (request.POST.get("reason") or "").strip()
        if request.POST.get("confirmed"):
            if not reason:
                errors.append(_("Give the reason for this deletion."))
            if everything and (request.POST.get("typed_count") or "").strip() != str(plan.count):
                errors.append(_("Type the number of rows to delete to confirm."))
            if (request.POST.get("expected") or "") != str(plan.count):
                errors.append(_("The rows changed since this page was shown. Check the numbers again."))
            if not errors:
                deletion.execute(plan, request.user, reason, filters if everything else {})
                messages.success(
                    request,
                    ngettext(
                        "%(n)d row deleted. A copy is kept in the table \"Deletions\".",
                        "%(n)d rows deleted. A copy is kept in the table \"Deletions\".",
                        plan.count,
                    ) % {"n": plan.count},
                )
                return redirect(back)

        return render(request, "datahub/table_delete.html", {
            "title": _("Delete rows"),
            "table": table,
            "plan": plan,
            "everything": everything,
            "ids": plan.row_ids if not everything else [],
            "filters": filters,
            "has_filters": any(filters.values()),
            "unit_steps": scope.unit_cascade(request.user, filters["unit_id"]) if filters["unit_id"] else [],
            "reason": reason,
            "errors": errors,
            "back": back,
            "query": request.GET.urlencode(),
        })
