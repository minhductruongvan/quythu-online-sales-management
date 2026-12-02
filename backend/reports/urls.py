from django.urls import path
from . import views

app_name = "reports"

urlpatterns = [
    # Giao diện HTML
    path("dashboard/", views.trang_tong_quan, name="dashboard"),
    path("chi-tiet/", views.trang_bao_cao_chi_tiet, name="detail"),

    # API JSON cho AJAX
    path("api/dashboard-data/", views.api_du_lieu_tong_quan, name="api_dashboard_data"),
    path("api/detail-data/", views.api_du_lieu_chi_tiet, name="api_detail_data"),

    # Xuất báo cáo
    path("export/csv/", views.xuat_bao_cao_csv, name="export_csv"),
]
