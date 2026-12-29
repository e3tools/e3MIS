from django.contrib import admin

from .models import AdministrativeLevel, AdministrativeUnit

admin.site.register(AdministrativeLevel)


@admin.register(AdministrativeUnit)
class AdministrativeUnitAdmin(admin.ModelAdmin):
    """The tree holds thousands of units: units are searched, never listed whole in a select."""

    list_display = ('name', 'level', 'parent', 'zone')
    list_filter = ('level',)
    list_select_related = ('level', 'parent__level')
    search_fields = ('name', 'hierarchy_name')
    ordering = ('name', 'pk')
    autocomplete_fields = ('parent',)

    def get_queryset(self, request):
        # A unit's label shows its level.
        return super().get_queryset(request).select_related('level')
