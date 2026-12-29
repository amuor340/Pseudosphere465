from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    EducationFamiliesView,
    EducationSystemsView,
    LocationsView,
    MySchoolView,
    MySubscriptionView,
    PlatformDashboardView,
    PlatformEarningsView,
    PlatformPendingSubscriptionPaymentsView,
    PlatformRecordManualSubscriptionPaymentView,
    PlatformSubscriptionPricingView,
    SchoolPaymentConfigView,
    SchoolRegistrationView,
    SchoolViewSet,
    StarterSubjectsView,
    SubscriptionCallbackView,
    SubscriptionPayView,
    SubscriptionRecordPaymentView,
)

router = DefaultRouter()
router.register("", SchoolViewSet, basename="school")

urlpatterns = [
    # School registration and information
    path(
        "register/",
        SchoolRegistrationView.as_view(),
        name="school-register",
    ),
    path(
        "locations/",
        LocationsView.as_view(),
        name="school-locations",
    ),
    path(
        "my-school/",
        MySchoolView.as_view(),
        name="my-school",
    ),

    # School fee collection settings
    path(
        "my-school/payment-config/",
        SchoolPaymentConfigView.as_view(),
        name="school-payment-config",
    ),

    # School subscription
    path(
        "my-subscription/",
        MySubscriptionView.as_view(),
        name="my-subscription",
    ),
    path(
        "subscription/pay/",
        SubscriptionPayView.as_view(),
        name="subscription-pay",
    ),
    path(
        "subscription/callback/",
        SubscriptionCallbackView.as_view(),
        name="subscription-callback",
    ),

    # System Admin: manual payment verification
    path(
        "<uuid:pk>/record-payment/",
        SubscriptionRecordPaymentView.as_view(),
        name="subscription-record-payment",
    ),

    # System Admin: custom subscription pricing
    path(
        "platform/subscription-pricing/",
        PlatformSubscriptionPricingView.as_view(),
        name="platform-subscription-pricing",
    ),
    path(
        "platform/subscription-pricing/<uuid:pk>/",
        PlatformSubscriptionPricingView.as_view(),
        name="platform-school-subscription-pricing",
    ),

    # System Admin: Pseudosphere subscription earnings
    path(
        "platform/earnings/",
        PlatformEarningsView.as_view(),
        name="platform-earnings",
    ),

    # System Admin: pending South Sudan subscription payments
    path(
        "platform/pending-subscription-payments/",
        PlatformPendingSubscriptionPaymentsView.as_view(),
        name="platform-pending-subscription-payments",
    ),

    # System Admin: directly record South Sudan subscription payment
    path(
        "platform/schools/<uuid:pk>/record-manual-payment/",
        PlatformRecordManualSubscriptionPaymentView.as_view(),
        name="platform-record-manual-subscription-payment",
    ),

    # Education configuration
    path(
        "education-systems/",
        EducationSystemsView.as_view(),
        name="education-systems",
    ),
    path(
        "education-families/",
        EducationFamiliesView.as_view(),
        name="education-families",
    ),
    path(
        "starter-subjects/",
        StarterSubjectsView.as_view(),
        name="starter-subjects",
    ),

    # Platform dashboard
    path(
        "platform-dashboard/",
        PlatformDashboardView.as_view(),
        name="platform-dashboard",
    ),

    # School management router
    path("", include(router.urls)),
]
