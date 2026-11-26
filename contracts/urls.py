from django.urls import path
from .views import (
    StaffContractListCreateView, StaffContractDetailView, StaffContractFileView,
    StaffContractNextNumberView, StaffContractAlertsView, StaffContractDocumentView, ContractTemplateView,
)

urlpatterns = [
    path('staff-contracts/', StaffContractListCreateView.as_view(), name='staff_contract_list_create'),
    path('staff-contracts/next-number/', StaffContractNextNumberView.as_view(), name='staff_contract_next_number'),
    path('staff-contracts/alerts/', StaffContractAlertsView.as_view(), name='staff_contract_alerts'),
    path('staff-contracts/<int:pk>/', StaffContractDetailView.as_view(), name='staff_contract_detail'),
    path('staff-contracts/<int:pk>/file/<str:which>/', StaffContractFileView.as_view(), name='staff_contract_file'),
    path('staff-contracts/<int:pk>/documents/', StaffContractDocumentView.as_view(), name='staff_contract_documents'),
    path('staff-contracts/<int:pk>/documents/<int:doc_id>/', StaffContractDocumentView.as_view(), name='staff_contract_document'),
    path('staff-contract-templates/<str:kind>/', ContractTemplateView.as_view(), name='staff_contract_template'),
]
