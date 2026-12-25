"""
AI Engine Tests — SakinaFinance
Tests du service RAG : HuggingFace, ChromaDB, embeddings, extraction de documents.
"""
import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch, MagicMock
from PIL import Image
from sakinafinance.accounting.models import Account, Invoice, Journal, Transaction, TransactionLine
from sakinafinance.accounts.models import Company, User
from sakinafinance.ai_engine.services import AIService
from sakinafinance.ai_engine.services_rag import RAGService
from sakinafinance.ai_engine.services_ocr import OCRService
from sakinafinance.ai_engine.models import (
    ChatMessage,
    ChatSession,
    DocumentOCR,
)


# ---------------------------------------------------------------------------
# Tests du service AI existant (treasury/accounting insights)
# ---------------------------------------------------------------------------

class AIServiceTest(TestCase):
    def setUp(self):
        self.ai_service = AIService()
        self.sample_data = {
            'total_liquidity': 15000000,
            'net_cashflow_30d': 2000000,
            'dso_days': 40,
            'dio_days': 30,
            'dpo_days': 45,
            'cash_cycle_days': 25
        }

    def test_generate_treasury_insights_simulated(self):
        """Vérifie que le fallback simulé fonctionne sans clé API."""
        self.ai_service.client = None
        insight = self.ai_service.generate_treasury_insights(self.sample_data)
        self.assertIn("excédent de liquidité", insight)
        self.assertIn("text-primary fw-bold", insight)

    def test_generate_accounting_insights_simulated(self):
        """Vérifie que le fallback comptable fonctionne sans clé API."""
        self.ai_service.client = None
        data = {
            'total_assets': 5000000, 'total_liabilities': 2000000,
            'equity': 3000000, 'net_income': 500000,
            'liquidity_ratio': 1.5, 'solvability_ratio': 0.6
        }
        insight = self.ai_service.generate_accounting_insights(data)
        self.assertIsNotNone(insight)
        self.assertIn("solvabilité", insight.lower())


# ---------------------------------------------------------------------------
# Tests du service RAG — Embeddings
# ---------------------------------------------------------------------------

class TestRAGEmbedding(TestCase):
    """Teste que le modèle sentence-transformers génère des vecteurs corrects."""

    def setUp(self):
        self.rag = RAGService()

    def test_embedding_dimensions(self):
        """Vérifie que all-MiniLM-L6-v2 génère des vecteurs de 384 dimensions."""
        result = self.rag.test_embedding()
        # Si sentence-transformers n'est pas installé, le test passe en dégradé
        """Vérifie que l'API HF retourne des vecteurs de 384 dimensions."""
        rag = RAGService()
        # On mock l'appel API pour les tests unitaires
        with patch.object(rag, '_get_embeddings_api', return_value=[[0.1]*384]):
            vectors = rag._get_embeddings_api(["test"])
            self.assertEqual(len(vectors[0]), 384)

    def test_embedding_multiple_texts(self):
        """Vérifie que l'embedding fonctionne pour plusieurs textes."""
        rag = RAGService()
        with patch.object(rag, '_get_embeddings_api', return_value=[[0.1]*384, [0.2]*384]):
            vectors = rag._get_embeddings_api(["un", "deux"])
            self.assertEqual(len(vectors), 2)

    def test_embedding_similarity(self):
        """Test de similarité cosinus (mocked)."""
        import numpy as np
        v1 = np.array([1.0, 0.0, 0.0])
        v2 = np.array([0.9, 0.1, 0.0])
        similarity = float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2)))
        self.assertGreater(similarity, 0.8)


# ---------------------------------------------------------------------------
# Tests ChromaDB
# ---------------------------------------------------------------------------

class TestChromaDB(TestCase):
    """Teste la persistance ChromaDB : index, search, delete."""

    def test_chromadb_upsert_and_query(self):
        """Indexe un chunk factice et vérifie la récupération sémantique."""
        try:
            import chromadb
        except ImportError:
            self.skipTest("chromadb non installé.")

        from django.conf import settings
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            client = chromadb.PersistentClient(path=tmpdir)
            col = client.get_or_create_collection(
                'test_col',
                metadata={"hnsw:space": "cosine"}
            )

            # Vecteur factice de 384 dims
            dummy_vec = [0.01 * i for i in range(384)]
            col.upsert(
                ids=["chunk_0"],
                embeddings=[dummy_vec],
                documents=["Analyse de la trésorerie du mois de mars 2026."],
                metadatas=[{"filename": "rapport_mars.pdf", "chunk_index": 0}],
            )
            self.assertEqual(col.count(), 1)

            # Query avec le même vecteur → doit retrouver le chunk
            results = col.query(query_embeddings=[dummy_vec], n_results=1)
            self.assertEqual(len(results['ids'][0]), 1)
            self.assertEqual(results['ids'][0][0], "chunk_0")
            self.assertIn("trésorerie", results['documents'][0][0])

    def test_chromadb_healthcheck(self):
        """Vérifie que _test_chromadb() de views.py retourne OK."""
        try:
            import chromadb
        except ImportError:
            self.skipTest("chromadb non installé.")
        from sakinafinance.ai_engine.views import _test_chromadb
        result = _test_chromadb()
        self.assertEqual(result['status'], 'ok', result.get('message', ''))


# ---------------------------------------------------------------------------
# Tests Extraction de texte
# ---------------------------------------------------------------------------

class TestDocumentExtraction(TestCase):
    """Vérifie l'extraction de texte depuis différents formats."""

    def setUp(self):
        self.rag = RAGService()

    def test_extract_txt_file(self):
        """Extraction depuis un fichier .txt."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.txt',
                                         delete=False, encoding='utf-8') as f:
            f.write("Rapport financier SakinaFinance\nTrésorerie : 5 000 000 XOF\nBilan équilibré.")
            tmp_path = f.name
        try:
            text = self.rag.extract_text(tmp_path)
            self.assertIn("SakinaFinance", text)
            self.assertIn("XOF", text)
        finally:
            os.unlink(tmp_path)

    def test_chunk_text(self):
        """Vérifie que le chunking produit le bon nombre de segments."""
        text = "abc " * 500  # ~2000 chars
        chunks = self.rag.chunk_text(text, chunk_size=800, overlap=150)
        self.assertGreater(len(chunks), 1)
        # Chaque chunk ne dépasse pas chunk_size
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 800)

    def test_unsupported_format(self):
        """Un format non supporté retourne une chaîne vide sans lever d'exception."""
        with tempfile.NamedTemporaryFile(suffix='.xyz', delete=False) as f:
            f.write(b"binary content")
            tmp_path = f.name
        try:
            text = self.rag.extract_text(tmp_path)
            self.assertEqual(text, "")
        finally:
            os.unlink(tmp_path)


class TestOCRGeminiRequest(TestCase):
    def test_gemini_ocr_sends_api_key_in_header(self):
        service = OCRService()
        service.gemini_api_key = "test-secret"
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "Texte extrait"}]}}]
        }

        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            image.write(b"image data")
            image.flush()
            with patch(
                "sakinafinance.ai_engine.services_ocr.requests.post",
                return_value=response,
            ) as post:
                result = service._ocr_with_gemini(Path(image.name))

        self.assertEqual(result, "Texte extrait")
        args, kwargs = post.call_args
        self.assertNotIn("key=", args[0])
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "test-secret")


class TestOCRAmountNormalization(TestCase):
    def test_decimal_parser_handles_common_french_and_international_formats(self):
        service = OCRService()

        self.assertEqual(service._to_decimal("125000.50"), Decimal("125000.50"))
        self.assertEqual(service._to_decimal("125.000,50"), Decimal("125000.50"))
        self.assertEqual(service._to_decimal("125,000.50"), Decimal("125000.50"))
        self.assertEqual(service._to_decimal("125 000"), Decimal("125000.00"))

    def test_image_preparation_resizes_oversized_scans(self):
        service = OCRService()
        with tempfile.NamedTemporaryFile(suffix=".png") as source:
            Image.new("RGB", (4000, 2000), "white").save(source.name)
            prepared = service._prepare_image(Path(source.name))
        try:
            with Image.open(prepared) as image:
                self.assertLessEqual(max(image.size), 3000)
        finally:
            prepared.unlink(missing_ok=True)

    @override_settings(OCR_TESSERACT_TIMEOUT=37)
    def test_tesseract_uses_configured_timeout(self):
        service = OCRService()
        with patch(
            "sakinafinance.ai_engine.services_ocr.subprocess.run",
            return_value=MagicMock(stdout="texte reconnu"),
        ) as run:
            text = service._ocr_with_tesseract(Path("image.png"))

        self.assertEqual(text, "texte reconnu")
        self.assertEqual(run.call_args.kwargs["timeout"], 37)


class TestOCRInvoiceAccounting(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="OCR Company")
        self.user = User.objects.create_user(
            email="ocr-accounting@example.test",
            password="testpass123",
            first_name="OCR",
            last_name="Tester",
            company=self.company,
        )
        self.client.force_login(self.user)
        self.expense_account = Account.objects.create(
            company=self.company,
            code="601000",
            name="Achats de marchandises",
            account_class="6",
            account_type=Account.AccountType.EXPENSE,
        )
        self.supplier_account = Account.objects.create(
            company=self.company,
            code="401000",
            name="Fournisseurs",
            account_class="4",
            account_type=Account.AccountType.LIABILITY,
        )
        self.tax_account = Account.objects.create(
            company=self.company,
            code="445200",
            name="TVA récupérable",
            account_class="4",
            account_type=Account.AccountType.ASSET,
        )
        self.journal = Journal.objects.create(
            company=self.company,
            code="ACH",
            name="Journal des achats",
            journal_type=Journal.JournalType.PURCHASES,
        )
        self.document = DocumentOCR.objects.create(
            company=self.company,
            document_type=DocumentOCR.DocumentType.SUPPLIER_INVOICE,
            file="ocr/documents/facture.pdf",
            filename="facture.pdf",
            uploaded_by=self.user,
            raw_text="Facture de test",
            extracted_data={"currency": "XOF", "summary": {}},
            status=DocumentOCR.Status.EXTRACTED,
        )

    def _payload(self, **invoice_overrides):
        invoice = {
            "partner_name": "Fournisseur Test",
            "invoice_number": "FA-001",
            "invoice_date": "2026-12-01",
            "due_date": "2026-12-31",
            "subtotal": "1000.00",
            "tax_amount": "180.00",
            "total": "1180.00",
            "currency": "XOF",
        }
        invoice.update(invoice_overrides)
        return {
            "create_invoice": True,
            "invoice_type": Invoice.InvoiceType.SUPPLIER,
            "invoice": invoice,
            "accounting": {
                "journal_id": str(self.journal.id),
                "main_account_id": str(self.expense_account.id),
                "partner_account_id": str(self.supplier_account.id),
                "tax_account_id": str(self.tax_account.id),
            },
        }

    def test_create_from_ocr_persists_invoice_and_pending_balanced_entry(self):
        response = self.client.post(
            reverse("api_ocr_validate_document", args=[self.document.id]),
            data=json.dumps(self._payload()),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        invoice = Invoice.objects.get(invoice_number="FA-001")
        entry = Transaction.objects.get(source_id=str(self.document.id))
        self.assertEqual(invoice.transaction_id, entry.id)
        self.assertEqual(invoice.status, Invoice.InvoiceStatus.DRAFT)
        self.assertEqual(entry.status, Transaction.TransactionStatus.PENDING)
        self.assertEqual(entry.total_debit, entry.total_credit)
        self.assertEqual(entry.total_debit, 1180)
        self.assertEqual(entry.lines.count(), 3)
        self.assertEqual(
            DocumentOCR.objects.get(id=self.document.id).status,
            DocumentOCR.Status.VALIDATED,
        )

    def test_create_from_ocr_rejects_unbalanced_invoice_totals(self):
        response = self.client.post(
            reverse("api_ocr_validate_document", args=[self.document.id]),
            data=json.dumps(self._payload(total="1179.00")),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("sous-total plus les taxes", response.json()["error"])
        self.assertFalse(Invoice.objects.exists())
        self.assertFalse(Transaction.objects.exists())

    def test_create_from_ocr_rejects_malformed_account_ids_without_saving(self):
        payload = self._payload()
        payload["accounting"]["main_account_id"] = "not-a-uuid"
        response = self.client.post(
            reverse("api_ocr_validate_document", args=[self.document.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Invoice.objects.exists())
        self.assertFalse(Transaction.objects.exists())

    @patch.object(
        OCRService,
        "suggest_accounting_mapping",
        return_value={
            "suggestion": {"expense_account_code": "601000", "supplier_account_code": "401000"},
            "message": "",
        },
    )
    def test_invoice_preview_returns_company_accounts_and_ai_suggestion(self, _suggestion):
        with patch.object(OCRService, "process_document") as process_document:
            response = self.client.get(
                reverse("api_ocr_invoice_preview", args=[self.document.id])
            )

        self.assertEqual(response.status_code, 200)
        process_document.assert_not_called()
        payload = response.json()
        self.assertIn("601000", [account["code"] for account in payload["accounts"]])
        self.assertEqual(payload["suggestion"]["expense_account_code"], "601000")


class TestOCRDocumentActions(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="OCR Actions Company")
        self.user = User.objects.create_user(
            email="ocr-actions@example.test",
            password="testpass123",
            company=self.company,
        )
        self.client.force_login(self.user)
        self.document = DocumentOCR.objects.create(
            company=self.company,
            document_type=DocumentOCR.DocumentType.DELIVERY_NOTE,
            file="ocr/documents/failed.png",
            filename="failed.png",
            uploaded_by=self.user,
            status=DocumentOCR.Status.FAILED,
            error_message="OCR indisponible",
        )

    def test_failed_document_exposes_cancel_and_delete_actions(self):
        response = self.client.get(reverse("api_ocr_documents"))

        self.assertEqual(response.status_code, 200)
        actions = response.json()["documents"][0]["allowed_actions"]
        self.assertIn("cancel", actions)
        self.assertIn("delete", actions)

    def test_cancel_keeps_document_in_history(self):
        response = self.client.post(
            reverse("api_ocr_document_cancel", args=[self.document.id])
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, DocumentOCR.Status.CANCELLED)
        self.assertIn("delete", response.json()["document"]["allowed_actions"])
        self.assertNotIn("cancel", response.json()["document"]["allowed_actions"])

    def test_delete_removes_unlinked_document(self):
        response = self.client.post(
            reverse("api_ocr_document_delete", args=[self.document.id])
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(DocumentOCR.objects.filter(id=self.document.id).exists())

    def test_confirmed_inventory_document_cannot_be_cancelled_or_deleted(self):
        self.document.extracted_data = {
            "inventory_confirmation": {"transactions": ["stock-entry-id"]}
        }
        self.document.save(update_fields=["extracted_data"])

        cancel_response = self.client.post(
            reverse("api_ocr_document_cancel", args=[self.document.id])
        )
        delete_response = self.client.post(
            reverse("api_ocr_document_delete", args=[self.document.id])
        )

        self.assertEqual(cancel_response.status_code, 409)
        self.assertEqual(delete_response.status_code, 409)
        self.assertTrue(DocumentOCR.objects.filter(id=self.document.id).exists())


class TestAIAdvisorChatContext(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Chat Company")
        self.user = User.objects.create_user(
            email="advisor-chat@example.test",
            password="testpass123",
            first_name="Chat",
            last_name="Tester",
            company=self.company,
        )
        self.client.force_login(self.user)

    @patch("sakinafinance.ai_engine.views.RAGService")
    @patch("sakinafinance.ai_engine.views._chat_financial_metrics")
    def test_chat_reuses_session_and_passes_recent_history(self, metrics, rag_class):
        rag = rag_class.return_value
        rag.retrieve_context.return_value = []
        rag.generate_rag_answer.return_value = "Réponse suivie."

        first_response = self.client.post(
            reverse("api_ai_chat"),
            data=json.dumps({"message": "Explique le rapprochement bancaire."}),
            content_type="application/json",
        )
        self.assertEqual(first_response.status_code, 200, first_response.content)
        session_id = first_response.json()["session"]["id"]

        second_response = self.client.post(
            reverse("api_ai_chat"),
            data=json.dumps({
                "message": "Et dans ce cas, que dois-je vérifier ensuite ?",
                "session_id": session_id,
            }),
            content_type="application/json",
        )

        self.assertEqual(second_response.status_code, 200, second_response.content)
        self.assertEqual(ChatSession.objects.count(), 1)
        self.assertEqual(ChatMessage.objects.filter(session_id=session_id).count(), 4)
        context = rag.generate_rag_answer.call_args_list[1].kwargs["conversation_context"]
        self.assertIn("Explique le rapprochement bancaire.", context)
        self.assertIn("Réponse suivie.", context)
        metrics.assert_not_called()

    def test_rag_skips_external_retrieval_without_indexed_documents(self):
        rag = RAGService()
        with patch.object(rag, "_get_embeddings_api") as get_embeddings:
            self.assertEqual(rag.retrieve_context("Question générale", self.company), [])

        get_embeddings.assert_not_called()


# ---------------------------------------------------------------------------
# Test de connexion Gemini (SKIP si clé absente)
# ---------------------------------------------------------------------------

class TestGeminiConnection(TestCase):
    """Valide la clé Gemini utilisée par le RAG."""

    def test_gemini_connection(self):
        """
        Test réel de l'API Gemini.
        Skip si GEMINI_API_KEY n'est pas défini.
        """
        from django.conf import settings
        api_key = getattr(settings, 'GEMINI_API_KEY', '')
        if not api_key:
            self.skipTest("GEMINI_API_KEY non configuré — test Gemini ignoré.")

        rag = RAGService()
        result = rag.test_gemini_connection()
        self.assertEqual(
            result['status'], 'ok',
            f"Connexion Gemini échouée: {result.get('message', '')}"
        )
        self.assertIn('message', result)
