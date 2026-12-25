"""
Procurement URLs — SakinaFinance
"""
from django.urls import path
from . import views

urlpatterns = [
    path('', views.procurement_view, name='purchases'),
    path('api/data/', views.api_procurement_data, name='api_procurement_data'),
    path('suppliers/create/', views.supplier_create, name='supplier_create'),
    path('orders/create/', views.purchase_order_create, name='purchase_order_create'),
    path('inventory/create/', views.inventory_item_create, name='inventory_item_create'),
    path('suppliers/', views.supplier_list, name='supplier_list'),
    path('orders/<uuid:pk>/', views.po_detail, name='po_detail'),
    
    # Inventory
    path('inventory/', views.inventory_view, name='inventory'),
    path('api/inventory/', views.api_inventory_data, name='api_inventory_data'),
    
    # API endpoints for interactive forms
    path('api/po/create/', views.api_po_create, name='api_po_create'),
    path('api/orders/<uuid:pk>/delete/', views.api_purchase_order_delete, name='api_purchase_order_delete'),
    path('api/orders/<uuid:pk>/cancel/', views.api_purchase_order_cancel, name='api_purchase_order_cancel'),
    path('api/inventory/items/create/', views.api_inventory_item_create, name='api_inventory_item_create'),
    path('api/inventory/items/<uuid:item_id>/delete/', views.api_inventory_item_delete, name='api_inventory_item_delete'),
    path('api/inventory/stock-movements/', views.api_stock_transaction_create, name='api_stock_transaction_create'),
    path('api/inventory/ocr/<uuid:document_id>/apply/', views.api_ocr_inventory_apply, name='api_ocr_inventory_apply'),
]
