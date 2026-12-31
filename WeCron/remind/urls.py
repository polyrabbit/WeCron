# coding: utf-8
from django.urls import include, re_path
from django.views.generic import RedirectView
from rest_framework import routers
from remind.views import IndexView, RemindViewSet, LegacyRemindViewSet, media_proxy, qr_code_view, share_post_view

# TODO: remove the legacy miniapp API after the new miniapp is released.
legacy_router = routers.SimpleRouter()
legacy_router.register(r'', LegacyRemindViewSet, basename='remind')
v2_router = routers.SimpleRouter()
v2_router.register(r'', RemindViewSet, basename='remind-v2')

urlpatterns = [
    re_path(r'^$', IndexView.as_view(), name='remind_index'),
    re_path(r'^(?P<pk>\w{32})$', RedirectView.as_view(url='/reminds/#/%(pk)s', permanent=False)),
    re_path(r'^api/v2/', include(v2_router.urls)),
    # TODO: remove after the legacy miniapp API is removed.
    re_path(r'^api/', include(legacy_router.urls)),
    re_path(r'^api/(?P<remind_id>\w{32})/qrcode/', qr_code_view, name='qrcode_url'),
    re_path(r'^api/(?P<remind_id>\w{32})/share_post/', share_post_view, name='remind_share_post'),
    re_path(r'^media/(?P<media_id>.+)$', media_proxy, name='media_downloader'),
]
