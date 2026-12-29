from django.urls import path

from datahub.infrastructure.views.dashboard_view import DashboardView
from datahub.infrastructure.views.deletion_copy_view import DeletionCopyView
from datahub.infrastructure.views.table_delete_view import TableDeleteView
from datahub.infrastructure.views.table_export_view import TableExportView
from datahub.infrastructure.views.table_list_view import TableListView
from datahub.infrastructure.views.table_view import TableView
from datahub.infrastructure.views.unit_children_view import UnitChildrenView

app_name = "datahub"
urlpatterns = [
    path("", DashboardView.as_view(), name="dashboard"),
    path("units/<int:pk>/children/", UnitChildrenView.as_view(), name="unit_children"),
    path("tables/", TableListView.as_view(), name="table_list"),
    path("tables/<slug:slug>/", TableView.as_view(), name="table"),
    path("tables/<slug:slug>/delete/", TableDeleteView.as_view(), name="table_delete"),
    path("deletions/<int:pk>/copy/", DeletionCopyView.as_view(), name="deletion_copy"),
    path("tables/<slug:slug>/export/<str:fmt>/", TableExportView.as_view(), name="table_export"),
]
