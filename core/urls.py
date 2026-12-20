from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.about, name="about"),
    path("achievements/", views.achievements, name="achievements"),
    path("finance/", views.finance, name="finance"),
    path("news/", views.news, name="news"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", views.PasswordChange.as_view(), name="password_change"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("me/", views.my_space, name="my_space"),
    path("manage/finance/", views.finance_admin, name="finance_admin"),
    path("manage/payments/bulk/", views.bulk_payments, name="bulk_payments"),
    path("manage/finance/monthly/", views.finance_monthly, name="finance_monthly"),
    path("manage/export/<str:what>/", views.export_csv, name="export_csv"),
    path("manage/inbox/", views.inbox, name="inbox"),
    path("manage/stats/", views.stats, name="stats"),
    path("manage/members/", views.members_admin, name="members_admin"),
    path("manage/accounts/", views.accounts_admin, name="accounts_admin"),
    path("manage/schedule/", views.schedule_admin, name="schedule_admin"),
    path("manage/audit/", views.audit, name="audit"),
    path("manage/report/<int:year>/", views.annual_report, name="annual_report"),
    path("receipt/<int:pk>/", views.receipt, name="receipt"),
    path("me/statement/<int:year>/", views.my_statement, name="my_statement"),
    path("password/request/", views.password_request, name="password_request"),
    path("robots.txt", views.robots_txt, name="robots"),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    path("sitemap.xml", views.sitemap_xml, name="sitemap"),
    path("cron/reminders/<str:token>/", views.cron_reminders, name="cron_reminders"),
    path("manage/<slug:res>/", views.manage, name="manage"),
]
