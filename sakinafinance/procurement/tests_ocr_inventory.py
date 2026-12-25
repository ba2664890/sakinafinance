import json
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from sakinafinance.accounts.models import Company, User
from sakinafinance.ai_engine.models import DocumentOCR
from .models import (
    GoodsReceipt,
    InventoryItem,
    PurchaseOrder,
    StockTransaction,
    Supplier,
)


class OCRInventoryConfirmationTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="OCR Inventory Company")
        self.user = User.objects.create_user(
            email="ocr-inventory@example.test",
            password="testpass123",
            first_name="OCR",
            last_name="Inventory",
            company=self.company,
        )
        self.client.force_login(self.user)
        self.item = InventoryItem.objects.create(
            company=self.company,
            name="Article test",
            sku="OCR-ITEM-001",
            current_stock=4,
            unit_cost=Decimal("12.50"),
        )
        self.document = self._document(DocumentOCR.DocumentType.DELIVERY_NOTE)

    def _document(self, document_type):
        return DocumentOCR.objects.create(
            company=self.company,
            document_type=document_type,
            file="ocr/documents/document.pdf",
            filename="document.pdf",
            uploaded_by=self.user,
            raw_text="Document logistique",
            extracted_data={
                "inventory": [
                    {
                        "sku": self.item.sku,
                        "description": self.item.name,
                        "quantity": "3",
                        "unit_price": "12.50",
                    }
                ]
            },
            status=DocumentOCR.Status.EXTRACTED,
        )

    def _apply(self, document, quantity):
        return self.client.post(
            reverse("api_ocr_inventory_apply", args=[document.id]),
            data=json.dumps({
                "items": [{
                    "item_id": str(self.item.id),
                    "description": self.item.name,
                    "quantity": str(quantity),
                    "unit_cost": "12.50",
                }]
            }),
            content_type="application/json",
        )

    def test_delivery_note_adds_stock_once_and_validates_ocr_document(self):
        response = self._apply(self.document, "3")

        self.assertEqual(response.status_code, 200, response.content)
        self.item.refresh_from_db()
        self.document.refresh_from_db()
        self.assertEqual(self.item.current_stock, Decimal("7"))
        self.assertEqual(
            StockTransaction.objects.get(item=self.item).transaction_type,
            StockTransaction.TransactionType.IN,
        )
        self.assertEqual(self.document.status, DocumentOCR.Status.VALIDATED)
        self.assertEqual(self._apply(self.document, "3").status_code, 409)
        self.assertEqual(StockTransaction.objects.count(), 1)

    def test_stock_count_sets_the_stock_to_the_physical_count(self):
        document = self._document(DocumentOCR.DocumentType.STOCK_COUNT)

        response = self._apply(document, "2")

        self.assertEqual(response.status_code, 200, response.content)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, Decimal("2"))
        self.assertEqual(
            StockTransaction.objects.get(item=self.item).transaction_type,
            StockTransaction.TransactionType.ADJUSTMENT,
        )

    def test_purchase_order_does_not_change_stock(self):
        document = self._document(DocumentOCR.DocumentType.PURCHASE_ORDER)

        response = self._apply(document, "3")

        self.assertEqual(response.status_code, 200, response.content)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, Decimal("4"))
        self.assertFalse(StockTransaction.objects.exists())

    def test_rejects_an_item_from_another_company_without_movement(self):
        other_company = Company.objects.create(name="Other OCR Inventory Company")
        other_item = InventoryItem.objects.create(
            company=other_company,
            name="Article privé",
            sku="OCR-ITEM-002",
        )
        response = self.client.post(
            reverse("api_ocr_inventory_apply", args=[self.document.id]),
            data=json.dumps({
                "items": [{
                    "item_id": str(other_item.id),
                    "quantity": "3",
                    "unit_cost": "12.50",
                }]
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(StockTransaction.objects.exists())

    def test_item_creation_accepts_prefilled_ocr_fields(self):
        response = self.client.post(
            reverse("api_inventory_item_create"),
            {
                "name": "Huile végétale",
                "sku": "OCR-HUILE-001",
                "item_type": InventoryItem.ItemType.RAW_MATERIAL,
                "unit": "liter",
                "unit_cost": "8.75",
                "min_stock_level": "5",
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        item = InventoryItem.objects.get(sku="OCR-HUILE-001")
        self.assertEqual(item.name, "Huile végétale")
        self.assertEqual(item.item_type, InventoryItem.ItemType.RAW_MATERIAL)
        self.assertEqual(item.unit_cost, Decimal("8.75"))


class ProcurementActionsTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Procurement Actions Company")
        self.user = User.objects.create_user(
            email="procurement-actions@example.test",
            password="testpass123",
            company=self.company,
        )
        self.client.force_login(self.user)
        self.supplier = Supplier.objects.create(
            company=self.company,
            name="Supplier Actions Test",
        )

    def _order(self, status, reference="PO-ACTION-001"):
        return PurchaseOrder.objects.create(
            company=self.company,
            supplier=self.supplier,
            reference=reference,
            status=status,
            created_by=self.user,
        )

    def test_draft_purchase_order_can_be_deleted(self):
        order = self._order(PurchaseOrder.Status.DRAFT)

        response = self.client.post(
            reverse("api_purchase_order_delete", args=[order.id])
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(PurchaseOrder.objects.filter(id=order.id).exists())

    def test_engaged_purchase_order_can_be_cancelled(self):
        order = self._order(PurchaseOrder.Status.SENT)

        response = self.client.post(
            reverse("api_purchase_order_cancel", args=[order.id])
        )

        self.assertEqual(response.status_code, 200, response.content)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.CANCELLED)

    def test_purchase_order_with_receipt_cannot_be_cancelled(self):
        order = self._order(PurchaseOrder.Status.SENT)
        GoodsReceipt.objects.create(
            purchase_order=order,
            reference="GR-ACTION-001",
            received_by=self.user,
        )

        response = self.client.post(
            reverse("api_purchase_order_cancel", args=[order.id])
        )

        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.SENT)

    def test_empty_inventory_item_can_be_deleted(self):
        item = InventoryItem.objects.create(
            company=self.company,
            name="Article sans mouvement",
            sku="ACTION-EMPTY-001",
        )

        response = self.client.post(
            reverse("api_inventory_item_delete", args=[item.id])
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(InventoryItem.objects.filter(id=item.id).exists())

    def test_inventory_item_with_stock_cannot_be_deleted(self):
        item = InventoryItem.objects.create(
            company=self.company,
            name="Article avec mouvement",
            sku="ACTION-MOVED-001",
        )
        StockTransaction.objects.create(
            item=item,
            transaction_type=StockTransaction.TransactionType.IN,
            quantity=Decimal("2"),
            unit_cost=Decimal("1"),
        )

        response = self.client.post(
            reverse("api_inventory_item_delete", args=[item.id])
        )

        self.assertEqual(response.status_code, 409)
        self.assertTrue(InventoryItem.objects.filter(id=item.id).exists())
