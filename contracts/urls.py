from django.urls import path
from .views import (
    StaffContractListCreateView, StaffContractDetailView, StaffContractFileView,
    StaffContractNextNumberView, StaffContractAlertsView, StaffContractDocumentView, ContractTemplateView,
)
from .settlements import SettlementListCreateView, SettlementDetailView, SettlementFileView, SettlementDueView
from .mobile_uploads import MobileStaffContractUploadView, MobileSettlementUploadView

from .doc_checks import StaffDocumentCheckView, StaffDocTitlesView

urlpatterns = [
    path('staff-doc-checks/', StaffDocumentCheckView.as_view(), name='staff_doc_checks'),
    path('staff-doc-titles/', StaffDocTitlesView.as_view(), name='staff_doc_titles'),
    path('settlements/', SettlementListCreateView.as_view(), name='settlement_list_create'),
    path('settlements/upload-by-contract-number/', MobileSettlementUploadView.as_view(), name='settlement_upload_by_contract_number'),
    path('settlements/due/', SettlementDueView.as_view(), name='settlement_due'),
    path('settlements/<int:pk>/', SettlementDetailView.as_view(), name='settlement_detail'),
    path('settlements/<int:pk>/file/', SettlementFileView.as_view(), name='settlement_file'),
    path('staff-contracts/', StaffContractListCreateView.as_view(), name='staff_contract_list_create'),
    path('staff-contracts/upload-by-number/', MobileStaffContractUploadView.as_view(), name='staff_contract_upload_by_number'),
    path('staff-contracts/next-number/', StaffContractNextNumberView.as_view(), name='staff_contract_next_number'),
    path('staff-contracts/alerts/', StaffContractAlertsView.as_view(), name='staff_contract_alerts'),
    path('staff-contracts/<int:pk>/', StaffContractDetailView.as_view(), name='staff_contract_detail'),
    path('staff-contracts/<int:pk>/file/<str:which>/', StaffContractFileView.as_view(), name='staff_contract_file'),
    path('staff-contracts/<int:pk>/documents/', StaffContractDocumentView.as_view(), name='staff_contract_documents'),
    path('staff-contracts/<int:pk>/documents/<int:doc_id>/', StaffContractDocumentView.as_view(), name='staff_contract_document'),
    path('staff-contract-templates/<str:kind>/', ContractTemplateView.as_view(), name='staff_contract_template'),
]
